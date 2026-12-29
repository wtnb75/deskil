"""`[modules.<name>]` and the `modules` key of an item."""

import json
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_items as si
import solo_lint
import solo_loop as sl
import solo_security as ss
from solo_helpers import git, make_repo, push_to_main
from test_solo_loop import NOW, cfg_with, ready, settle

CONFIG = """
[commands]
test = "echo top-test >> out.txt"
lint = "echo top-lint >> out.txt"

[modules.api]
path = "services/api"
test = "echo api-test >> out.txt"
sensitive_paths = ["auth/"]

[modules.web]
path = "web"
lint = "echo web-lint >> out.txt"
"""


def item(status="todo", priority="P2", title="t", modules=None, depends=None):
    lines = ["+++", f'title = "{title}"', f'status = "{status}"']
    lines.append(f'priority = "{priority}"')
    if modules is not None:
        lines.append("modules = [" + ", ".join(f'"{m}"' for m in modules) + "]")
    if depends:
        lines.append("depends = [" + ", ".join(f'"{d}"' for d in depends) + "]")
    lines += ["created = 2026-12-08", "+++", "", "## Acceptance", "- [ ] ok", ""]
    return "\n".join(lines)


def project(tmp_path, monkeypatch, config=CONFIG, files=None):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(config, encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    d.mkdir(parents=True)
    for name, text in (files or {}).items():
        (d / f"{name}.md").write_text(text, encoding="utf-8")
    (tmp_path / "services" / "api").mkdir(parents=True)
    (tmp_path / "web").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


FILES = {
    "B-001": item("ready", "P2", "api only", modules=["api"]),
    "B-002": item("ready", "P1", "web only", modules=["web"]),
    "B-003": item("todo", "P3", "both", modules=["api", "web"]),
    "B-004": item("todo", "P2", "none"),
}


def lint_lines(root) -> list[str]:
    cfg = sc.load_config(root)
    return solo_lint.lint(root, cfg, si.load_items(cfg.backlog_dir, cfg.id_prefix))


# --- config ---


def test_modules_are_read_from_the_config(tmp_path):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(CONFIG, encoding="utf-8")
    cfg = sc.load_config(tmp_path)
    assert cfg.modules["api"].path == "services/api"
    assert cfg.modules["api"].commands["test"].run == "echo api-test >> out.txt"
    assert cfg.modules["api"].sensitive_paths == ["auth/"]
    assert "lint" not in cfg.modules["api"].commands


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[modules.a]\ntest = "t"\n', "modules.a.path is required"),
        ('[modules.a]\npath = "/abs"\n', "modules.a.path must be a relative path"),
        ('[modules.a]\npath = "../x"\n', "must not contain '..'"),
        ('[modules.a]\npath = "x"\nbuild = "b"\n', "unknown key: modules.a.build"),
        ('[modules.a]\npath = "x"\ntest = 3\n', "modules.a.test must be"),
        ('[modules.a]\npath = "x"\nsensitive_paths = "s"\n', "must be a list"),
        ('[modules]\na = "x"\n', "modules.a must be a table"),
        ('[modules."a b"]\npath = "x"\n', "the name must match"),
    ],
)
def test_bad_module_tables_are_config_problems(tmp_path, text, message):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(text, encoding="utf-8")
    problems = sc.config_problems(tmp_path)
    assert any(message in p for p in problems), problems


# --- lint ---


