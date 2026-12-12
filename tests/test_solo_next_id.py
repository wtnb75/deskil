"""`solo next-id`: local items plus ids seen on origin branches."""

import subprocess
from pathlib import Path

import solo

ITEM = '+++\ntitle = "t"\nstatus = "todo"\npriority = "P2"\ncreated = 2026-12-08\n+++\n'


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def init_project(root: Path) -> None:
    (root / ".solo").mkdir()
    (root / ".solo" / "config.toml").write_text("", encoding="utf-8")


def add_item(root: Path, name: str, sub: str = "") -> None:
    d = root / "docs" / "backlog" / sub
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(ITEM, encoding="utf-8")


def run_next_id(root: Path, monkeypatch, capsys) -> str:
    monkeypatch.chdir(root)
    assert solo.main(["next-id"]) == 0
    return capsys.readouterr().out.strip()


def test_empty_backlog_is_b001(tmp_path, monkeypatch, capsys):
    init_project(tmp_path)
    assert run_next_id(tmp_path, monkeypatch, capsys) == "B-001"


def test_counts_local_items_and_rejected_files(tmp_path, monkeypatch, capsys):
    init_project(tmp_path)
    add_item(tmp_path, "B-003.md")
    add_item(tmp_path, "B-007.md", "rejected")
    assert run_next_id(tmp_path, monkeypatch, capsys) == "B-008"


def test_sees_remote_branches(tmp_path, monkeypatch, capsys):
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    add_item(seed, "B-005.md")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "x")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "origin", "main")
    git(seed, "switch", "-c", "solo/B-020")
    add_item(seed, "B-020.md")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "y")
    git(seed, "push", "origin", "solo/B-020")
    work = tmp_path / "work"
    git(tmp_path, "clone", str(origin), str(work))
    init_project(work)
    assert run_next_id(work, monkeypatch, capsys) == "B-021"


def test_without_origin_uses_local_only(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-b", "main")
    init_project(tmp_path)
    add_item(tmp_path, "B-004.md")
    assert run_next_id(tmp_path, monkeypatch, capsys) == "B-005"


def test_origin_without_head_uses_local_only(tmp_path, monkeypatch, capsys):
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "--bare", "-b", "main")
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-b", "main")
    git(work, "remote", "add", "origin", str(origin))
    init_project(work)
    add_item(work, "B-002.md")
    assert run_next_id(work, monkeypatch, capsys) == "B-003"


def test_not_initialized_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert solo.main(["next-id"]) == 1
    assert "not initialized" in capsys.readouterr().err
