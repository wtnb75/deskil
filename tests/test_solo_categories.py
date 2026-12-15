"""`[categories]` and the `category` key of an item."""

import pytest
import solo
import solo_config as sc
import solo_items as si
import solo_lint
import solo_loop as sl
from solo_helpers import make_repo, push_to_main
from test_solo_loop import NOW, cfg_with, ready, settle


def item(status="todo", priority="P2", title="t", category=None):
    lines = ["+++", f'title = "{title}"', f'status = "{status}"']
    lines.append(f'priority = "{priority}"')
    if category is not None:
        lines.append(f'category = "{category}"')
    lines += ["created = 2026-12-08", "+++", "", "## Acceptance", "- [ ] ok", ""]
    return "\n".join(lines)


def project(tmp_path, monkeypatch, config="", files=None):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(config, encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    for name, text in (files or {}).items():
        (d / f"{name}.md").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


FILES = {
    "B-001": item("ready", "P2", "sec", category="security"),
    "B-002": item("ready", "P1", "perf", category="performance"),
    "B-003": item("todo", "P3", "sec too", category="security"),
    "B-004": item("todo", "P2", "none"),
}


def lint_lines(root) -> list[str]:
    cfg = sc.load_config(root)
    return solo_lint.lint(root, cfg, si.load_items(cfg.backlog_dir, cfg.id_prefix))


def ids(capsys) -> list[str]:
    return [ln.split("\t")[0] for ln in capsys.readouterr().out.splitlines()]


# --- config ---


def test_categories_default_to_the_built_in_list(tmp_path):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    cfg = sc.load_config(tmp_path)
    assert cfg.categories == [
        "security",
        "performance",
        "feature",
        "bugfix",
        "refactor",
        "docs",
    ]


def test_categories_are_read_from_the_config(tmp_path):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(
        '[categories]\nnames = ["a", "b"]\n', encoding="utf-8"
    )
    assert sc.load_config(tmp_path).categories == ["a", "b"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[categories]\nnames = []\n", "non-empty list"),
        ('[categories]\nnames = "a"\n', "non-empty list"),
        ('[categories]\nnames = ["a b"]\n', "must match"),
        ('[categories]\nnames = ["a", "a"]\n', "must not repeat"),
        ('[categories]\nother = ["a"]\n', "unknown key: categories.other"),
    ],
)
def test_bad_categories_are_config_problems(tmp_path, text, message):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(text, encoding="utf-8")
    problems = sc.config_problems(tmp_path)
    assert any(message in p for p in problems), problems


# --- lint ---