def test_lint_accepts_declared_modules_and_items_without_modules(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert lint_lines(root) == []


def test_lint_rejects_an_undeclared_module(tmp_path, monkeypatch):
    files = {"B-001": item("todo", modules=["api", "ghost"])}
    root = project(tmp_path, monkeypatch, files=files)
    out = lint_lines(root)
    assert len(out) == 1
    assert "docs/backlog/B-001.md:5" in out[0] and "'ghost' is not declared" in out[0]


def test_lint_rejects_modules_without_any_config(tmp_path, monkeypatch):
    files = {"B-001": item("todo", modules=["api"])}
    root = project(tmp_path, monkeypatch, config="", files=files)
    assert any("'api' is not declared" in m for m in lint_lines(root))


def test_lint_rejects_a_modules_value_that_is_not_an_array_of_names(
    tmp_path, monkeypatch
):
    text = item("todo").replace('priority = "P2"', 'priority = "P2"\nmodules = "api"')
    root = project(tmp_path, monkeypatch, files={"B-001": text})
    assert any("modules must be an array" in m for m in lint_lines(root))


def test_lint_rejects_a_modules_array_over_several_lines(tmp_path, monkeypatch):
    text = item("todo").replace(
        'priority = "P2"', 'priority = "P2"\nmodules = [\n  "api",\n]'
    )
    root = project(tmp_path, monkeypatch, files={"B-001": text})
    assert any("must be on one line" in m for m in lint_lines(root))


# --- list / board / browse / stats / pick ---


def ids(capsys) -> list[str]:
    return [ln.split("\t")[0] for ln in capsys.readouterr().out.splitlines()]


def test_list_filters_by_module_and_multi_module_items_show_in_each(
    tmp_path, monkeypatch, capsys
):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["list", "--module", "api"]) == 0
    assert ids(capsys) == ["B-001", "B-003"]
    assert solo.main(["list", "--module", "web"]) == 0
    assert ids(capsys) == ["B-002", "B-003"]
    assert solo.main(["list"]) == 0
    assert len(ids(capsys)) == 4


def test_list_modules_appends_the_declared_modules_column(
    tmp_path, monkeypatch, capsys
):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["list", "--modules", "--quiet"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "B-002\tready\tP1\tweb only\tweb",
        "B-001\tready\tP2\tapi only\tapi",
        "B-004\ttodo\tP2\tnone\t-",
        "B-003\ttodo\tP3\tboth\tapi,web",
    ]


def test_an_undeclared_module_filter_is_an_error(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["list", "--module", "ghost"]) == 1
    assert "unknown module: ghost" in capsys.readouterr().err


def test_board_filters_by_module(tmp_path, monkeypatch):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["board", "--module", "web"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert "B-002" in html and "B-003" in html
    assert "B-001" not in html and "B-004" not in html


def test_board_does_not_block_an_item_on_a_dependency_of_another_module(
    tmp_path, monkeypatch
):
    files = {
        "B-001": item("done", modules=["api"]).replace(
            "created", "closed = 2026-12-09\ncreated"
        ),
        "B-002": item("todo", modules=["web"], depends=["B-001"]),
    }
    project(tmp_path, monkeypatch, files=files)
    assert solo.main(["board", "--module", "web"]) == 0
    html = (tmp_path / ".solo" / "cache" / "board.html").read_text(encoding="utf-8")
    assert "B-002" in html and "blocked by" not in html


def test_stats_counts_only_the_module(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["stats", "--module", "api"]) == 0
    total = capsys.readouterr().out.splitlines()
    assert total[-1].split() == ["total", "1", "1", "0", "0", "2"]


# declared out of alphabetical order, with a module (ops) that has no item
BY_MODULE_CONFIG = """
[modules.web]
path = "web"
[modules.ops]
path = "ops"
[modules.api]
path = "services/api"
"""


def module_table(out: str) -> list[list[str]]:
    """The rows of the module table of `stats`, header first."""
    lines = out.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("module "))
    rows = []
    for ln in lines[start:]:
        if not ln or ln.startswith("unchecked"):
            break
        rows.append(ln.split())
    return rows


def stats_out(capsys, *args) -> str:
    assert solo.main(["stats", *args]) == 0
    return capsys.readouterr().out


HEADER = ["module", "ready", "todo", "done", "dropped", "total"]


def test_stats_by_module_lists_every_module_in_definition_order(
    tmp_path, monkeypatch, capsys
):
    project(tmp_path, monkeypatch, config=BY_MODULE_CONFIG, files=FILES)
    assert module_table(stats_out(capsys, "--by-module")) == [
        HEADER,
        ["web", "1", "1", "0", "0", "2"],
        ["ops", "0", "0", "0", "0", "0"],
        ["api", "1", "1", "0", "0", "2"],
        ["-", "0", "1", "0", "0", "1"],
    ]


def test_stats_by_module_counts_an_item_in_each_of_its_modules(
    tmp_path, monkeypatch, capsys
):
    files = {
        "B-001": item("todo", modules=["web", "api"]),
        "B-002": item("todo"),
        "B-003": item("ready", modules=["ghost"]),
        "B-004": item("ready", modules=["api", "ghost", "api"]),
    }
    project(tmp_path, monkeypatch, config=BY_MODULE_CONFIG, files=files)
    out = stats_out(capsys, "--by-module")
    assert module_table(out)[1:] == [
        ["web", "0", "1", "0", "0", "1"],
        ["ops", "0", "0", "0", "0", "0"],
        ["api", "1", "1", "0", "0", "2"],
        ["-", "1", "1", "0", "0", "2"],
    ]
    totals = next(ln for ln in out.splitlines() if ln.startswith("total"))
    assert totals.split() == ["total", "2", "2", "0", "0", "4"]


