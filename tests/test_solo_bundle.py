"""The solo flow definitions bundled with deskil, used when no solo plugin is found."""

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import solo_skills

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "solo"
BUNDLE = "deskil_solo_plugin"


def make_plugin(plugin: Path) -> Path:
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "solo"}), encoding="utf-8"
    )
    (plugin / "skills").mkdir()
    return plugin


@pytest.fixture
def places(tmp_path, monkeypatch):
    """No solo plugin anywhere except the bundled one."""
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(solo_skills, "CHECKOUT_PLUGIN", tmp_path / "no-checkout")
    bundled = make_plugin(tmp_path / "site-packages" / BUNDLE)
    monkeypatch.setattr(solo_skills, "BUNDLED_PLUGIN", bundled)
    return tmp_path


def test_the_bundled_definitions_are_used_when_nothing_else_is_found(places):
    found = solo_skills.find_skills_dir(places / "project")
    assert found == solo_skills.BUNDLED_PLUGIN / "skills"


@pytest.mark.parametrize("where", ["env", "project", "checkout", "cache"])
def test_an_installed_plugin_wins_over_the_bundled_one(places, monkeypatch, where):
    plugin = {
        "env": places / "env-plugin",
        "project": places / "project" / "plugins" / "solo",
        "checkout": places / "no-checkout",
        "cache": places / "home/.claude/plugins/cache/deskil/solo/1.0.0",
    }[where]
    make_plugin(plugin)
    if where == "env":
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(plugin))
    assert solo_skills.find_skills_dir(places / "project") == plugin / "skills"


@pytest.mark.parametrize("plugin", ["feature-a", "feature-b"])
def test_hello_points_at_the_script_from_its_base_directory(plugin):
    skill = ROOT / "plugins" / plugin / "skills" / "hello"
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    assert "CLAUDE_PLUGIN_ROOT" not in text
    found = re.search(r'bash "<base directory>/([^"]+)" ' + plugin, text)
    assert found and (skill / found.group(1)).is_file()
    # the path goes through `skills/hello/../..`: the script must still name its plugin
    result = subprocess.run(
        ["bash", f"{skill}/{found.group(1)}", plugin],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert result.stdout == f"common.sh: hello from {plugin} (args: {plugin})\n"


def test_problems_found_with_the_bundled_definitions_say_so(places):
    skills_dir = solo_skills.find_skills_dir(places / "project")
    found = solo_skills.lint_problems({"nope": {}}, skills_dir)
    assert found and "bundled with deskil" in found[0]


def test_problems_of_an_installed_plugin_do_not_mention_the_bundle(places):
    plugin = make_plugin(places / "project" / "plugins" / "solo")
    found = solo_skills.lint_problems({"nope": {}}, plugin / "skills")
    assert found and "bundled with deskil" not in found[0]


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_the_wheel_brings_the_definitions_and_lint_finds_them(tmp_path):
    dist = tmp_path / "dist"
    venv = tmp_path / "venv"
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PLUGIN_ROOT"}

    def run(*cmd, cwd=tmp_path, extra=None):
        return subprocess.run(
            [str(c) for c in cmd], cwd=cwd, env={**env, **(extra or {})},
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    # `uv build` makes the sdist first and the wheel from it, so both must carry the files
    build = run("uv", "build", "--out-dir", dist, ROOT)
    assert build.returncode == 0, build.stderr
    (wheel,) = dist.glob("*.whl")

    needed = {f"{BUNDLE}/.claude-plugin/plugin.json"}
    for flow_file in PLUGIN.glob("skills/*/flow.toml"):
        needed.add(f"{BUNDLE}/{flow_file.relative_to(PLUGIN).as_posix()}")
        for name in re.findall(r'file\s*=\s*"([^"]+)"', flow_file.read_text("utf-8")):
            path = (flow_file.parent / name).relative_to(PLUGIN)
            needed.add(f"{BUNDLE}/{path.as_posix()}")
    with zipfile.ZipFile(wheel) as z:
        bundled = {n for n in z.namelist() if n.startswith(f"{BUNDLE}/")}
    assert bundled == needed

    assert run("uv", "venv", "--python", sys.executable, venv).returncode == 0
    install = run("uv", "pip", "install", "--python", venv / "bin/python", wheel)
    assert install.returncode == 0, install.stderr

    project = tmp_path / "project"
    (project / ".solo").mkdir(parents=True)
    (project / ".solo" / "config.toml").write_text(
        '[skills.nope.plan]\nprompt_append = "x"\n'
        '[skills.impl.nowhere]\nprompt_append = "x"\n',
        encoding="utf-8",
    )
    assert run("git", "init", "-q", cwd=project).returncode == 0
    lint = run(
        venv / "bin/deskil", "solo", "lint",
        cwd=project, extra={"HOME": str(tmp_path / "home")},
    )  # fmt: skip
    out = lint.stdout + lint.stderr
    assert lint.returncode != 0, out
    assert "skills.nope: unknown skill" in out
    assert "no state 'nowhere'" in out
    assert "bundled with deskil" in out
