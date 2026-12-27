"""Tests for the solo plugin: packaging, the init skill and its flow definition."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOLO = ROOT / "plugins" / "solo"
ENGINE = ROOT / "shared" / "flow" / "flow.py"
FLOW = SOLO / "skills" / "init" / "flow.toml"
SKILL = SOLO / "skills" / "init" / "SKILL.md"


def run_flow(*args, cwd):
    env = {
        k: v for k, v in os.environ.items() if k not in ("FLOW_CMD", "FLOW_STATE_DIR")
    }
    return subprocess.run(
        [sys.executable, str(ENGINE), *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def visited(results, cwd):
    res = run_flow("dry-run", FLOW, "--results", ",".join(results), cwd=cwd)
    assert res.returncode == 0, res.stdout + res.stderr
    return [
        line[1 : line.index("]")]
        for line in res.stdout.splitlines()
        if line.startswith("[") and "(run: dry-run)" in line
    ]


def test_marketplace_lists_solo():
    market = json.loads(
        (ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    entry = next(p for p in market["plugins"] if p["name"] == "solo")
    assert entry["source"] == "./plugins/solo" and entry["description"]


def test_plugin_json_names_solo():
    data = json.loads(
        (SOLO / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert data["name"] == "solo" and data["license"] and data["description"]
    assert "version" not in data


def test_skill_frontmatter():
    lines = SKILL.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---"
    fm = dict(line.split(": ", 1) for line in lines[1 : lines.index("---", 1)])
    assert fm["name"] == "init" and fm["description"]
    assert (
        fm["allowed-tools"]
        == "Bash(deskil --version), Bash(deskil flow:*), Bash(deskil solo:*)"
    )


def test_skill_checks_the_versions_first():
    text = SKILL.read_text(encoding="utf-8")
    assert "deskil --version" in text and "deskil solo --version" in text
    assert "deskil flow start <base directory>/flow.toml" in text
    assert "`Base directory for this skill:`" in text
    assert "CLAUDE_PLUGIN_ROOT" not in text


def test_flow_lints_clean(tmp_path):
    res = run_flow("lint", FLOW, cwd=tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr


def test_flow_does_not_use_run():
    # an installed plugin is outside git, so `run` would refuse to execute
    assert not re.search(r"^\s*run\s*=", FLOW.read_text(encoding="utf-8"), re.MULTILINE)


def test_no_project_specific_tool_commands():
    for path in (SKILL, FLOW):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"`(go|pnpm|npm|cargo|golangci-lint)\b", text), path


def test_path_without_legacy_backlog(tmp_path):
    assert visited(["ok", "approved", "none"], tmp_path) == [
        "doctor",
        "survey",
        "propose_config",
        "write_config",
        "find_legacy",
        "show_setup",
    ]


def test_path_with_legacy_backlog(tmp_path):
    assert visited(["ok", "approved", "exists", "approved"], tmp_path) == [
        "doctor",
        "survey",
        "propose_config",
        "write_config",
        "find_legacy",
        "convert",
        "confirm_counts",
        "cleanup",
        "show_setup",
    ]


def test_conversion_can_be_revised_after_counts_are_shown(tmp_path):
    out = visited(["ok", "approved", "exists", "revise", "approved"], tmp_path)
    assert out.count("convert") == 2 and out[-1] == "show_setup"


def test_init_explains_how_to_publish_the_migration():
    text = FLOW.read_text(encoding="utf-8")
    assert "deskil solo publish" in text and "--include" in text


def test_readme_documents_publish_and_all_skills():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "deskil solo publish" in readme
    for skill in ("init", "idea", "prio", "refine", "impl", "triage", "verify"):
        assert f"`{skill}`" in readme
    assert "Only `init` exists so far" not in readme


def test_readme_introduces_loop_and_links_to_wiki():
    # The details of the loop live in the wiki; the README keeps the entrance.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in (
        "`loop`",
        "branch protection",
        "/wiki/Usage-Solo-Loop",
    ):
        assert needle in readme, needle


def test_init_shows_only_deskil_and_project_permissions():
    text = FLOW.read_text(encoding="utf-8")
    for needle in (
        "Bash(deskil solo:*)",
        "Bash(deskil flow:*)",
        "Bash(deskil --version)",
    ):
        assert needle in text, needle
    # no rule for git or gh at all: the flows do those through `deskil solo`, which checks
    # the arguments itself (an allow-rule with a wildcard is not a security boundary)
    assert "Bash(git" not in text and "Bash(gh" not in text
    assert "gh pr merge" in text and "deskil solo merge" in text
    lowered = text.lower()
    assert "not a security boundary" in lowered
    assert "branch protection" in lowered and "required" in lowered
    assert "do not edit any settings file" in lowered


def test_init_warns_that_up_to_date_branches_limit_parallel_waves():
    text = " ".join(FLOW.read_text(encoding="utf-8").split())
    assert "Require branches to be up to date before merging" in text
    assert "second and later pull requests of a parallel wave" in text
    assert "`[loop] parallel` at 1" in text


def test_loop_ideas_are_in_the_backlog():
    backlog = ROOT / "docs" / "backlog"
    titles = [
        p.read_text(encoding="utf-8")
        for p in backlog.glob("B-*.md")
        if "solo:" in p.read_text(encoding="utf-8").split("+++")[1]
    ]
    joined = "\n".join(titles)
    assert "rateLimits" in joined or "利用枠" in joined
    assert "--required" in joined or "必須チェック" in joined


def test_init_ignores_flow_run_state_too():
    text = FLOW.read_text(encoding="utf-8")
    assert ".flow/" in text and ".solo/cache/" in text


def test_readme_introduces_wiki_skill():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("`wiki`", "/wiki/Usage-Solo-Wiki"):
        assert needle in readme, needle


def test_init_asks_about_the_wiki_settings():
    text = FLOW.read_text(encoding="utf-8")
    assert "wiki" in text.lower() and "loop table" in text
    assert "wiki table" in text.lower()
