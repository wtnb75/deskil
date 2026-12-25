"""`solo new`: create an item with the next id, exclusively."""

import datetime
from pathlib import Path

import pytest
import solo
import solo_config
import solo_items
import solo_lint

ITEM = '+++\ntitle = "t"\nstatus = "todo"\npriority = "P2"\ncreated = 2026-12-08\n+++\n'


def project(root: Path, config: str = "") -> Path:
    (root / ".solo").mkdir()
    (root / ".solo" / "config.toml").write_text(config, encoding="utf-8")
    d = root / "docs" / "backlog"
    d.mkdir(parents=True)
    return d


def add_item(d: Path, name: str, extra: str = "") -> None:
    text = ITEM.replace("+++\n", "+++\n", 1)
    if extra:
        text = text.replace("created", extra + "\ncreated")
    (d / name).write_text(text, encoding="utf-8")


def run_new(root: Path, monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.chdir(root)
    code = solo.main(["new", *argv])
    return code, capsys.readouterr().out.strip()


def test_creates_next_id_with_front_matter_and_lints(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    add_item(d, "B-003.md")
    code, out = run_new(tmp_path, monkeypatch, capsys, "--title", "Do X")
    assert code == 0 and out == "B-004"
    text = (d / "B-004.md").read_text(encoding="utf-8")
    item = solo_items.parse_item(d / "B-004.md", text)
    assert item.problems == []
    assert item.meta["title"] == "Do X"
    assert item.meta["status"] == "todo" and item.meta["priority"] == "P2"
    assert str(item.meta["created"]) == datetime.date.today().isoformat()
    assert "depends" not in item.meta
    cfg = solo_config.load_config(tmp_path)
    items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    assert solo_lint.lint(tmp_path, cfg, items) == []


def test_body_headings_follow_docs_language(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    run_new(tmp_path, monkeypatch, capsys, "--title", "ja")
    ja = (d / "B-001.md").read_text(encoding="utf-8")
    assert "## 背景" in ja and "## 概要" in ja and "## 未決定" in ja
    assert "## Acceptance" not in ja
    root = tmp_path / "en"
    root.mkdir()
    d2 = project(root, '[docs]\nlanguage = "en"\n')
    run_new(root, monkeypatch, capsys, "--title", "en")
    en = (d2 / "B-001.md").read_text(encoding="utf-8")
    assert "## Background" in en and "## Summary" in en and "## Open questions" in en
    assert "## Acceptance" not in en


def test_priority_and_depends(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    add_item(d, "B-001.md")
    add_item(d, "B-002.md")
    code, out = run_new(
        tmp_path,
        monkeypatch,
        capsys,
        "--title",
        "T",
        "--priority",
        "P1",
        "--depends",
        "B-001,B-002",
    )
    assert code == 0 and out == "B-003"
    item = solo_items.parse_item(d / "B-003.md", (d / "B-003.md").read_text("utf-8"))
    assert item.meta["priority"] == "P1"
    assert item.meta["depends"] == ["B-001", "B-002"]


def test_title_with_quotes_stays_valid(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    run_new(tmp_path, monkeypatch, capsys, "--title", 'say "hi" \\ there')
    item = solo_items.parse_item(d / "B-001.md", (d / "B-001.md").read_text("utf-8"))
    assert item.problems == [] and item.meta["title"] == 'say "hi" \\ there'


@pytest.mark.parametrize(
    "title", ["it's broken", "line one\nline two", "line one\rline two"]
)
def test_title_with_single_quote_or_newline_is_rejected(
    tmp_path, monkeypatch, capsys, title
):
    d = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert solo.main(["new", "--title", title]) == 1
    err = capsys.readouterr().err
    assert "title" in err and "single quote" in err and "newline" in err
    assert list(d.iterdir()) == []


@pytest.mark.parametrize("deps", ["B-009", "B-002", "B-001,B-009"])
def test_bad_depends_creates_no_file(tmp_path, monkeypatch, capsys, deps):
    d = project(tmp_path)
    add_item(d, "B-001.md")
    monkeypatch.chdir(tmp_path)
    assert solo.main(["new", "--title", "T", "--depends", deps]) == 1
    assert "depend" in capsys.readouterr().err
    assert sorted(p.name for p in d.iterdir()) == ["B-001.md"]


def test_uses_the_shared_depends_check(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    add_item(d, "B-001.md")
    seen = []
    real = solo_lint.new_depends_problems

    def spy(item_id, deps, items):
        seen.append((item_id, deps))
        return real(item_id, deps, items)

    monkeypatch.setattr(solo_lint, "new_depends_problems", spy)
    run_new(tmp_path, monkeypatch, capsys, "--title", "T", "--depends", "B-001")
    assert seen == [("B-002", ["B-001"])]


def test_existing_file_is_never_overwritten_and_next_number_is_used(
    tmp_path, monkeypatch, capsys
):
    d = project(tmp_path)
    (d / "B-001.md").write_text("mine\n", encoding="utf-8")
    ids = iter(["B-001", "B-001", "B-002"])  # a stale id twice, then a free one
    monkeypatch.setattr(solo, "_next_id", lambda cfg, taken=(): next(ids))
    code, out = run_new(tmp_path, monkeypatch, capsys, "--title", "T")
    assert code == 0 and out == "B-002"
    assert (d / "B-001.md").read_text("utf-8") == "mine\n"
    assert (d / "B-002.md").is_file()


def test_race_retries_with_a_larger_number(tmp_path, monkeypatch, capsys):
    d = project(tmp_path)
    real = solo._next_id
    calls = []

    def racing(cfg, taken=()):
        calls.append(set(taken))
        if len(calls) == 1:
            return "B-001"  # another process took it right after we computed it
        return real(cfg, taken)

    (d / "B-001.md").write_text("other\n", encoding="utf-8")
    monkeypatch.setattr(solo, "_next_id", racing)
    code, out = run_new(tmp_path, monkeypatch, capsys, "--title", "T")
    assert code == 0 and out == "B-002"
    assert (d / "B-001.md").read_text("utf-8") == "other\n"


def test_help_lists_new(capsys):
    solo.main(["--help"])
    assert "new" in capsys.readouterr().out
