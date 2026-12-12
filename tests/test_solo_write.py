"""`solo set`, `solo check` and `solo pending`."""

import datetime
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_items as si

TODAY = datetime.date(2026, 12, 12)

BASE = """+++
title = "CSV"
status = "ready"
priority = "P2"
created = 2026-12-08
+++

status = "not front matter"

## Acceptance
- [ ] first
- [ ] (manual) second

```
- [ ] fenced
```

## Notes
- [ ] outside
"""


def item(text: str = BASE) -> si.Item:
    return si.parse_item(Path("B-001.md"), text)


def test_set_replaces_only_that_line():
    out = si.set_field(item(), "priority", "P1", TODAY)
    assert out == BASE.replace('priority = "P2"', 'priority = "P1"')


def test_set_done_writes_closed_today():
    out = si.set_field(item(), "status", "done", TODAY)
    assert 'status = "done"' in out
    assert "closed = 2026-12-12" in out.split("+++")[1]


def test_set_ready_removes_closed():
    done = si.set_field(item(), "status", "done", TODAY)
    back = si.set_field(item(done), "status", "ready", TODAY)
    assert back == BASE


def test_set_title_with_quotes_and_japanese_is_valid_toml():
    title = 'He said "hi" \\ 日本語'
    out = si.set_field(item(), "title", title, TODAY)
    parsed = item(out)
    assert parsed.problems == [] and parsed.title == title


def test_set_depends_comma_list():
    out = si.set_field(item(), "depends", "B-001,B-002", TODAY)
    assert 'depends = ["B-001", "B-002"]' in out
    assert item(out).depends == ["B-001", "B-002"]


def test_set_adds_missing_key_in_front_matter_not_body():
    out = si.set_field(item(), "depends", "B-009", TODAY)
    front, _, body = out.partition("+++\n\n")
    assert "depends" in front and body == BASE.partition("+++\n\n")[2]


@pytest.mark.parametrize(
    ("key", "value"),
    [("nope", "x"), ("status", "wip"), ("priority", "P9"), ("closed", "yesterday")],
)
def test_set_rejects_bad_input(key, value):
    with pytest.raises(sc.SoloError):
        si.set_field(item(), key, value, TODAY)


def test_set_keeps_crlf():
    out = si.set_field(item(BASE.replace("\n", "\r\n")), "priority", "P1", TODAY)
    assert out == BASE.replace('priority = "P2"', 'priority = "P1"').replace(
        "\n", "\r\n"
    )


def test_check_marks_nth_criterion_only():
    out = si.check_criterion(item(), 2)
    assert out == BASE.replace("- [ ] (manual) second", "- [x] (manual) second")


def test_check_is_idempotent():
    once = si.check_criterion(item(), 1)
    assert si.check_criterion(item(once), 1) == once


def test_check_out_of_range():
    with pytest.raises(sc.SoloError, match="no acceptance criterion 3"):
        si.check_criterion(item(), 3)


def test_pending_lists_only_done_items_with_unchecked_manual():
    done = item(BASE.replace('"ready"', '"done"'))
    ready = item()
    checked = item(
        BASE.replace('"ready"', '"done"').replace("- [ ] (manual)", "- [x] (manual)")
    )
    assert [(i.id, c.index) for i, c in si.pending_manual([done, ready, checked])] == [
        ("B-001", 2)
    ]


# --- CLI ---


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    (d / "B-001.md").write_text(BASE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return d / "B-001.md"


def test_cli_set_and_check_write_the_file(project, capsys):
    assert solo.main(["set", "B-001", "priority", "P1"]) == 0
    assert 'priority = "P1"' in project.read_text(encoding="utf-8")
    assert solo.main(["check", "B-001", "1"]) == 0
    assert "- [x] first" in project.read_text(encoding="utf-8")


def test_cli_failures_leave_the_file_unchanged(project, capsys):
    before = project.read_bytes()
    assert solo.main(["check", "B-001", "9"]) == 1
    assert solo.main(["set", "B-001", "nope", "x"]) == 1
    assert solo.main(["set", "B-099", "status", "done"]) == 1
    assert project.read_bytes() == before
    assert "unknown item: B-099" in capsys.readouterr().err


def test_cli_pending(project, capsys):
    solo.main(["set", "B-001", "status", "done"])
    capsys.readouterr()
    assert solo.main(["pending"]) == 0
    assert capsys.readouterr().out == "B-001\t2\t(manual) second\n"


def test_cli_set_keeps_crlf_on_disk(project):
    project.write_bytes(BASE.replace("\n", "\r\n").encode())
    assert solo.main(["set", "B-001", "priority", "P1"]) == 0
    assert solo.main(["check", "B-001", "1"]) == 0
    data = project.read_bytes()
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
    assert b'priority = "P1"' in data and b"- [x] first" in data


def test_cli_write_keeps_the_file_mode(project):
    project.chmod(0o644)
    assert solo.main(["set", "B-001", "priority", "P1"]) == 0
    assert project.stat().st_mode & 0o777 == 0o644
