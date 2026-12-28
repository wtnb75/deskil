"""Parsing of backlog item files and their acceptance criteria."""

import datetime
from pathlib import Path

import pytest
import solo
import solo_items as si

SAMPLE = """+++
title = "CSV で出力する"
status = "ready"
priority = "P2"
depends = ["B-009"]
created = 2026-12-08
closed = 2026-12-10
+++

## 背景
…

## 判断
…

## Acceptance
- [ ] `export --csv` がヘッダー行付きで出力する
- [ ] (manual) 表計算ソフトで文字化けしない
"""


def parse(text: str, name: str = "B-012.md") -> si.Item:
    return si.parse_item(Path(name), text)


def test_parse_front_matter():
    item = parse(SAMPLE)
    assert item.id == "B-012"
    assert item.problems == []
    assert item.title == "CSV で出力する"
    assert item.status == "ready"
    assert item.priority == "P2"
    assert item.depends == ["B-009"]
    assert item.meta["created"] == datetime.date(2026, 12, 8)
    assert item.meta_lines["status"] == 3


def test_parse_without_front_matter_reports_problem():
    item = parse("## Acceptance\n- [ ] x\n")
    assert [(p.line, p.message) for p in item.problems] == [(1, "missing front matter")]


def test_parse_bad_toml_reports_problem_with_line():
    item = parse('+++\ntitle = "x"\nstatus = ready\n+++\n')
    assert item.problems and item.problems[0].line == 3


def test_multiline_value_is_a_problem():
    item = parse('+++\ntitle = "x"\ndepends = [\n  "B-001",\n]\n+++\n')
    assert any("one line" in p.message for p in item.problems)
    assert item.problems[0].line == 3


def test_body_may_contain_plus_plus_plus():
    item = parse(SAMPLE.replace("## 判断\n…", "## 判断\n+++\nx\n+++"))
    assert item.problems == []
    assert item.status == "ready"
    assert len(si.criteria(item)) == 2


def test_criteria_numbering_and_manual():
    cs = si.criteria(parse(SAMPLE))
    assert [c.index for c in cs] == [1, 2]
    assert [c.manual for c in cs] == [False, True]
    assert [c.checked for c in cs] == [False, False]
    assert cs[1].text == "(manual) 表計算ソフトで文字化けしない"


def test_criteria_ignore_code_fence_and_other_sections():
    text = (
        SAMPLE.replace(
            "## 判断\n…",
            "## 判断\n- [ ] not a criterion\n```\n- [ ] fenced\n```",
        )
        + "\n```\n- [ ] fenced too\n```\n\n## Notes\n- [ ] later\n"
    )
    assert [c.index for c in si.criteria(parse(text))] == [1, 2]


def test_checked_criterion_is_detected():
    text = SAMPLE.replace("- [ ] `export", "- [x] `export")
    assert [c.checked for c in si.criteria(parse(text))] == [True, False]


def test_crlf_file_is_parsed_and_newline_recorded():
    item = parse(SAMPLE.replace("\n", "\r\n"))
    assert item.problems == []
    assert item.newline == "\r\n"
    assert len(si.criteria(item)) == 2


def test_load_items_skips_rejected_and_other_files(tmp_path):
    (tmp_path / "rejected").mkdir()
    (tmp_path / "rejected" / "B-001.md").write_text("x", encoding="utf-8")
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    (tmp_path / "B-1.md").write_text("x", encoding="utf-8")
    (tmp_path / "B-010.md").write_text(SAMPLE, encoding="utf-8")
    (tmp_path / "B-002.md").write_text(SAMPLE, encoding="utf-8")
    assert [i.id for i in si.load_items(tmp_path, "B")] == ["B-002", "B-010"]


def test_load_items_missing_directory_is_empty(tmp_path):
    assert si.load_items(tmp_path / "nope", "B") == []


@pytest.mark.parametrize("folder", ["docs/backlog", "docs/backlog/archive"])
@pytest.mark.parametrize(
    "argv",
    [
        ["list"],
        ["show", "B-001"],
        ["lint"],
        ["set", "B-001", "priority", "P1"],
        ["new", "--title", "x"],
    ],
)
def test_an_item_that_is_not_utf8_is_named_in_the_error(
    tmp_path, monkeypatch, capsys, argv, folder
):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    (tmp_path / folder).mkdir(parents=True)
    (tmp_path / folder / "B-001.md").write_bytes(b'+++\ntitle = "\xff"\n+++\n')
    monkeypatch.chdir(tmp_path)
    assert solo.main(argv) == 1
    err = capsys.readouterr().err
    assert "cannot read " in err
    assert f"{folder}/B-001.md" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("argv", [["new", "--title", "x"], ["next-id"]])
def test_a_rejected_file_that_is_not_utf8_is_named_in_the_error(
    tmp_path, monkeypatch, capsys, argv
):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    (tmp_path / "docs/backlog/rejected").mkdir(parents=True)
    (tmp_path / "docs/backlog/rejected/B-001.md").write_bytes(b"\xff\n")
    monkeypatch.chdir(tmp_path)
    assert solo.main(argv) == 1
    err = capsys.readouterr().err
    assert "cannot read " in err
    assert "docs/backlog/rejected/B-001.md" in err
    assert "Traceback" not in err
