"""`solo sync`: fast-forward the checkout to origin's default branch, or change nothing."""

import pytest
import solo
from solo_helpers import commit_on_origin, git, item_text, make_repo

ITEM_REL = "docs/backlog/B-010.md"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.chdir(repo.work)
    commit_on_origin(repo, {ITEM_REL: item_text(status="todo")})
    git(repo.work, "pull", "-q")
    return repo


def read(repo, rel):
    return (repo.work / rel).read_text(encoding="utf-8")


def write(repo, rel, text):
    (repo.work / rel).write_text(text, encoding="utf-8")


def snapshot(repo):
    """HEAD, the index and working tree state, the file contents and the stash."""
    files = sorted((repo.work / "docs/backlog").glob("*.md"))
    return (
        git(repo.work, "rev-parse", "HEAD"),
        git(repo.work, "status", "--porcelain", "--untracked-files=all"),
        [(p.name, p.read_bytes()) for p in files],
        git(repo.work, "stash", "list"),
    )


def sync(capsys):
    code = solo.main(["sync"])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_a_stale_checkout_is_fast_forwarded(repo, capsys):
    done = item_text(status="done", closed="2026-12-16")
    commit_on_origin(repo, {ITEM_REL: done})
    code, out, err = sync(capsys)
    assert code == 0, err
    assert out.startswith("fast-forwarded ")
    assert read(repo, ITEM_REL) == done
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")


def test_a_current_checkout_is_left_alone(repo, capsys):
    before = snapshot(repo)
    code, out, err = sync(capsys)
    assert code == 0, err
    assert out.strip() == "up to date"
    assert snapshot(repo) == before


def test_local_commits_alone_are_not_a_divergence(repo, capsys):
    git(repo.work, "commit", "-q", "--allow-empty", "-m", "local")
    before = snapshot(repo)
    code, out, err = sync(capsys)
    assert code == 0, err
    assert out.strip() == "up to date"
    assert snapshot(repo) == before


def test_a_diverged_branch_fails_and_changes_nothing(repo, capsys):
    git(repo.work, "commit", "-q", "--allow-empty", "-m", "local")
    commit_on_origin(repo, {ITEM_REL: item_text(status="ready")})
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert "diverged" in err
    assert snapshot(repo) == before


@pytest.mark.parametrize("autostash", [False, True])
def test_an_overwritten_uncommitted_change_fails_and_changes_nothing(
    repo, capsys, autostash
):
    if autostash:
        git(repo.work, "config", "merge.autoStash", "true")
    commit_on_origin(repo, {ITEM_REL: item_text(status="ready")})
    write(repo, ITEM_REL, item_text(title="local", status="todo"))
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert ITEM_REL in err
    assert snapshot(repo) == before


def test_an_overwritten_untracked_file_fails_and_changes_nothing(repo, capsys):
    rel = "docs/backlog/B-011.md"
    commit_on_origin(repo, {rel: item_text(title="origin")})
    write(repo, rel, item_text(title="local"))
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert rel in err
    assert snapshot(repo) == before


def test_unrelated_uncommitted_changes_survive(repo, capsys):
    ready = item_text(status="ready")
    commit_on_origin(repo, {ITEM_REL: ready})
    edited = item_text(title="edited")
    new = item_text(title="new")
    write(repo, "docs/backlog/B-001.md", edited)
    write(repo, "docs/backlog/B-012.md", new)
    code, _, err = sync(capsys)
    assert code == 0, err
    assert read(repo, ITEM_REL) == ready
    assert read(repo, "docs/backlog/B-001.md") == edited
    assert read(repo, "docs/backlog/B-012.md") == new


