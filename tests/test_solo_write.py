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


# --- depends (B-118) ---


@pytest.fixture
def deps_project(project):
    d = project.parent
    for n in ("002", "003"):
        (d / f"B-{n}.md").write_text(BASE, encoding="utf-8")
    return d


def _deps(d, n="001"):
    return si.parse_item(d / f"B-{n}.md", (d / f"B-{n}.md").read_text("utf-8")).depends


def test_depend_add_keeps_existing_and_does_not_duplicate(deps_project):
    d = deps_project
    assert solo.main(["depend", "B-001", "add", "B-002"]) == 0
    assert solo.main(["depend", "B-001", "add", "B-003"]) == 0
    assert solo.main(["depend", "B-001", "add", "B-002"]) == 0
    assert _deps(d) == ["B-002", "B-003"]


def test_depend_remove_drops_the_key_when_empty(deps_project):
    d = deps_project
    solo.main(["set", "B-001", "depends", "B-002,B-003"])
    assert solo.main(["depend", "B-001", "remove", "B-002"]) == 0
    assert _deps(d) == ["B-003"]
    assert solo.main(["depend", "B-001", "remove", "B-003"]) == 0
    assert "depends" not in (d / "B-001.md").read_text("utf-8")
    assert solo.main(["depend", "B-001", "remove", "B-003"]) == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["depend", "B-001", "add", "B-099"],
        ["depend", "B-001", "add", "B-001"],
        ["depend", "B-001", "add", "[B-002]"],
        ["depend", "B-001", "add", "x"],
        ["set", "B-001", "depends", "B-099"],
        ["set", "B-001", "depends", "B-001"],
        ["set", "B-001", "depends", '["B-002"]'],
        ["set", "B-001", "depends", "B-002,nope"],
    ],
)
def test_bad_depends_write_nothing(deps_project, argv, capsys):
    before = (deps_project / "B-001.md").read_bytes()
    assert solo.main(argv) == 1
    assert (deps_project / "B-001.md").read_bytes() == before
    assert capsys.readouterr().err


def test_cycles_are_refused_and_nothing_is_written(deps_project, capsys):
    d = deps_project
    assert solo.main(["depend", "B-002", "add", "B-001"]) == 0
    before = (d / "B-001.md").read_bytes()
    assert solo.main(["depend", "B-001", "add", "B-002"]) == 1
    assert solo.main(["set", "B-001", "depends", "B-002"]) == 1
    assert (d / "B-001.md").read_bytes() == before
    assert "cycle" in capsys.readouterr().err


def test_write_checks_reuse_the_lint_functions(monkeypatch, deps_project):
    seen = []
    real = solo.solo_lint.new_depends_problems
    monkeypatch.setattr(
        solo.solo_lint, "new_depends_problems", lambda *a: seen.append(a) or real(*a)
    )
    solo.main(["depend", "B-001", "add", "B-002"])
    assert seen


def test_set_help_explains_depends(capsys):
    assert solo.main(["set", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "B-100,B-101" in out and "solo depend" in out


# --- modules (B-211) ---


@pytest.fixture
def modules_project(project):
    config = project.parents[2] / ".solo" / "config.toml"
    config.write_text(
        '[modules.a]\npath = "a"\n[modules.b]\npath = "b"\n', encoding="utf-8"
    )
    return project


def test_cli_set_modules_writes_an_array(modules_project, capsys):
    assert solo.main(["set", "B-001", "modules", " a, b,a,"]) == 0
    text = modules_project.read_text(encoding="utf-8")
    assert 'modules = ["a", "b"]\n' in text.split("+++")[1]
    assert solo.main(["set", "B-001", "modules", "b"]) == 0
    assert item(modules_project.read_text(encoding="utf-8")).modules == ["b"]
    capsys.readouterr()
    assert solo.main(["lint"]) == 0


@pytest.mark.parametrize("value", ["c", "a,c"])
def test_cli_set_modules_rejects_an_undeclared_name(modules_project, capsys, value):
    before = modules_project.read_bytes()
    assert solo.main(["set", "B-001", "modules", value]) == 1
    assert modules_project.read_bytes() == before
    assert "unknown module: c (declared: a, b)" in capsys.readouterr().err


def test_cli_set_empty_modules_removes_the_key(modules_project, capsys):
    before = modules_project.read_bytes()
    assert solo.main(["set", "B-001", "modules", ""]) == 0
    assert modules_project.read_bytes() == before
    assert "B-001: no modules to remove" in capsys.readouterr().out
    assert solo.main(["set", "B-001", "modules", "a"]) == 0
    assert solo.main(["set", "B-001", "modules", ""]) == 0
    assert modules_project.read_bytes() == before
    assert "B-001: modules removed" in capsys.readouterr().out


def test_cli_set_modules_rejects_an_array(modules_project, capsys):
    before = modules_project.read_bytes()
    assert solo.main(["set", "B-001", "modules", '["a"]']) == 1
    assert modules_project.read_bytes() == before
    assert "comma separated names, not an array" in capsys.readouterr().err