def test_stats_without_by_module_is_unchanged(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    plain = stats_out(capsys)
    assert plain.splitlines() == [
        "priority   ready    todo    done dropped  total",
        "P1             1       0       0       0      1",
        "P2             1       1       0       0      2",
        "P3             0       1       0       0      1",
        "-              0       0       0       0      0",
        "total          2       2       0       0      4",
    ]
    # the option only appends the table
    assert stats_out(capsys, "--by-module").startswith(plain + "\nmodule ")


def test_stats_by_module_comes_before_the_manual_note(tmp_path, monkeypatch, capsys):
    text = item("done", modules=["api"]).replace("- [ ] ok", "- [ ] (manual) look")
    project(tmp_path, monkeypatch, files={"B-001": text})
    lines = stats_out(capsys, "--by-module").splitlines()
    assert lines[-1].startswith("unchecked (manual) criteria: 1")
    assert lines[-2].split()[0] == "-"


def test_stats_by_module_applies_the_filters(tmp_path, monkeypatch, capsys):
    files = dict(FILES)
    files["B-003"] = files["B-003"].replace("created", 'category = "security"\ncreated')
    project(tmp_path, monkeypatch, config=BY_MODULE_CONFIG, files=files)
    archive = tmp_path / "docs" / "backlog" / "archive"
    archive.mkdir()
    (archive / "B-005.md").write_text(item("done", modules=["api"]), encoding="utf-8")

    out = stats_out(capsys, "--by-module", "--category", "security", "--quiet")
    assert module_table(out)[1:] == [
        ["web", "0", "1", "0", "0", "1"],
        ["ops", "0", "0", "0", "0", "0"],
        ["api", "0", "1", "0", "0", "1"],
        ["-", "0", "0", "0", "0", "0"],
    ]
    out = stats_out(capsys, "--by-module", "--archived")
    assert module_table(out)[3] == ["api", "1", "1", "1", "0", "3"]
    out = stats_out(capsys, "--by-module", "--module", "api")
    assert module_table(out) == [HEADER, ["api", "1", "1", "0", "0", "2"]]


def test_stats_by_module_without_modules_is_an_error(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, config="", files={"B-001": item()})
    assert solo.main(["stats", "--by-module"]) != 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--by-module needs [modules.<name>]" in captured.err


def test_stats_help_describes_by_module(capsys):
    assert solo.main(["stats", "--help"]) == 0
    assert "--by-module" in capsys.readouterr().out


def test_browse_without_fzf_lists_the_module(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    monkeypatch.setenv("PATH", "/nonexistent")
    assert solo.main(["browse", "--module", "web"]) == 1
    assert ids(capsys) == ["B-002", "B-003"]


def test_loop_next_picks_only_items_of_the_module(tmp_path, monkeypatch, fake_gh):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    config = '[modules.api]\npath = "src"\n[modules.web]\npath = "web"\n'
    push_to_main(
        repo,
        {
            ".solo/config.toml": config,
            "docs/backlog/B-010.md": ready(priority="P1").replace(
                'priority = "P1"', 'priority = "P1"\nmodules = ["api"]'
            ),
            "docs/backlog/B-011.md": ready(priority="P3").replace(
                'priority = "P3"', 'priority = "P3"\nmodules = ["web"]'
            ),
        },
    )
    cfg = cfg_with(repo.work, config)
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    run = sl.start_run(cfg, NOW)
    # the highest priority item of the whole backlog is B-001/B-003 (no module): not picked
    out = sl.next_item(cfg, run, 1000.0, warn=lambda m: None, module="web")
    assert out == ("B-011", ""), out


# --- run ---


def run_in(tmp_path, monkeypatch, files, *args):
    root = project(tmp_path, monkeypatch, files=files)
    code = solo.main(["run", *args])
    out = root / "out.txt"
    return code, out.read_text(encoding="utf-8").split() if out.exists() else []


def test_run_uses_the_commands_of_the_item_modules_in_their_paths(
    tmp_path, monkeypatch
):
    root = project(tmp_path, monkeypatch, files=FILES)
    # `out.txt` is relative to the cwd of each command: it shows where each one ran
    assert solo.main(["run", "test", "--item", "B-001"]) == 0
    assert (root / "services" / "api" / "out.txt").read_text() == "api-test\n"
    assert not (root / "out.txt").exists()


def test_run_runs_every_module_and_falls_back_to_the_top_level_once(
    tmp_path, monkeypatch
):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["run", "test", "--item", "B-003"]) == 0
    # api declares test; web does not, so the top-level test runs once in the root
    assert (root / "services" / "api" / "out.txt").read_text() == "api-test\n"
    assert (root / "out.txt").read_text() == "top-test\n"
    assert not (root / "web" / "out.txt").exists()
    assert solo.main(["run", "lint", "--item", "B-003"]) == 0
    assert (root / "web" / "out.txt").read_text() == "web-lint\n"
    assert (root / "out.txt").read_text() == "top-test\ntop-lint\n"


def test_run_of_an_item_without_modules_uses_the_top_level_commands(
    tmp_path, monkeypatch
):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["run", "test", "--item", "B-004"]) == 0
    assert (root / "out.txt").read_text() == "top-test\n"


