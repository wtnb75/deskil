"""Ignored files listed by `.worktreeinclude` are copied into the item and check worktrees."""

import datetime
import json
from pathlib import Path

import pytest
import solo
import solo_branch
import solo_config as sc
import solo_loop as sl
import solo_merge
import solo_publish
import solo_security
from solo_helpers import git, make_repo, push_to_main
from test_solo_merge import PR_URL, clock, run_merge, setup  # noqa: F401

NOW = datetime.datetime(2026, 12, 27, 9, 0, 0)
IGNORE = ".solo/cache/\n.env\nlocal/\n*.secret\n"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    made = make_repo(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    push_to_main(made, {".gitignore": IGNORE})
    git(made.work, "merge", "-q", "--ff-only", "origin/main")
    monkeypatch.chdir(made.work)
    return made


def write(root: Path, rel: str, text: str = "TOKEN-VALUE\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def add(repo) -> tuple[str, Path]:
    cfg = sc.load_config(repo.work)
    run = sl.start_run(cfg, NOW).id
    return run, sl.add_worktree(cfg, "B-001", run)


def files(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if (p.is_file() or p.is_symlink()) and ".git" not in p.relative_to(root).parts
    }


def extra(repo, wt: Path) -> set[str]:
    """The files of the worktree that git did not check out."""
    tracked = set(git(wt, "ls-files").splitlines())
    return files(wt) - tracked


# --- what is copied ---


def test_item_worktree_gets_the_listed_ignored_files(repo):
    write(repo.work, ".env", "A=1\n")
    write(repo.work, "local/deep/c.toml")
    write(repo.work, "a [1]*.secret")
    write(repo.work, "other.secret")
    (repo.work / ".env").chmod(0o600)
    write(repo.work, ".worktreeinclude", ".env\nlocal/\na*.secret\n")
    _run, wt = add(repo)
    assert extra(repo, wt) == {".env", "local/deep/c.toml", "a [1]*.secret"}
    assert (wt / ".env").read_text(encoding="utf-8") == "A=1\n"
    assert (wt / ".env").stat().st_mode & 0o777 == 0o600


def test_tracked_unignored_and_symlinked_files_are_not_copied(repo, tmp_path):
    write(tmp_path, "outside", "out\n")
    write(repo.work, "plain.txt")  # untracked, not ignored
    (repo.work / "link.secret").symlink_to(tmp_path / "outside")
    (repo.work / "local").symlink_to(tmp_path)
    write(repo.work, "src/x.py", "x = 'local edit'\n")  # tracked
    write(repo.work, ".worktreeinclude", "*\n")
    _run, wt = add(repo)
    assert extra(repo, wt) == set()
    assert (wt / "src/x.py").read_text(encoding="utf-8") == "x = 1\n"


def test_tool_state_is_never_copied(repo):
    write(repo.work, ".solo/cache/memo.txt")
    write(repo.work, ".env")
    write(repo.work, ".worktreeinclude", "*\n.*\n")
    _run, wt = add(repo)
    assert extra(repo, wt) == {".env"}


def test_nothing_is_copied_without_the_include_file(repo, tmp_path):
    write(repo.work, ".env")
    run, wt = add(repo)
    assert extra(repo, wt) == set()
    assert solo_branch.included_paths(wt) == []
    assert sl.remove_worktree(sc.load_config(repo.work), "B-001", run).startswith(
        "removed: "
    )


def test_a_symlinked_include_file_is_not_read(repo, tmp_path):
    write(repo.work, ".env")
    write(tmp_path, "list", ".env\n")
    (repo.work / ".worktreeinclude").symlink_to(tmp_path / "list")
    _run, wt = add(repo)
    assert extra(repo, wt) == set()


def test_an_existing_file_or_a_symlinked_parent_in_the_worktree_is_left_alone(
    repo, tmp_path
):
    out = tmp_path / "out"
    out.mkdir()
    # origin tracks `.env`, and `local` as a symlink out of the worktree
    write(repo.seed, ".env", "from origin\n")
    (repo.seed / "local").symlink_to(out)
    git(repo.seed, "add", "-f", ".env", "local")
    git(repo.seed, "commit", "-qm", "x")
    git(repo.seed, "push", "-q", "origin", "main")
    write(repo.work, ".env", "mine\n")
    write(repo.work, "local/c.toml")
    write(repo.work, ".worktreeinclude", ".env\nlocal/\n")
    _run, wt = add(repo)
    assert (wt / ".env").read_text(encoding="utf-8") == "from origin\n"
    assert list(out.iterdir()) == []
    assert solo_branch.included_paths(wt) == []


def test_a_publish_worktree_gets_no_copies(repo):
    write(repo.work, ".env")
    write(repo.work, ".worktreeinclude", ".env\n")
    cfg = sc.load_config(repo.work)
    wt = solo_publish.prepare_worktree(cfg, "origin/main", "1")
    assert not (wt / ".env").exists()


def test_a_copy_that_git_does_not_ignore_does_not_stop_the_branch(repo):
    # the ignore rule is only in the checkout's uncommitted .gitignore
    write(repo.work, ".gitignore", IGNORE + "mine.txt\n")
    write(repo.work, "mine.txt")
    write(repo.work, ".worktreeinclude", "mine.txt\n")
    _run, wt = add(repo)
    assert "?? mine.txt" in git(wt, "status", "--porcelain")
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0


# --- copied files are never committed ---


def on_branch(repo, include: str = ".env\n") -> tuple[str, Path]:
    write(repo.work, ".env")
    write(repo.work, ".worktreeinclude", include)
    run, wt = add(repo)
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0
    return run, wt


def commit(wt: Path, *extra_args: str) -> int:
    write(wt, ".solo/cache/m.txt", "change\n")
    args = ["-C", str(wt), "commit", "--message-file", ".solo/cache/m.txt"]
    return solo.main([*args, *extra_args])


def committed(wt: Path) -> list[str]:
    return git(wt, "diff", "--name-only", "origin/main", "HEAD").splitlines()


@pytest.mark.parametrize("ignore", [".solo/cache/\n", IGNORE + "!.env\n"])
def test_commit_leaves_the_copies_out_when_gitignore_changes(repo, ignore):
    _run, wt = on_branch(repo)
    write(wt, ".gitignore", ignore)
    assert commit(wt) == 0
    assert committed(wt) == [".gitignore"]
    write(wt, "src/x.py", "x = 2\n")
    assert commit(wt, "--follow-up") == 0
    assert committed(wt) == [".gitignore", "src/x.py"]
    assert (wt / ".env").is_file()


def test_commit_drops_a_copy_that_was_committed_by_hand(repo):
    _run, wt = on_branch(repo)
    git(wt, "add", "-f", ".env")
    write(wt, "src/x.py", "x = 2\n")
    git(wt, "add", "src/x.py")
    git(wt, "commit", "-qm", "by hand")
    assert commit(wt) == 0
    assert committed(wt) == ["src/x.py"]


def test_wip_commit_leaves_the_copies_out(repo):
    run, wt = on_branch(repo)
    write(wt, ".gitignore", ".solo/cache/\n")
    cfg = sc.load_config(repo.work)
    assert "WIP commit" in sl.remove_worktree(cfg, "B-001", run)
    names = git(repo.work, "show", "--name-only", "--format=", "solo/B-001")
    assert names.split() == [".gitignore"]


def test_copies_alone_are_no_uncommitted_work(repo):
    run, wt = on_branch(repo)
    head = git(wt, "rev-parse", "HEAD")
    write(wt, ".gitignore", ".solo/cache/\n")
    git(wt, "commit", "-qam", "drop the ignore rule")
    head = git(wt, "rev-parse", "HEAD")
    cfg = sc.load_config(repo.work)
    assert sl.remove_worktree(cfg, "B-001", run).startswith("removed: ")
    assert git(repo.work, "rev-parse", "solo/B-001") == head


def test_the_review_diff_leaves_the_copies_out(repo):
    _run, wt = on_branch(repo)
    write(wt, ".gitignore", ".solo/cache/\n")
    diff = solo_security.change_diff(sc.load_config(wt))
    assert ".gitignore" in diff and "TOKEN-VALUE" not in diff


@pytest.mark.parametrize("committed_by_hand", [False, True])
def test_the_review_diff_leaves_out_a_copy_added_by_hand(repo, committed_by_hand):
    _run, wt = on_branch(repo)
    write(wt, "src/x.py", "x = 2\n")
    git(wt, "add", "-f", ".env", "src/x.py")
    if committed_by_hand:
        git(wt, "commit", "-qm", "by hand")
    staged = git(wt, "ls-files", "-s")
    diff = solo_security.change_diff(sc.load_config(wt))
    assert "x = 2" in diff and "TOKEN-VALUE" not in diff
    assert git(wt, "ls-files", "-s") == staged


@pytest.mark.parametrize("deleted_again", [False, True])
def test_follow_up_and_push_refuse_a_commit_that_holds_a_copy(
    repo, capsys, deleted_again
):
    _run, wt = on_branch(repo)
    git(wt, "add", "-f", ".env")
    git(wt, "commit", "-qm", "by hand")
    if deleted_again:
        git(wt, "rm", "-q", "--cached", ".env")
        git(wt, "commit", "-qm", "remove it")
    write(wt, "src/x.py", "x = 2\n")
    head = git(wt, "rev-parse", "HEAD")
    assert commit(wt, "--follow-up") != 0
    assert git(wt, "rev-parse", "HEAD") == head
    assert solo.main(["-C", str(wt), "push"]) != 0
    assert git(repo.work, "ls-remote", "origin", "refs/heads/solo/B-001") == ""
    assert ".env" in capsys.readouterr().err
    assert commit(wt) == 0
    assert solo.main(["-C", str(wt), "push"]) == 0


# --- the push of `loop fail` ---


def park(repo, fake_gh, run: str) -> str:
    fake_gh.on("pr list", stdout="[]")
    fake_gh.on("pr create", stdout=PR_URL + "\n")
    cfg = sc.load_config(repo.work)
    return sl.fail_item(cfg, "B-001", "tests did not pass", run, NOW)


def assert_not_parked(repo, fake_gh, run: str, out: str) -> None:
    assert git(repo.work, "ls-remote", "origin", "refs/heads/solo/B-001") == ""
    assert not any(c[:2] == ["pr", "create"] for c in fake_gh.calls())
    record = sl.load_run(sc.load_config(repo.work), run)
    assert record.tried == ["B-001"] and record.failed[0]["pr"] == ""
    assert (record.consecutive_failures, record.processed) == (1, 1)
    assert "failed: B-001: tests did not pass" in out
    assert "did not push solo/B-001" in out and "TOKEN-VALUE" not in out


@pytest.mark.parametrize("worktree_removed", [False, True])
@pytest.mark.parametrize("deleted_again", [False, True])
def test_fail_does_not_push_a_commit_that_holds_a_copy(
    repo,
    fake_gh,
    deleted_again,
    worktree_removed,
):
    run, wt = on_branch(repo)
    git(wt, "add", "-f", ".env")
    git(wt, "commit", "-qm", "by hand")
    if deleted_again:
        git(wt, "rm", "-q", "--cached", ".env")
        git(wt, "commit", "-qm", "remove it")
    if worktree_removed:
        # the record of the copies goes with it: the list is computed again
        git(repo.work, "worktree", "remove", "--force", str(wt))
    out = park(repo, fake_gh, run)
    assert_not_parked(repo, fake_gh, run, out)
    assert ".env" in out


def test_fail_pushes_a_branch_that_leaves_the_copies_alone(repo, fake_gh):
    run, wt = on_branch(repo)
    write(wt, "src/x.py", "x = 2\n")
    assert commit(wt) == 0
    out = park(repo, fake_gh, run)
    assert git(repo.work, "ls-remote", "origin", "refs/heads/solo/B-001")
    create = next(c for c in fake_gh.calls() if c[:2] == ["pr", "create"])
    assert "--draft" in create
    assert f"draft pull request: {PR_URL}" in out


def test_fail_does_not_push_when_the_copies_cannot_be_listed(
    repo,
    fake_gh,
    monkeypatch,
):
    run, wt = on_branch(repo)
    write(wt, "src/x.py", "x = 2\n")
    assert commit(wt) == 0

    def broken(_cfg):
        raise sc.SoloError("git ls-files failed")

    monkeypatch.setattr(solo_branch, "_included_files", broken)
    out = park(repo, fake_gh, run)
    assert_not_parked(repo, fake_gh, run, out)


# --- a failed copy ---


def fail_copy(monkeypatch, root: Path) -> None:
    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied", str(root / ".env"))

    monkeypatch.setattr(solo_branch.shutil, "copy", refuse)


def worktrees(root: Path) -> int:
    return git(root, "worktree", "list", "--porcelain").count("worktree ")


def test_a_failed_copy_removes_the_item_worktree(repo, monkeypatch):
    write(repo.work, ".env")
    write(repo.work, ".worktreeinclude", ".env\n")
    fail_copy(monkeypatch, repo.work)
    with pytest.raises(sc.SoloError) as caught:
        add(repo)
    assert ".worktreeinclude" in str(caught.value)
    assert str(repo.work) not in str(caught.value)
    assert worktrees(repo.work) == 1
    assert list((repo.work / ".solo/cache/loop").glob("*/B-001")) == []


def test_a_failed_copy_refuses_the_merge(tmp_path, fake_gh, clock, monkeypatch):  # noqa: F811
    repo, cfg = setup(tmp_path, fake_gh)
    write(repo.work, ".git/info/exclude", ".env\n")
    write(repo.work, ".env")
    write(repo.work, ".worktreeinclude", ".env\n")
    fail_copy(monkeypatch, repo.work)
    with pytest.raises(solo_merge.MergeRefused, match="cannot copy"):
        run_merge(cfg, clock)
    assert worktrees(repo.work) == 1
    assert not any(c[:2] == ["pr", "merge"] for c in fake_gh.calls())


# --- the check worktree of merge ---


@pytest.mark.parametrize("copied", [False, True])
def test_the_output_of_a_failed_check_is_withheld_when_files_were_copied(
    tmp_path,
    fake_gh,
    clock,  # noqa: F811
    copied,
):
    command = "cat .env 2>/dev/null || echo LAST-LINE; exit 1"
    repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=f"[commands]\ntest = {json.dumps(command)}\n",
    )
    write(repo.work, ".git/info/exclude", ".env\n")
    write(repo.work, ".env", "PASSWORD=plain-value\n")
    if copied:
        write(repo.work, ".worktreeinclude", ".env\n")
    run = sl.start_run(cfg, NOW).id
    sl.record_review(cfg, "B-012", "reviewed", run)
    with pytest.raises(solo_merge.MergeRefused) as caught:
        solo_merge.merge(cfg, "B-012", run, sleep=clock.sleep, now=clock.now)
    recorded = sl.load_run(cfg, run).refusals["B-012"]
    for text in (str(caught.value), recorded):
        assert "test failed" in text and "plain-value" not in text
        assert ("output withheld" in text) is copied
        assert ("LAST-LINE" in text) is not copied


def test_check_worktree_gets_the_files_of_the_checkout(tmp_path, fake_gh, clock):  # noqa: F811
    command = "test -f .env && test ! -e other.secret"
    repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=f"[commands]\ntest = {json.dumps(command)}\n",
        # the list of the pull request is not used
        pr_files={".worktreeinclude": "*.secret\n"},
    )
    write(repo.work, ".git/info/exclude", ".env\n*.secret\n")
    write(repo.work, ".env")
    write(repo.work, "other.secret")
    write(repo.work, ".worktreeinclude", ".env\n")
    assert run_merge(cfg, clock) == PR_URL
