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


def test_a_squash_merged_branch_fails_when_the_default_branch_is_in_a_worktree(
    repo, capsys, tmp_path
):
    squash_branch(repo)
    other = tmp_path / "other-main"
    git(repo.work, "worktree", "add", "-q", str(other), "main")
    try:
        before = snapshot(repo)
        code, _, err = sync(capsys)
        assert code != 0
        assert "worktree" in err.lower()
        assert "diverged" not in err
        assert snapshot(repo) == before
        assert git(repo.work, "branch", "--show-current").strip() == "solo/B-010"
    finally:
        git(repo.work, "worktree", "remove", "--force", str(other))
