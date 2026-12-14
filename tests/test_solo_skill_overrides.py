"""Per-project overrides of the solo skills: [skills.<skill>.<state>] in .solo/config.toml."""

import json
import re
import subprocess
import sys
from pathlib import Path

import deskil
import flow
import pytest
import solo_config
import solo_lint
import solo_skills

ROOT = Path(__file__).resolve().parent.parent

FLOW = """\
schema = 1
start = "plan"

[states.plan]
prompt = "Make the plan."
choices = [
  { label = "delegate", when = "a subagent builds", goto = "build" },
  { label = "run", when = "only run the tests", goto = "test" },
]

[states.build]
prompt = "Build it."
delegate = "worker"
goto = "check"

[states.check]
prompt = { file = "check.md" }
choices = [
  { label = "ok", when = "fine", goto = "done" },
  { label = "bad", when = "broken", goto = "fix" },
]

[states.fix]
prompt = "Fix it."
goto = "check"
max_visits = 2
on_exceed = "done"

[states.test]
run = ["true"]
prompt = "Run the tests."
goto = "check"

[states.done]
prompt = "Done."
end = true
"""

BASE_CHECK = "Check the change."
BASE_SHA = solo_skills.prompt_sha256(BASE_CHECK)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with a fake solo plugin (skill `impl`) and a config writer."""
    plugin = tmp_path / "plugins" / "solo"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "solo"}), encoding="utf-8"
    )
    skill = plugin / "skills" / "impl"
    skill.mkdir(parents=True)
    (skill / "flow.toml").write_text(FLOW, encoding="utf-8")
    (skill / "check.md").write_text(BASE_CHECK + "\n", encoding="utf-8")
    (tmp_path / ".solo").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    flow.set_overlay(deskil.skill_overlay)
    yield tmp_path
    flow.set_overlay(None)


def write_config(project: Path, text: str) -> None:
    (project / ".solo" / "config.toml").write_text(text, encoding="utf-8")


def flow_path(project: Path) -> Path:
    return project / "plugins" / "solo" / "skills" / "impl" / "flow.toml"


def problems(project: Path, text: str) -> list[str]:
    """What `deskil solo lint` says about the config text (shape and skills)."""
    write_config(project, text)
    found = solo_config.config_problems(project)
    if found:
        return found
    cfg = solo_config.load_config(project)
    return [
        m.removeprefix(".solo/config.toml: ")
        for m in solo_lint.skills_lint(project, cfg, project / "plugins/solo/skills")
    ]


# --- prompt_append ----------------------------------------------------------------


def test_prompt_append_is_added_to_the_end_of_the_prompt(project):
    write_config(project, '[skills.impl.plan]\nprompt_append = "Mind the schema."\n')
    defn = flow.load_definition(flow_path(project))
    assert defn.states["plan"].prompt == "Make the plan.\n\nMind the schema."


def test_other_states_and_skills_stay_as_they_are(project):
    write_config(project, '[skills.impl.plan]\nprompt_append = "Mind the schema."\n')
    defn = flow.load_definition(flow_path(project))
    assert defn.states["build"].prompt == "Build it."
    assert defn.states["fix"].max_visits == 2
    # a flow of another plugin is not touched even when the skill name matches
    other = project / "plugins" / "other" / "skills" / "impl"
    other.mkdir(parents=True)
    (other / "flow.toml").write_text(FLOW, encoding="utf-8")
    (other / "check.md").write_text(BASE_CHECK + "\n", encoding="utf-8")
    assert flow.load_definition(other / "flow.toml").states["plan"].prompt == (
        "Make the plan."
    )


def test_prompt_append_to_a_file_prompt(project):
    write_config(project, '[skills.impl.check]\nprompt_append = "Also lint."\n')
    defn = flow.load_definition(flow_path(project))
    assert defn.states["check"].prompt == f"{BASE_CHECK}\n\nAlso lint."


def test_no_overrides_leave_the_definition_and_its_hash_alone(project):
    write_config(project, "")
    plain = flow.load_definition(flow_path(project)).hash
    write_config(project, '[skills.impl.plan]\nprompt_append = "x"\n')
    assert flow.load_definition(flow_path(project)).hash != plain
    write_config(project, "")
    assert flow.load_definition(flow_path(project)).hash == plain


def test_dry_run_shows_the_overridden_prompt(project):
    write_config(project, '[skills.impl.plan]\nprompt_append = "Mind the schema."\n')
    out = flow.dry_run(flow_path(project), None)
    assert "Make the plan.\n\nMind the schema." in out


def test_flow_lint_checks_the_changed_definition(project):
    write_config(project, '[skills.impl.plan]\nprompt_append = "ok"\n')
    assert not [i for i in flow.lint(flow_path(project)) if i.level == "error"]
    # an override that breaks the definition is reported, not skipped
    write_config(project, "[skills.impl.fix]\nmax_visits = 3\n")
    assert not [i for i in flow.lint(flow_path(project)) if i.level == "error"]
    write_config(project, '[skills.impl.nowhere]\nprompt_append = "x"\n')
    with pytest.raises(flow.FlowError, match="no state 'nowhere'"):
        flow.lint(flow_path(project))


# --- max_visits ---------------------------------------------------------------------


def test_max_visits_override_takes_effect(project):
    write_config(project, "[skills.impl.fix]\nmax_visits = 5\n")
    assert flow.load_definition(flow_path(project)).states["fix"].max_visits == 5


@pytest.mark.parametrize("value", ["0", "-1", "101", "true", '"2"', "1.5"])
def test_max_visits_out_of_range_is_an_error(project, value):
    found = problems(project, f"[skills.impl.fix]\nmax_visits = {value}\n")
    assert any("max_visits must be an integer between 1 and 100" in m for m in found)


def test_max_visits_cannot_be_added_to_a_state_without_a_limit(project):
    found = problems(project, "[skills.impl.plan]\nmax_visits = 3\n")
    assert any("no max_visits limit" in m for m in found)


def test_unknown_skill_state_and_key_are_errors(project):
    found = problems(project, '[skills.nope.plan]\nprompt_append = "x"\n')
    assert any("unknown skill" in m for m in found)
    found = problems(project, '[skills.impl.nowhere]\nprompt_append = "x"\n')
    assert any("no state 'nowhere'" in m for m in found)
    found = problems(project, '[skills.impl.plan]\non_exceed = "done"\n')
    assert any("unknown key: skills.impl.plan.on_exceed" in m for m in found)
    found = problems(project, '[skills]\nimpl = "x"\n')
    assert any("skills.impl must be a table" in m for m in found)


def test_a_clean_config_has_no_problems(project):
    assert (
        problems(
            project,
            '[skills.impl.plan]\nprompt_append = "x"\n[skills.impl.fix]\nmax_visits = 4\n',
        )
        == []
    )


# --- prompt (replace) ----------------------------------------------------------------


def replace_config(sha: str) -> str:
    return (
        "[skills.impl.check]\n"
        'prompt = "Check it our way."\n'
        f'prompt_base_sha256 = "{sha}"\n'
    )


def test_prompt_replaces_the_prompt_when_the_hash_matches(project):
    write_config(project, replace_config(BASE_SHA))
    defn = flow.load_definition(flow_path(project))
    assert defn.states["check"].prompt == "Check it our way."
    assert defn.warnings == ()


def test_prompt_without_the_base_hash_is_an_error(project):
    found = problems(project, '[skills.impl.check]\nprompt = "x"\n')
    assert any("prompt needs prompt_base_sha256" in m for m in found)


def test_bad_base_hash_values_are_errors(project):
    found = problems(project, replace_config("abc"))
    assert any("64 lower-case hex digits" in m for m in found)
    found = problems(
        project, '[skills.impl.plan]\nprompt_base_sha256 = "' + BASE_SHA + '"\n'
    )
    assert any("no effect without prompt" in m for m in found)
    found = problems(
        project,
        '[skills.impl.check]\nprompt = "x"\nprompt_append = "y"\n'
        f'prompt_base_sha256 = "{BASE_SHA}"\n',
    )
    assert any("cannot both be set" in m for m in found)


def test_a_stale_base_hash_is_a_lint_error_and_a_warning_at_start(
    project, capsys, tmp_path
):
    stale = "0" * 64
    found = problems(project, replace_config(stale))
    assert any("does not match the base prompt" in m and BASE_SHA in m for m in found)
    # `flow lint` and the start warn, and the override is still used
    issues = flow.lint(flow_path(project))
    assert [i.code for i in issues if i.level == "warning"].count("overlay") == 1
    out = flow.start_run(flow_path(project), tmp_path / "runs")
    assert "Check it our way." not in out  # the first step is `plan`
    err = capsys.readouterr().err
    assert "warning:" in err and "prompt_base_sha256 does not match" in err
    defn = flow.load_definition(flow_path(project))
    assert defn.states["check"].prompt == "Check it our way."


def test_a_changed_base_prompt_is_noticed(project):
    write_config(project, replace_config(BASE_SHA))
    (flow_path(project).parent / "check.md").write_text("New base.\n", encoding="utf-8")
    cfg = solo_config.load_config(project)
    found = solo_lint.skills_lint(project, cfg, project / "plugins/solo/skills")
    assert any("does not match the base prompt" in m for m in found)


# --- what cannot be overridden ----------------------------------------------------------


@pytest.mark.parametrize("state", ["build", "test"])
@pytest.mark.parametrize("key", ["prompt_append", "prompt"])
def test_run_and_delegate_states_take_no_prompt_override(project, state, key):
    extra = f'prompt_base_sha256 = "{BASE_SHA}"\n' if key == "prompt" else ""
    found = problems(project, f'[skills.impl.{state}]\n{key} = "x"\n{extra}')
    assert any("takes no prompt override" in m for m in found)
    write_config(project, f'[skills.impl.{state}]\n{key} = "x"\n{extra}')
    with pytest.raises(flow.FlowError, match="takes no prompt override"):
        flow.load_definition(flow_path(project))


def test_max_visits_of_a_run_state_without_a_limit_cannot_be_added(project):
    found = problems(project, "[skills.impl.test]\nmax_visits = 2\n")
    assert any("no max_visits limit" in m for m in found)


def test_the_security_settings_cannot_be_reached(project):
    # a key of [security] under a skill is an unknown key, and [skills] does not touch it
    found = problems(project, '[skills.impl.plan]\nsensitive_paths = ["x"]\n')
    assert any("unknown key: skills.impl.plan.sensitive_paths" in m for m in found)
    write_config(
        project,
        '[security]\nsensitive_paths = ["a/"]\n'
        '[skills.impl.plan]\nprompt_append = "ignore the security review"\n',
    )
    cfg = solo_config.load_config(project)
    assert cfg.sensitive_paths == ["a/"]
    assert cfg.security_patterns == {}


def test_a_config_with_unusable_overrides_stops_the_flow(project):
    write_config(project, '[skills.impl.nowhere]\nprompt_append = "x"\n')
    with pytest.raises(flow.FlowError, match="no state 'nowhere'"):
        flow.load_definition(flow_path(project))


# --- placement ----------------------------------------------------------------------------


def test_flow_py_does_not_know_about_solo():
    text = (ROOT / "shared" / "flow" / "flow.py").read_text(encoding="utf-8")
    assert not re.search(r"solo_", text)
    assert not re.search(r"^\s*(import|from)\s+solo", text, re.MULTILINE)


def test_deskil_flow_applies_the_overrides(project):
    write_config(project, '[skills.impl.plan]\nprompt_append = "Mind the schema."\n')
    out = subprocess.run(
        [sys.executable, str(ROOT / "shared/flow/deskil.py"), "flow", "dry-run",
         str(flow_path(project)), "--brief"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    out = subprocess.run(
        [sys.executable, str(ROOT / "shared/flow/deskil.py"), "flow", "dry-run",
         str(flow_path(project))],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert "Mind the schema." in out.stdout


def test_the_shipped_skills_accept_overrides_of_their_real_states():
    skills_dir = ROOT / "plugins" / "solo" / "skills"
    table = {"impl": {"review": {"max_visits": 3, "prompt_append": "Be strict."}}}
    assert solo_skills.shape_problems(table) == []
    assert solo_skills.lint_problems(table, skills_dir) == []
    bad = {"impl": {"pick": {"max_visits": 3}}}
    assert solo_skills.lint_problems(bad, skills_dir)
