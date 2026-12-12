"""`solo publish`: collecting changes, a temporary worktree, commit and push."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import solo_config as sc
import solo_publish as sp

ITEM = '+++\ntitle = "t"\nstatus = "todo"\npriority = "P2"\ncreated = 2026-12-08\n+++\n'


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return res.stdout


@pytest.fixture(autouse=True)
def _identity(monkeypatch):
    for k, v in (("NAME", "t"), ("EMAIL", "t@e")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    (seed / "docs/backlog").mkdir(parents=True)
    (seed / "docs/backlog/B-001.md").write_text(ITEM, encoding="utf-8")
    (seed / "docs/backlog/B-003.md").write_text(ITEM, encoding="utf-8")
    (seed / ".solo").mkdir()
    (seed / ".solo/config.toml").write_text("", encoding="utf-8")
    (seed / ".gitignore").write_text(".solo/cache/\n", encoding="utf-8")
    (seed / "src").mkdir()
    (seed / "src/x.py").write_text("x = 1\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "seed")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "origin", "main")
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    cfg = sc.load_config(work)
    return SimpleNamespace(origin=origin, seed=seed, work=work, cfg=cfg)


def test_allowed_paths_default_and_include(repo):
    assert sp.allowed_paths(repo.cfg, []) == ["docs/backlog", ".solo/config.toml"]
    assert sp.allowed_paths(repo.cfg, ["CLAUDE.md", "docs/BACKLOG.md"]) == [
        "docs/backlog",
        ".solo/config.toml",
        "CLAUDE.md",
        "docs/BACKLOG.md",
    ]


@pytest.mark.parametrize(
    "bad", ["../x", "/abs/x", ".git/config", ".solo/cache/x", "a/../../x"]
)
def test_include_rejects_outside_root_git_and_cache(repo, bad):
    with pytest.raises(sc.SoloError, match="outside|not allowed"):
        sp.allowed_paths(repo.cfg, [bad])


def test_collect_changes_add_modify_delete(repo):
    w = repo.work
    (w / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    (w / "docs/backlog/B-001.md").write_text(ITEM + "more\n", encoding="utf-8")
    (w / "docs/backlog/B-003.md").unlink()
    allowed = sp.allowed_paths(repo.cfg, [])
    got = {(c.path, c.kind) for c in sp.collect_changes(repo.cfg, allowed)}
    assert got == {
        ("docs/backlog/B-002.md", "add"),
        ("docs/backlog/B-001.md", "modify"),
        ("docs/backlog/B-003.md", "delete"),
    }


def test_collect_ignores_paths_outside_allowed(repo):
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    assert sp.collect_changes(repo.cfg, sp.allowed_paths(repo.cfg, [])) == []


def test_default_branch(repo):
    assert sp.default_branch(repo.work) == "main"


def test_default_branch_unknown_raises(tmp_path):
    git(tmp_path, "init", "-b", "main")
    with pytest.raises(sc.SoloError, match="default branch"):
        sp.default_branch(tmp_path)


def push_to_main(repo, name: str, text: str) -> None:
    (repo.seed / "docs/backlog" / name).write_text(text, encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-m", "x")
    git(repo.seed, "push", "origin", "main")
    git(repo.work, "fetch", "origin")


def changes_for(repo):
    return sp.collect_changes(repo.cfg, sp.allowed_paths(repo.cfg, []))


def test_conflict_when_origin_added_the_same_path(repo):
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    push_to_main(repo, "B-002.md", ITEM + "other\n")
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == [
        "docs/backlog/B-002.md"
    ]


def test_conflict_when_origin_modified_the_same_file(repo):
    (repo.work / "docs/backlog/B-001.md").write_text(ITEM + "mine\n", encoding="utf-8")
    push_to_main(repo, "B-001.md", ITEM + "theirs\n")
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == [
        "docs/backlog/B-001.md"
    ]


def test_no_conflict_when_origin_differs_elsewhere(repo):
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    push_to_main(repo, "B-009.md", ITEM)
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == []


def test_building_blocks_move_only_the_changes_and_leave_the_tree_alone(repo):
    w = repo.work
    git(w, "switch", "-c", "solo/B-009")
    (w / "src/x.py").write_text("x = 99\n", encoding="utf-8")  # unrelated work
    crlf = ITEM.replace("\n", "\r\n").encode()
    (w / "docs/backlog/B-002.md").write_bytes(crlf)
    (w / "docs/backlog/B-003.md").unlink()
    changes = changes_for(repo)
    wt = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000000")
    sp.apply_changes(repo.cfg, wt, changes)
    sp.commit_and_push(wt, "solo/backlog-20261212-000000", "solo: update backlog")
    sp.cleanup(repo.cfg, wt)

    tree = git(
        repo.origin, "ls-tree", "-r", "--name-only", "solo/backlog-20261212-000000"
    )
    assert "docs/backlog/B-002.md" in tree.split()
    assert "docs/backlog/B-003.md" not in tree.split()
    assert "src/x.py" in tree.split()
    shown = subprocess.run(
        ["git", "show", "solo/backlog-20261212-000000:docs/backlog/B-002.md"],
        cwd=repo.origin,
        capture_output=True,
        check=True,
    ).stdout
    assert shown == crlf
    assert (
        git(repo.origin, "show", "solo/backlog-20261212-000000:src/x.py") == "x = 1\n"
    )
    assert git(w, "branch", "--show-current").strip() == "solo/B-009"
    assert (w / "src/x.py").read_text(encoding="utf-8") == "x = 99\n"
    assert not wt.exists()


def test_stale_worktrees_are_removed_on_prepare(repo):
    old = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000001")
    new = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000002")
    assert not old.exists() and new.exists()
    sp.cleanup(repo.cfg, new)
    assert not new.exists()
    assert "publish-" not in git(repo.work, "worktree", "list")
