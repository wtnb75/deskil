"""`solo archive`: done and dropped items move to archive/ and stay visible."""

import datetime
from pathlib import Path

import solo


def make(root: Path, name: str, status: str, extra: str = "", sub: str = "") -> Path:
    d = root / "docs" / "backlog" / sub
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(
        f'+++\ntitle = "t"\nstatus = "{status}"\npriority = "P2"\n'
        f"created = 2026-12-01\n{extra}+++\n\n## Acceptance\n- [ ] x\n",
        encoding="utf-8",
    )
    return p


def project(root: Path, monkeypatch) -> Path:
    (root / ".solo").mkdir()
    (root / ".solo" / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.chdir(root)
    return root / "docs" / "backlog"


def test_moves_only_done_and_dropped(tmp_path, monkeypatch, capsys):
    bl = project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    make(tmp_path, "B-002.md", "dropped", "closed = 2026-12-02\n")
    make(tmp_path, "B-003.md", "todo")
    make(tmp_path, "B-004.md", "ready")
    assert solo.main(["archive"]) == 0
    assert "B-001, B-002" in capsys.readouterr().out
    assert (bl / "archive" / "B-001.md").is_file()
    assert (bl / "archive" / "B-002.md").is_file()
    assert (bl / "B-003.md").is_file()
    assert (bl / "B-004.md").is_file()
    assert not (bl / "B-001.md").exists()


def test_older_than_keeps_recent_items(tmp_path, monkeypatch):
    bl = project(tmp_path, monkeypatch)
    today = datetime.date.today()
    old = (today - datetime.timedelta(days=30)).isoformat()
    make(tmp_path, "B-001.md", "done", f"closed = {old}\n")
    make(tmp_path, "B-002.md", "done", f"closed = {today.isoformat()}\n")
    make(tmp_path, "B-003.md", "done")  # no closed date
    assert solo.main(["archive", "--older-than", "7"]) == 0
    assert (bl / "archive" / "B-001.md").is_file()
    assert (bl / "B-002.md").is_file()
    assert (bl / "B-003.md").is_file()


def test_archived_items_stay_visible(tmp_path, monkeypatch, capsys):
    bl = project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    make(tmp_path, "B-002.md", "ready", 'depends = ["B-001"]\n')
    capsys.readouterr()
    assert solo.main(["list", "--unblocked"]) == 0
    assert "B-002" in capsys.readouterr().out
    assert solo.main(["archive"]) == 0
    assert not (bl / "B-001.md").exists()
    capsys.readouterr()
    assert solo.main(["show", "B-001"]) == 0
    assert 'status = "done"' in capsys.readouterr().out
    assert solo.main(["list", "--all", "--archived"]) == 0
    assert "B-001" in capsys.readouterr().out
    assert solo.main(["list", "--unblocked"]) == 0
    assert "B-002" in capsys.readouterr().out
    assert solo.main(["next-id"]) == 0
    assert capsys.readouterr().out.strip() == "B-003"
    assert solo.main(["lint"]) == 0
    assert capsys.readouterr().out == ""


def test_list_all_leaves_out_archived_by_default(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    make(tmp_path, "B-002.md", "done", "closed = 2026-12-02\n")
    make(tmp_path, "B-003.md", "ready")
    assert solo.main(["archive", "--older-than", "0"]) == 0
    make(tmp_path, "B-004.md", "done", "closed = 2026-12-02\n")
    capsys.readouterr()
    assert solo.main(["list", "--all", "--quiet"]) == 0
    out = capsys.readouterr().out
    assert "B-004" in out and "B-003" in out
    assert "B-001" not in out and "B-002" not in out
    assert solo.main(["list", "--all", "--archived", "--quiet"]) == 0
    out = capsys.readouterr().out
    assert all(i in out for i in ("B-001", "B-002", "B-003", "B-004"))
    assert solo.main(["list", "--quiet"]) == 0
    assert capsys.readouterr().out.splitlines() == ["B-003\tready\tP2\tt"]


def test_board_leaves_out_archived_by_default(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    make(tmp_path, "B-002.md", "ready")
    assert solo.main(["archive"]) == 0
    out = tmp_path / "board.html"
    assert solo.main(["board", "--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "B-002" in html and "B-001" not in html
    assert solo.main(["board", "--out", str(out), "--archived"]) == 0
    html = out.read_text(encoding="utf-8")
    assert "B-002" in html and "B-001" in html


def test_set_todo_moves_back(tmp_path, monkeypatch):
    bl = project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    assert solo.main(["archive"]) == 0
    assert solo.main(["set", "B-001", "status", "todo"]) == 0
    assert (bl / "B-001.md").is_file()
    assert not (bl / "archive" / "B-001.md").exists()
    assert 'status = "todo"' in (bl / "B-001.md").read_text()


def test_set_other_key_keeps_archived(tmp_path, monkeypatch):
    bl = project(tmp_path, monkeypatch)
    make(tmp_path, "B-001.md", "done", "closed = 2026-12-02\n")
    assert solo.main(["archive"]) == 0
    assert solo.main(["set", "B-001", "priority", "P1"]) == 0
    assert (bl / "archive" / "B-001.md").is_file()


def test_set_depend_check_refuse_a_symlinked_item(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    real = make(outside, "B-001.md", "todo")
    make(tmp_path, "B-002.md", "todo")
    link = tmp_path / "docs" / "backlog" / "B-001.md"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(real)
    before = real.read_text()
    for argv in (
        ["set", "B-001", "priority", "P1"],
        ["depend", "B-001", "add", "B-002"],
        ["check", "B-001", "1"],
    ):
        assert solo.main(argv) != 0
        assert "symlink" in capsys.readouterr().err
    assert link.is_symlink()
    assert real.read_text() == before