def test_lint_accepts_default_categories_and_items_without_one(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert lint_lines(root) == []


def test_lint_rejects_an_undeclared_category(tmp_path, monkeypatch):
    files = {"B-001": item("todo", category="ghost")}
    root = project(tmp_path, monkeypatch, files=files)
    out = lint_lines(root)
    assert len(out) == 1
    assert "docs/backlog/B-001.md:5" in out[0] and "'ghost'" in out[0]


def test_lint_uses_the_declared_list_instead_of_the_default(tmp_path, monkeypatch):
    files = {
        "B-001": item("todo", category="security"),
        "B-002": item("todo", category="mine"),
    }
    config = '[categories]\nnames = ["mine"]\n'
    root = project(tmp_path, monkeypatch, config=config, files=files)
    out = lint_lines(root)
    assert len(out) == 1 and "B-001.md" in out[0]


def test_lint_rejects_a_category_that_is_not_a_string(tmp_path, monkeypatch):
    text = item("todo").replace('priority = "P2"', 'priority = "P2"\ncategory = ["a"]')
    root = project(tmp_path, monkeypatch, files={"B-001": text})
    assert any("category must be a string" in m for m in lint_lines(root))


# --- list / board / browse / stats ---


def test_list_filters_by_category(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["list", "--category", "security"]) == 0
    assert ids(capsys) == ["B-001", "B-003"]
    assert solo.main(["list", "--category", "performance"]) == 0
    assert ids(capsys) == ["B-002"]
    assert solo.main(["list"]) == 0
    assert len(ids(capsys)) == 4


def test_an_undeclared_category_filter_is_an_error(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["list", "--category", "ghost"]) == 1
    assert "unknown category: ghost" in capsys.readouterr().err


def test_board_filters_by_category(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["board", "--category", "performance"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert "B-002" in html
    assert "B-001" not in html and "B-003" not in html and "B-004" not in html


def test_browse_without_fzf_lists_the_category(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    monkeypatch.setenv("PATH", "/nonexistent")
    assert solo.main(["browse", "--category", "security"]) == 1
    assert ids(capsys) == ["B-001", "B-003"]


def rows(capsys) -> dict[str, list[str]]:
    """The category table of `stats`: name -> counts."""
    lines = capsys.readouterr().out.split("\n\n", 1)[1].splitlines()
    return {ln.split()[0]: ln.split()[1:] for ln in lines[1:] if ln.strip()}


def test_stats_counts_per_category_with_uncategorized(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["stats"]) == 0
    table = rows(capsys)
    # columns: ready todo done dropped total
    assert table["security"] == ["1", "1", "0", "0", "2"]
    assert table["performance"] == ["1", "0", "0", "0", "1"]
    assert table["feature"] == ["0", "0", "0", "0", "0"]
    assert table["uncategorized"] == ["0", "1", "0", "0", "1"]
    total = sum(int(v[-1]) for v in table.values())
    assert total == 4  # as many as the items


def test_stats_filters_by_category(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["stats", "--category", "security"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[5].split() == ["total", "1", "1", "0", "0", "2"]


# --- new / set ---


def test_new_writes_the_category(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch)
    assert solo.main(["new", "--title", "x", "--category", "docs"]) == 0
    new_id = capsys.readouterr().out.strip()
    text = (root / "docs" / "backlog" / f"{new_id}.md").read_text(encoding="utf-8")
    assert 'category = "docs"' in text
    assert lint_lines(root) == []


def test_new_refuses_an_undeclared_category(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch)
    assert solo.main(["new", "--title", "x", "--category", "ghost"]) == 1
    assert "unknown category: ghost" in capsys.readouterr().err
    assert not list((root / "docs" / "backlog").glob("*.md"))


def test_set_category(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["set", "B-004", "category", "bugfix"]) == 0
    assert 'category = "bugfix"' in (root / "docs/backlog/B-004.md").read_text()
    assert solo.main(["set", "B-004", "category", "ghost"]) == 1
    assert "unknown category: ghost" in capsys.readouterr().err


def test_set_category_to_empty_removes_the_line(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch, files=FILES)
    path = root / "docs/backlog/B-001.md"
    assert solo.main(["set", "B-001", "category", ""]) == 0
    assert "category" not in path.read_text()
    assert lint_lines(root) == []
    capsys.readouterr()
    assert solo.main(["list", "--category", "security"]) == 0
    assert ids(capsys) == ["B-003"]
    assert solo.main(["stats"]) == 0
    table = rows(capsys)
    assert table["security"] == ["0", "1", "0", "0", "1"]
    # B-004 was already uncategorized, B-001 joins it
    assert table["uncategorized"] == ["1", "1", "0", "0", "2"]
    # an item without a category line stays valid
    assert solo.main(["set", "B-004", "category", ""]) == 0


def test_set_empty_value_still_fails_for_other_keys(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch, files=FILES)
    before = (root / "docs/backlog/B-001.md").read_text()
    for key in ("title", "status", "priority", "created", "closed"):
        assert solo.main(["set", "B-001", key, ""]) == 1, key
        capsys.readouterr()
    assert (root / "docs/backlog/B-001.md").read_text() == before


# --- loop ---


def test_loop_start_records_the_category_and_next_picks_only_it(
    tmp_path, monkeypatch, fake_gh
):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    push_to_main(
        repo,
        {
            "docs/backlog/B-010.md": ready(priority="P1").replace(
                'priority = "P1"', 'priority = "P1"\ncategory = "performance"'
            ),
            "docs/backlog/B-011.md": ready(priority="P3").replace(
                'priority = "P3"', 'priority = "P3"\ncategory = "security"'
            ),
        },
    )
    cfg = cfg_with(repo.work, "")
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    run = sl.start_run(cfg, NOW, category="security")
    assert run.category == "security"
    assert sl.load_run(cfg, run.id).category == "security"
    out = sl.next_item(cfg, run, 1000.0, warn=lambda m: None)
    assert out == ("B-011", ""), out
    assert "category: security" in sl.report(cfg, run)


def test_loop_without_a_category_picks_from_all(tmp_path, monkeypatch, fake_gh):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    push_to_main(
        repo,
        {
            "docs/backlog/B-010.md": ready(priority="P1").replace(
                'priority = "P1"', 'priority = "P1"\ncategory = "performance"'
            ),
        },
    )
    cfg = cfg_with(repo.work, "")
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    run = sl.start_run(cfg, NOW)
    assert run.category is None
    out = sl.next_item(cfg, run, 1000.0, warn=lambda m: None)
    assert out == ("B-010", ""), out


def test_loop_start_refuses_an_undeclared_category(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch)
    monkeypatch.setenv("SOLO_STATE_DIR", str(tmp_path / "state"))
    assert solo.main(["loop", "start", "--category", "ghost"]) == 1
    assert "unknown category: ghost" in capsys.readouterr().err
    assert not (tmp_path / "state").exists()
    assert root.exists()
