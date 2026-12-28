"""Backlog and config changes in local commits that are not on origin."""

import datetime
import subprocess

import pytest
import solo
import solo_config as sc
import solo_loop as sl
from solo_helpers import commit_on_origin, git, item_text, make_repo

NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)
ITEM_FILE = "docs/backlog/B-009.md"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture(autouse=True)
def _state_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")


def commit(repo, rel: str, text: str, message: str = "local change") -> str:
    path = repo.work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", message)
    return git(repo.work, "rev-parse", "--short", "HEAD").strip()


def runs(repo) -> list:
    return list((sl.state_dir(sc.load_config(repo.work)) / "loop").glob("*.json"))


def start(repo):
    return sl.start_run(sc.load_config(repo.work), NOW)


def refused(repo) -> str:
    with pytest.raises(sc.SoloError) as info:
        start(repo)
    assert runs(repo) == []
    return str(info.value)


@pytest.mark.parametrize(
    "rel, text",
    [
        (ITEM_FILE, item_text()),
        (".solo/config.toml", "[loop]\nmax_items = 2\n"),
        ("docs/backlog/archive/B-009.md", item_text()),
    ],
)
def test_start_refuses_an_unpushed_backlog_or_config_commit(repo, rel, text):
    sha = commit(repo, rel, text, "edit the backlog")
    message = refused(repo)
    assert sha in message and "edit the backlog" in message
    assert "origin/main" in message


def test_cli_start_exits_non_zero(repo, monkeypatch, capsys):
    sha = commit(repo, ITEM_FILE, item_text())
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) != 0
    assert sha in capsys.readouterr().err
    assert runs(repo) == []


def test_start_refuses_on_a_detached_head_and_a_work_branch(repo):
    git(repo.work, "switch", "-qc", "topic")
    sha = commit(repo, ITEM_FILE, item_text())
    assert sha in refused(repo)
    git(repo.work, "switch", "-q", "--detach")
    assert sha in refused(repo)


def test_start_refuses_a_backlog_change_made_while_merging(repo):
    commit_on_origin(repo, {"src/y.py": "y = 1\n"})
    git(repo.work, "fetch", "-q", "origin")
    git(repo.work, "merge", "-q", "--no-ff", "--no-commit", "origin/main")
    sha = commit(repo, ITEM_FILE, item_text(), "merge with an edit")
    assert sha in refused(repo)


def test_start_allows_a_clean_merge_of_origin(repo):
    commit(repo, "src/x.py", "x = 2\n")
    commit_on_origin(repo, {ITEM_FILE: item_text()})
    git(repo.work, "fetch", "-q", "origin")
    git(repo.work, "merge", "-q", "--no-edit", "origin/main")
    assert start(repo).id


def test_start_allows_an_unpushed_commit_outside_the_backlog_and_config(repo):
    commit(repo, "src/x.py", "x = 2\n")
    commit(repo, "docs/attack-surface.md", "memo\n")
    assert start(repo).id