def test_a_failed_fetch_fails_and_changes_nothing(repo, capsys, tmp_path):
    git(repo.work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert "fetch" in err
    assert snapshot(repo) == before


def test_an_overwritten_ignored_file_fails_and_changes_nothing(repo, capsys):
    rel = "local.txt"
    exclude = repo.work / ".git/info/exclude"
    exclude.write_text(rel + "\n", encoding="utf-8")
    commit_on_origin(repo, {rel: "origin\n"})
    write(repo, rel, "local data\n")
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert rel in err
    assert read(repo, rel) == "local data\n"
    assert snapshot(repo) == before


def test_a_git_failure_is_not_reported_as_a_divergence(repo, capsys):
    git(
        repo.work,
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/gone",
    )
    code, _, err = sync(capsys)
    assert code != 0
    assert "merge-base failed" in err
    assert "diverged" not in err


def squash_branch(repo, name="solo/B-010"):
    ready = item_text(status="ready")
    git(repo.work, "switch", "-qc", name)
    write(repo, ITEM_REL, ready)
    git(repo.work, "commit", "-qam", "item work")
    commit_on_origin(repo, {ITEM_REL: ready})


def test_a_squash_merged_branch_switches_to_the_default_branch(repo, capsys):
    squash_branch(repo)
    code, out, err = sync(capsys)
    assert code == 0, err
    assert out.startswith("switched to main")
    assert "fast-forwarded" in out
    assert git(repo.work, "branch", "--show-current").strip() == "main"
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")
    assert read(repo, ITEM_REL) == item_text(status="ready")


def test_a_squash_merged_branch_with_uncommitted_changes_fails_and_changes_nothing(
    repo, capsys
):
    squash_branch(repo)
    write(repo, "docs/backlog/B-001.md", item_text(title="edited"))
    before = snapshot(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert "uncommitted changes" in err
    assert snapshot(repo) == before
    assert git(repo.work, "branch", "--show-current").strip() == "solo/B-010"


def branch_name(repo):
    return git(repo.work, "branch", "--show-current").strip()


@pytest.fixture
def held_main(repo, tmp_path):
    """Another worktree has the default branch checked out."""

    def hold():
        git(repo.work, "worktree", "add", "-q", str(tmp_path / "other-main"), "main")

    return hold


def assert_detached_at_origin(repo, out, branch, tip):
    assert "detached at origin/main" in out
    assert branch in out
    assert branch_name(repo) == ""
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")
    assert git(repo.work, "rev-parse", branch) == tip


def test_a_squash_merged_branch_detaches_when_the_default_branch_is_in_a_worktree(
    repo, capsys, held_main
):
    squash_branch(repo)
    held_main()
    tip = git(repo.work, "rev-parse", "HEAD")
    code, out, err = sync(capsys)
    assert code == 0, err
    assert_detached_at_origin(repo, out, "solo/B-010", tip)
    # a following sync works from the detached HEAD
    commit_on_origin(repo, {"later.txt": "later\n"})
    code, out, err = sync(capsys)
    assert code == 0, err
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")


STEPS = ["one\n", "one\ntwo\n", "one\ntwo\nthree\n"]


def three_commit_branch(repo, merged=3, later=False):
    """Three commits on an item branch; origin gets the first `merged` of them as one."""
    git(repo.work, "switch", "-qc", "solo/B-010")
    for content in STEPS:
        write(repo, "work.txt", content)
        git(repo.work, "add", "work.txt")
        git(repo.work, "commit", "-qm", "step")
    commit_on_origin(repo, {"work.txt": STEPS[merged - 1]})
    if later:
        commit_on_origin(repo, {"work.txt": "changed later\n"})


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("held", [False, True])
def test_several_commits_squashed_into_one_are_merged(
    repo, capsys, held_main, later, held
):
    three_commit_branch(repo, later=later)
    if held:
        held_main()
    tip = git(repo.work, "rev-parse", "HEAD")
    git(repo.work, "fetch", "-q")
    assert "+" in git(repo.work, "cherry", "origin/main", "HEAD")
    code, out, err = sync(capsys)
    assert code == 0, err
    if held:
        assert_detached_at_origin(repo, out, "solo/B-010", tip)
    else:
        assert out.startswith("switched to main")
        assert branch_name(repo) == "main"
        assert git(repo.work, "rev-parse", "HEAD") == git(
            repo.seed, "rev-parse", "HEAD"
        )


def assert_sync_changes_nothing(repo, capsys, message):
    before = snapshot(repo), branch_name(repo)
    code, _, err = sync(capsys)
    assert code != 0
    assert message in err
    assert (snapshot(repo), branch_name(repo)) == before


@pytest.mark.parametrize("held", [False, True])
def test_a_partly_merged_branch_fails_and_changes_nothing(
    repo, capsys, held_main, held
):
    three_commit_branch(repo, merged=2)
    if held:
        held_main()
    assert_sync_changes_nothing(repo, capsys, "diverged")


def test_a_commit_that_differs_only_in_indentation_fails_and_changes_nothing(
    repo, capsys
):
    commit_on_origin(repo, {"work.py": "if x:\n    a()\n"})
    git(repo.work, "pull", "-q")
    git(repo.work, "switch", "-qc", "solo/B-010")
    write(repo, "work.py", "if x:\n    a()\n    b()\n")
    git(repo.work, "commit", "-qam", "inside")
    commit_on_origin(repo, {"work.py": "if x:\n    a()\nb()\n"})
    git(repo.work, "fetch", "-q")
    assert git(repo.work, "cherry", "origin/main", "HEAD").startswith("- ")
    assert_sync_changes_nothing(repo, capsys, "diverged")


def reindent(repo):
    write(repo, "work.py", "if x:\n    a()\nb()\n")


def make_executable(repo):
    git(repo.work, "update-index", "--chmod=+x", "work.py")
    (repo.work / "work.py").chmod(0o755)


@pytest.mark.parametrize("change", [reindent, make_executable])
@pytest.mark.parametrize("held", [False, True])
def test_a_later_commit_of_whitespace_or_mode_only_is_not_merged(
    repo, capsys, held_main, held, change
):
    squashed = "if x:\n    a()\n    b()\n"
    git(repo.work, "switch", "-qc", "solo/B-010")
    write(repo, "work.py", squashed)
    git(repo.work, "add", "work.py")
    git(repo.work, "commit", "-qm", "work")
    commit_on_origin(repo, {"work.py": squashed})
    change(repo)
    git(repo.work, "add", "work.py")
    git(repo.work, "commit", "-qm", "follow-up")
    if held:
        held_main()
    assert_sync_changes_nothing(repo, capsys, "diverged")


def test_commits_that_cancel_out_are_not_merged(repo, capsys):
    git(repo.work, "switch", "-qc", "solo/B-010")
    write(repo, ITEM_REL, item_text(status="ready"))
    git(repo.work, "commit", "-qam", "change")
    git(repo.work, "revert", "--no-edit", "HEAD")
    commit_on_origin(repo, {"other.txt": "other\n"})
    assert_sync_changes_nothing(repo, capsys, "diverged")


def test_uncommitted_changes_fail_when_the_default_branch_is_held(
    repo, capsys, held_main
):
    three_commit_branch(repo)
    held_main()
    write(repo, "docs/backlog/B-001.md", item_text(title="edited"))
    assert_sync_changes_nothing(repo, capsys, "uncommitted changes")


def test_a_diverged_default_branch_fails_when_it_is_held(
    repo, capsys, held_main, tmp_path
):
    squash_branch(repo)
    held_main()
    git(tmp_path / "other-main", "commit", "-q", "--allow-empty", "-m", "local")
    assert_sync_changes_nothing(repo, capsys, "local main has commits")


def test_detaching_does_not_overwrite_an_ignored_file(repo, capsys, held_main):
    squash_branch(repo)
    held_main()
    rel = "local.txt"
    (repo.work / ".git/info/exclude").write_text(rel + "\n", encoding="utf-8")
    commit_on_origin(repo, {rel: "origin\n"})
    write(repo, rel, "local data\n")
    assert_sync_changes_nothing(repo, capsys, rel)
    assert read(repo, rel) == "local data\n"


def ignore(repo, rel):
    (repo.work / ".git/info/exclude").write_text(rel + "\n", encoding="utf-8")


@pytest.mark.parametrize("local_main_tracks_it", [False, True])
def test_switching_to_the_default_branch_does_not_overwrite_an_ignored_file(
    repo, capsys, local_main_tracks_it
):
    # True: `git switch main` itself would overwrite it; False: the fast-forward after it
    rel = "local.txt"
    squash_branch(repo)
    commit_on_origin(repo, {rel: "origin\n"})
    if local_main_tracks_it:
        git(repo.work, "fetch", "-q", "origin")
        git(repo.work, "branch", "-qf", "main", "origin/main")
    ignore(repo, rel)
    write(repo, rel, "local data\n")
    assert_sync_changes_nothing(repo, capsys, rel)
    assert read(repo, rel) == "local data\n"
    assert branch_name(repo) == "solo/B-010"


def test_switching_keeps_an_unrelated_ignored_file(repo, capsys):
    squash_branch(repo)
    ignore(repo, "local.txt")
    write(repo, "local.txt", "local data\n")
    code, out, err = sync(capsys)
    assert code == 0, err
    assert out.startswith("switched to main")
    assert read(repo, "local.txt") == "local data\n"


def test_a_deleted_file_that_origin_changed_is_not_restored(repo, capsys):
    commit_on_origin(repo, {ITEM_REL: item_text(status="ready")})
    (repo.work / ITEM_REL).unlink()
    assert_sync_changes_nothing(repo, capsys, ITEM_REL)
    assert not (repo.work / ITEM_REL).exists()


@pytest.mark.parametrize("held", [False, True])
def test_a_merged_branch_does_not_restore_a_deleted_file_that_origin_changed(
    repo, capsys, held_main, held
):
    rel = "docs/backlog/B-001.md"
    squash_branch(repo)
    if held:
        held_main()
    commit_on_origin(repo, {rel: item_text(title="origin")})
    (repo.work / rel).unlink()
    assert_sync_changes_nothing(repo, capsys, rel)
    assert not (repo.work / rel).exists()
    assert branch_name(repo) == "solo/B-010"


def test_a_deleted_file_that_origin_did_not_change_stays_deleted(repo, capsys):
    rel = "docs/backlog/B-001.md"
    commit_on_origin(repo, {ITEM_REL: item_text(status="ready")})
    (repo.work / rel).unlink()
    code, _, err = sync(capsys)
    assert code == 0, err
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")
    assert not (repo.work / rel).exists()