def test_run_stops_at_the_first_failing_module(tmp_path, monkeypatch):
    config = CONFIG.replace('test = "echo api-test >> out.txt"', 'test = "exit 4"')
    config += '\n[modules.cli]\npath = "web"\ntest = "echo cli >> out.txt"\n'
    files = {"B-001": item("ready", modules=["api", "cli"])}
    root = project(tmp_path, monkeypatch, config=config, files=files)
    assert solo.main(["run", "test", "--item", "B-001"]) == 4
    assert not (root / "web" / "out.txt").exists()


def test_run_finds_the_item_from_the_checked_out_branch(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, files=FILES)
    git(root, "init", "-b", "solo/B-001-2")
    assert solo.main(["run", "test"]) == 0
    assert (root / "services" / "api" / "out.txt").read_text() == "api-test\n"


def test_run_without_item_or_item_branch_uses_the_top_level(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["run", "test"]) == 0
    assert (root / "out.txt").read_text() == "top-test\n"


def test_run_of_an_unknown_item_is_an_error(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch, files=FILES)
    assert solo.main(["run", "test", "--item", "B-099"]) == 1
    assert "unknown item" in capsys.readouterr().err


def test_module_command_in_a_container_works_in_the_module_path(tmp_path):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(
        '[env]\nimage = "img"\n[modules.api]\npath = "services/api"\ntest = "t"\n',
        encoding="utf-8",
    )
    cfg = sc.load_config(tmp_path)
    argv = sc.build_argv(cfg, "test", "api")
    assert argv[argv.index("-w") + 1] == "/work/services/api"
    assert argv[argv.index("-v") + 1] == f"{tmp_path}:/work"


# --- security-signals ---


def test_sensitive_paths_of_the_item_modules_count_with_the_top_level(tmp_path):
    repo = make_repo(tmp_path)
    config = (
        '[security]\nsensitive_paths = ["top/"]\n'
        '[modules.api]\npath = "services/api"\nsensitive_paths = ["auth/"]\n'
        '[modules.web]\npath = "web"\nsensitive_paths = ["keys/"]\n'
    )
    push_to_main(repo, {".solo/config.toml": config})
    git(repo.work, "merge", "--ff-only", "origin/main")
    repo.cfg = sc.load_config(repo.work)
    for rel in ("services/api/auth/x.py", "web/keys/y.py", "top/z.py", "src/q.py"):
        p = repo.work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n", encoding="utf-8")
    assert ss.collect(repo.cfg, ["api"]).paths == [
        "services/api/auth/x.py",
        "top/z.py",
    ]
    assert ss.collect(repo.cfg, []).paths == ["top/z.py"]
    assert ss.collect(repo.cfg, ["api", "web"]).paths == [
        "services/api/auth/x.py",
        "top/z.py",
        "web/keys/y.py",
    ]