def test_start_allows_a_commit_of_a_pushed_item_branch(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    commit(repo, ITEM_FILE, item_text(status="done", closed="2026-12-13"))
    git(repo.work, "push", "-q", "origin", "solo/B-009")
    assert start(repo).id


def test_start_allows_a_commit_that_was_applied_to_the_default_branch(repo):
    commit(repo, ITEM_FILE, item_text())
    commit_on_origin(repo, {ITEM_FILE: item_text()})  # the checkout has not fetched
    assert start(repo).id


def squash_merged(repo, later_on_main: bool = False) -> None:
    """Two local commits that origin/main has as one; the item branch is not on origin."""
    git(repo.work, "switch", "-qc", "solo/B-009")
    commit(repo, ITEM_FILE, item_text())
    commit(repo, ITEM_FILE, item_text(status="ready"))
    commit_on_origin(repo, {ITEM_FILE: item_text(status="ready")})
    if later_on_main:
        commit_on_origin(
            repo, {ITEM_FILE: item_text(status="done", closed="2026-12-13")}
        )


@pytest.mark.parametrize("later_on_main", [False, True])
def test_start_allows_squash_merged_commits(repo, later_on_main):
    squash_merged(repo, later_on_main)
    assert start(repo).id


@pytest.mark.parametrize("later_on_main", [False, True])
def test_start_allows_squash_merged_commits_followed_by_a_code_commit(
    repo, later_on_main
):
    squash_merged(repo, later_on_main)
    commit(repo, "src/x.py", "x = 3\n")
    assert start(repo).id


def test_start_refuses_only_the_commit_made_after_the_squash_merge(repo):
    squash_merged(repo, later_on_main=True)
    merged = git(repo.work, "rev-parse", "--short", "HEAD").strip()
    sha = commit(repo, "docs/backlog/B-010.md", item_text())
    message = refused(repo)
    assert sha in message and merged not in message


def test_publish_says_that_the_commit_is_not_carried(
    repo, fake_gh, monkeypatch, capsys
):
    sha = commit(repo, ITEM_FILE, item_text(), "edit the backlog")
    monkeypatch.chdir(repo.work)
    assert solo.main(["publish"]) == 1  # nothing is uncommitted
    out = capsys.readouterr().out
    assert "not carried" in out and sha in out and "edit the backlog" in out

    (repo.work / "docs/backlog/B-010.md").write_text(item_text(), encoding="utf-8")
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "not carried" in out and sha in out
    assert "merged:" in out


def test_publish_without_such_a_commit_says_nothing_about_it(
    repo, fake_gh, monkeypatch, capsys
):
    commit(repo, "src/x.py", "x = 2\n")
    (repo.work / "docs/backlog/B-010.md").write_text(item_text(), encoding="utf-8")
    monkeypatch.chdir(repo.work)
    assert solo.main(["publish"]) == 0
    assert "not carried" not in capsys.readouterr().out


def test_publish_goes_on_when_the_commits_cannot_be_checked(
    repo, fake_gh, monkeypatch, capsys
):
    def broken(cfg):
        raise sc.SoloError("boom")

    monkeypatch.setattr(solo.solo_branch, "unpublished_backlog_commits", broken)
    (repo.work / "docs/backlog/B-010.md").write_text(item_text(), encoding="utf-8")
    monkeypatch.chdir(repo.work)
    assert solo.main(["publish"]) == 0
    assert "boom" in capsys.readouterr().err


def numbered(**changed: str) -> str:
    lines = [changed.get(f"l{n}", f"line {n}") for n in range(1, 21)]
    return item_text() + "\n".join(lines) + "\n"


def diverge(repo, ours: str, theirs: str) -> None:
    """A pushed `solo/B-009` with `ours`, while origin/main changes the same file to `theirs`."""
    commit_on_origin(repo, {ITEM_FILE: numbered()})
    git(repo.work, "pull", "-q", "origin", "main")
    git(repo.work, "switch", "-qc", "solo/B-009")
    commit(repo, ITEM_FILE, ours)
    git(repo.work, "push", "-q", "origin", "solo/B-009")
    commit_on_origin(repo, {ITEM_FILE: theirs})
    git(repo.work, "fetch", "-q", "origin")


def test_start_allows_a_clean_merge_of_changes_to_the_same_file(repo):
    diverge(repo, numbered(l19="ours"), numbered(l2="theirs"))
    git(repo.work, "merge", "-q", "--no-edit", "origin/main")
    assert start(repo).id


def test_start_refuses_a_resolved_conflict_in_the_backlog(repo):
    diverge(repo, numbered(l2="ours"), numbered(l2="theirs"))
    with pytest.raises(subprocess.CalledProcessError):
        git(repo.work, "merge", "-q", "--no-edit", "origin/main")
    sha = commit(repo, ITEM_FILE, numbered(l2="both"), "resolve the conflict")
    assert sha in refused(repo)


@pytest.mark.parametrize("side, later", [("theirs", True), ("ours", False)])
def test_start_allows_a_conflict_resolved_to_one_side(repo, side, later):
    diverge(repo, numbered(l2="ours"), numbered(l2="theirs"))
    with pytest.raises(subprocess.CalledProcessError):
        git(repo.work, "merge", "-q", "--no-edit", "origin/main")
    commit(repo, ITEM_FILE, numbered(l2=side), "resolve the conflict")
    if later:
        commit_on_origin(repo, {ITEM_FILE: numbered(l2="later")})
    assert start(repo).id


def push_and_delete_on_origin(repo) -> None:
    git(repo.work, "push", "-q", "origin", "HEAD:refs/heads/solo/B-009")
    # inside origin: `push --delete` would also remove the tracking ref of the checkout
    git(repo.origin, "update-ref", "-d", "refs/heads/solo/B-009")


def test_start_refuses_a_commit_whose_origin_branch_was_deleted(repo):
    sha = commit(repo, ITEM_FILE, item_text())
    push_and_delete_on_origin(repo)
    assert sha in refused(repo)


def test_start_allows_a_squash_merged_branch_that_was_deleted_on_origin(repo):
    commit(repo, ITEM_FILE, item_text())
    commit(repo, ITEM_FILE, item_text(status="ready"))
    push_and_delete_on_origin(repo)
    commit_on_origin(repo, {ITEM_FILE: item_text(status="ready")})
    assert start(repo).id


def test_start_and_publish_list_five_commits_at_most(
    repo, fake_gh, monkeypatch, capsys
):
    shas = [
        commit(repo, f"docs/backlog/B-{n:03}.md", item_text()) for n in range(10, 17)
    ]
    message = refused(repo)
    assert "and 2 more" in message
    assert sum(sha in message for sha in shas) == 5

    monkeypatch.chdir(repo.work)
    assert solo.main(["publish"]) == 1
    out = capsys.readouterr().out
    assert "and 2 more" in out and "drop them" in out
    assert sum(sha in out for sha in shas) == 5
