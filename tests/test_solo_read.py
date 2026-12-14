"""`solo list`, `solo show` and `solo stats`."""

import solo


def item(status="todo", priority="P2", title="t", depends=None, closed=False):
    lines = ["+++", f'title = "{title}"', f'status = "{status}"']
    if priority:
        lines.append(f'priority = "{priority}"')
    if depends:
        lines.append("depends = [" + ", ".join(f'"{d}"' for d in depends) + "]")
    lines.append("created = 2026-12-08")
    if closed:
        lines.append("closed = 2026-12-09")
    lines += ["+++", "", "body", ""]
    return "\n".join(lines)


def make(tmp_path, monkeypatch):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    files = {
        "B-001": item("ready", "P2", "second ready"),
        "B-002": item("ready", "P1", "first ready"),
        "B-003": item("todo", "P3", "a todo"),
        "B-004": item("done", None, "finished", closed=True),
        "B-005": item("dropped", None, "dropped one", closed=True),
        "B-006": item("todo", "P1", "blocked todo", depends=["B-003"]),
    }
    for name, text in files.items():
        (d / f"{name}.md").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def out_lines(capsys):
    return capsys.readouterr().out.splitlines()


def test_list_default_hides_done_and_orders(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["list"]) == 0
    assert out_lines(capsys) == [
        "B-002\tready\tP1\tfirst ready",
        "B-001\tready\tP2\tsecond ready",
        "B-006\ttodo\tP1\tblocked todo",
        "B-003\ttodo\tP3\ta todo",
    ]


def test_list_filters(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["list", "--status", "todo", "--priority", "P1"]) == 0
    assert out_lines(capsys) == ["B-006\ttodo\tP1\tblocked todo"]
    assert solo.main(["list", "--unblocked"]) == 0
    assert "B-006" not in "".join(out_lines(capsys))
    assert solo.main(["list", "--depends-on", "B-003"]) == 0
    assert out_lines(capsys) == ["B-006\ttodo\tP1\tblocked todo"]


def test_list_all_includes_done_and_dropped(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["list", "--all"]) == 0
    lines = out_lines(capsys)
    assert len(lines) == 6
    assert "B-004\tdone\t-\tfinished" in lines


def test_list_empty_backlog_succeeds(tmp_path, monkeypatch, capsys):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert solo.main(["list"]) == 0
    assert capsys.readouterr().out == ""


def test_show_prints_file_and_blocked_by(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["show", "B-006"]) == 0
    out = capsys.readouterr().out
    assert 'title = "blocked todo"' in out
    assert out.rstrip().endswith("blocked by: B-003")
    assert solo.main(["show", "B-004"]) == 0
    assert "blocked by" not in capsys.readouterr().out


def test_show_unknown_id_fails(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["show", "B-099"]) == 1
    assert "solo: unknown item: B-099" in capsys.readouterr().err


def test_stats_counts(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert solo.main(["stats"]) == 0
    rows = [line.split() for line in out_lines(capsys)]
    assert rows == [
        ["priority", "ready", "todo", "done", "dropped", "total"],
        ["P1", "1", "1", "0", "0", "2"],
        ["P2", "1", "0", "0", "0", "1"],
        ["P3", "0", "1", "0", "0", "1"],
        ["-", "0", "0", "1", "1", "2"],
        ["total", "2", "2", "1", "1", "6"],
    ]


def test_stats_skips_archive_unless_archived(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    arch = tmp_path / "docs" / "backlog" / "archive"
    arch.mkdir()
    (arch / "B-004.md").write_text(
        item("done", None, "finished", closed=True), encoding="utf-8"
    )
    (tmp_path / "docs" / "backlog" / "B-004.md").unlink()
    assert solo.main(["stats"]) == 0
    rows = [line.split() for line in out_lines(capsys)]
    assert rows[-1] == ["total", "2", "2", "0", "1", "5"]
    assert solo.main(["stats", "--archived"]) == 0
    rows = [line.split() for line in out_lines(capsys)]
    assert rows[-1] == ["total", "2", "2", "1", "1", "6"]
    assert solo.main(["show", "B-004"]) == 0


NOTE = "unchecked (manual) criteria: 2 (see deskil solo pending)"


def add_manual(tmp_path):
    body = '+++\ntitle = "m"\nstatus = "done"\ncreated = 2026-12-08\nclosed = 2026-12-09\n+++\n\n## Acceptance\n- [ ] (manual) a\n- [ ] (manual) b\n- [x] (manual) c\n'
    (tmp_path / "docs" / "backlog" / "B-007.md").write_text(body, encoding="utf-8")


def test_list_and_stats_end_with_the_unchecked_manual_note(
    tmp_path, monkeypatch, capsys
):
    make(tmp_path, monkeypatch)
    add_manual(tmp_path)
    for cmd in ("list", "stats"):
        assert solo.main([cmd]) == 0
        assert out_lines(capsys)[-1] == NOTE


def test_list_and_stats_have_no_note_without_unchecked_manual(
    tmp_path, monkeypatch, capsys
):
    make(tmp_path, monkeypatch)
    for cmd in ("list", "stats"):
        assert solo.main([cmd]) == 0
        assert "unchecked" not in capsys.readouterr().out


def test_quiet_hides_the_note(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    add_manual(tmp_path)
    for cmd in ("list", "stats"):
        assert solo.main([cmd, "--quiet"]) == 0
        assert "unchecked" not in capsys.readouterr().out