def test_security_signals_command_takes_the_modules_of_the_item(
    tmp_path, monkeypatch, capsys
):
    repo = make_repo(tmp_path)
    config = '[modules.api]\npath = "src"\nsensitive_paths = ["x.py"]\n'
    files = {
        ".solo/config.toml": config,
        "docs/backlog/B-010.md": item("ready", modules=["api"]),
    }
    push_to_main(repo, files)
    git(repo.work, "merge", "--ff-only", "origin/main")
    (repo.work / "src" / "x.py").write_text("x = 2\n", encoding="utf-8")
    monkeypatch.chdir(repo.work)
    assert solo.main(["security-signals", "--item", "B-010"]) == 0
    assert "src/x.py" in capsys.readouterr().out


def test_existing_config_without_modules_still_loads(tmp_path):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    assert sc.load_config(tmp_path).modules == {}
    assert Path(tmp_path).exists()


# --- avoiding the modules of open implementation pull requests ---

PR_B900 = json.dumps(
    [{"number": 9, "headRefName": "solo/B-900", "isDraft": False, "url": "u"}]
)


def avoid_files(pr_modules):
    return {
        "B-001": item("ready", "P2", "api only", modules=["api"]),
        "B-002": item("ready", "P1", "web only", modules=["web"]),
        "B-003": item("ready", "P3", "both", modules=["api", "web"]),
        "B-004": item("ready", "P2", "none"),
        "B-900": item("ready", "P2", "pr item", modules=pr_modules),
    }


def avoid_list(capsys, flag=True):
    args = ["list", "--status", "ready"] + (["--avoid-open-modules"] if flag else [])
    assert solo.main(args) == 0
    return ids(capsys)


def test_avoid_open_modules_drops_items_of_the_module_of_an_open_pr(
    tmp_path, monkeypatch, capsys, fake_gh
):
    project(tmp_path, monkeypatch, files=avoid_files(["api"]))
    fake_gh.on("pr list", stdout=PR_B900)
    # B-001 and B-003 touch api; B-900 itself is api too; web-only and module-less stay
    assert avoid_list(capsys) == ["B-002", "B-004"]


def test_avoid_open_modules_drops_every_module_of_a_multi_module_pr(
    tmp_path, monkeypatch, capsys, fake_gh
):
    project(tmp_path, monkeypatch, files=avoid_files(["api", "web"]))
    fake_gh.on("pr list", stdout=PR_B900)
    assert avoid_list(capsys) == ["B-004"]


def test_avoid_open_modules_keeps_all_when_the_pr_item_has_no_modules(
    tmp_path, monkeypatch, capsys, fake_gh
):
    project(tmp_path, monkeypatch, files=avoid_files(None))
    fake_gh.on("pr list", stdout=PR_B900)
    assert set(avoid_list(capsys)) == {"B-001", "B-002", "B-003", "B-004", "B-900"}


def test_avoid_open_modules_changes_nothing_without_open_prs(
    tmp_path, monkeypatch, capsys, fake_gh
):
    project(tmp_path, monkeypatch, files=avoid_files(["api"]))
    fake_gh.on("pr list", stdout="[]")
    assert avoid_list(capsys) == avoid_list(capsys, flag=False)


def test_loop_next_avoids_the_modules_of_open_prs(tmp_path, monkeypatch, fake_gh):
    repo = make_repo(tmp_path)
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    config = '[modules.api]\npath = "src"\n[modules.web]\npath = "web"\n'

    def with_modules(text, mods):
        return text.replace(
            'priority = "P2"',
            'priority = "P2"\nmodules = [' + ", ".join(f'"{m}"' for m in mods) + "]",
        )

    push_to_main(
        repo,
        {
            ".solo/config.toml": config,
            "docs/backlog/B-010.md": with_modules(ready(), ["api"]),
            "docs/backlog/B-011.md": with_modules(ready(), ["web"]),
            "docs/backlog/B-012.md": with_modules(ready(), ["api"]),
        },
    )
    cfg = cfg_with(repo.work, config)
    settle(repo.work)
    fake_gh.on(
        "pr list",
        stdout=json.dumps(
            [{"number": 5, "headRefName": "solo/B-010", "isDraft": True, "url": "u"}]
        ),
    )
    run = sl.start_run(cfg, NOW)
    # B-010 has the PR; B-012 shares its module api: only B-011 is left
    assert sl.next_item(cfg, run, 1000.0, warn=lambda m: None) == ("B-011", "")
    out = sl.next_item(cfg, run, 1000.0, warn=lambda m: None)
    assert out[0] is None and out[1].startswith("no-ready")
