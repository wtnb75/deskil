"""solo_skills: a project's overrides of the solo skills (`[skills.<skill>.<state>]` in the config).

A project can add to or replace the prompt of one state of a skill's flow, or change the
`max_visits` of a state, without copying the plugin. The flow engine does not know about this: the
entry point (`deskil.py`) hands it `overlay` below, which changes the parsed definition.

What cannot be overridden: states that run a command (`run`) or hand the work to a subagent
(`delegate`) take no prompt override; a state without a `max_visits` limit gets none (a limit
cannot be removed or added, only changed within a range); `[security]` is not reachable from here.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

OVERRIDE_KEYS = ("prompt_append", "prompt", "prompt_base_sha256", "max_visits")
MAX_VISITS_RANGE = (1, 100)
SHA256_RE = re.compile(r"[0-9a-f]{64}")
SOLO_PLUGIN = "solo"
# `plugins/solo` of the checkout this module comes from
CHECKOUT_PLUGIN = (
    Path(__file__).resolve().parent.parent.parent / "plugins" / SOLO_PLUGIN
)
# the definitions the wheel installs next to this module (see pyproject.toml)
BUNDLED_PLUGIN = Path(__file__).resolve().parent / "deskil_solo_plugin"


def prompt_sha256(text: str) -> str:
    """The value `prompt_base_sha256` must have for a base prompt (its text, UTF-8, no final newline)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def shape_problems(skills: object) -> list[str]:
    """Problems in the shape of the whole `[skills]` table (no skill definition is read)."""
    if not isinstance(skills, dict):
        return ["skills must be a table"]
    out: list[str] = []
    for skill, states in skills.items():
        if not isinstance(states, dict):
            out.append(f"skills.{skill} must be a table of states")
            continue
        for state, table in states.items():
            out.extend(_state_shape_problems(f"skills.{skill}.{state}", table))
    return out


def _state_shape_problems(where: str, table: object) -> list[str]:
    if not isinstance(table, dict):
        return [f"{where} must be a table"]
    out = [f"unknown key: {where}.{k}" for k in table if k not in OVERRIDE_KEYS]
    for key in ("prompt", "prompt_append"):
        if key in table and (not isinstance(table[key], str) or not table[key].strip()):
            out.append(f"{where}.{key} must be a non-empty string")
    if "prompt" in table and "prompt_append" in table:
        out.append(f"{where}: prompt and prompt_append cannot both be set")
    if "prompt" in table and "prompt_base_sha256" not in table:
        out.append(f"{where}: prompt needs prompt_base_sha256")
    if "prompt_base_sha256" in table:
        value = table["prompt_base_sha256"]
        if "prompt" not in table:
            out.append(f"{where}.prompt_base_sha256 has no effect without prompt")
        elif not isinstance(value, str) or not SHA256_RE.fullmatch(value):
            out.append(
                f"{where}.prompt_base_sha256 must be 64 lower-case hex digits (SHA-256)"
            )
    if "max_visits" in table:
        value = table["max_visits"]
        low, high = MAX_VISITS_RANGE
        if type(value) is not int or not low <= value <= high:
            out.append(
                f"{where}.max_visits must be an integer between {low} and {high}"
            )
    return out


@dataclass
class Applied:
    """The result of applying the overrides of one skill to its parsed definition."""

    raw: dict
    problems: list[str] = field(default_factory=list)  # the overrides cannot be used
    stale: list[str] = field(
        default_factory=list
    )  # a replaced prompt is not the one expected
    fingerprint: str = ""  # "" when nothing was changed


def _base_prompt(value: object, base_dir: Path) -> str | None:
    """The text of a state's prompt (a string or `{ file = ... }`), None when it cannot be read."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("file"), str):
        try:
            data = (base_dir / value["file"]).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return data.removesuffix("\n")
    return None


def apply_overrides(raw: dict, overrides: dict, skill: str, base_dir: Path) -> Applied:
    """Apply `[skills.<skill>]` (`overrides`: state -> table) to the parsed definition `raw`.

    `raw` is not changed. The tables are expected to have the shape `shape_problems` accepts.
    """
    states = raw.get("states")
    states = states if isinstance(states, dict) else {}
    result = Applied(raw=copy.deepcopy(raw))
    changed: dict[str, dict] = {}
    for sid, table in overrides.items():
        where = f"skills.{skill}.{sid}"
        st = states.get(sid)
        if not isinstance(st, dict):
            result.problems.append(f"{where}: the skill has no state {sid!r}")
            continue
        if "include" in st:
            result.problems.append(
                f"{where}: {sid!r} comes from an include and cannot be overridden"
            )
            continue
        new = result.raw["states"][sid]
        change: dict = {}
        if "prompt" in table or "prompt_append" in table:
            if "run" in st or "delegate" in st:
                kind = "run" if "run" in st else "delegate"
                result.problems.append(
                    f"{where}: a {kind} state takes no prompt override "
                    "(prompt, prompt_append)"
                )
            else:
                base = _base_prompt(st.get("prompt"), base_dir)
                if base is None:
                    result.problems.append(f"{where}: cannot read the base prompt")
                elif "prompt" in table:
                    actual = prompt_sha256(base)
                    if table.get("prompt_base_sha256") != actual:
                        result.stale.append(
                            f"{where}: prompt_base_sha256 does not match the base prompt "
                            f"of the skill (it is {actual}): the base prompt changed, so "
                            "check the replaced prompt and update the value"
                        )
                    new["prompt"] = table["prompt"]
                    change["prompt"] = table["prompt"]
                else:
                    text = (
                        base.rstrip("\n") + "\n\n" + table["prompt_append"].strip("\n")
                    )
                    new["prompt"] = text
                    change["prompt"] = text
        if "max_visits" in table:
            if "max_visits" not in st:
                result.problems.append(
                    f"{where}.max_visits: the state has no max_visits limit to change"
                )
            else:
                new["max_visits"] = table["max_visits"]
                change["max_visits"] = table["max_visits"]
        if change:
            changed[sid] = change
    if changed and not result.problems:
        blob = json.dumps(changed, sort_keys=True, ensure_ascii=False)
        result.fingerprint = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    return result


def read_flow(path: Path) -> dict | None:
    """The parsed flow definition at `path`, None when it cannot be read."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def is_solo_skill_flow(path: Path) -> bool:
    """Whether `path` is `<plugin>/skills/<skill>/flow.toml` of the solo plugin."""
    if path.name != "flow.toml" or path.parent.parent.name != "skills":
        return False
    return _plugin_name(path.parent.parent.parent) == SOLO_PLUGIN


def _plugin_name(plugin_dir: Path) -> str | None:
    try:
        data = json.loads(
            (plugin_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    name = data.get("name") if isinstance(data, dict) else None
    return name if isinstance(name, str) else None


def make_overlay(skills_table):
    """An overlay for the flow engine. `skills_table()` returns the config's `[skills]` table."""

    def run(raw: dict, path: Path) -> tuple[dict, str, list[str]]:
        if not is_solo_skill_flow(path):
            return raw, "", []
        table = skills_table()
        mine = table.get(path.parent.name) if isinstance(table, dict) else None
        if not mine:
            return raw, "", []
        skill = path.parent.name
        problems = shape_problems({skill: mine})
        if problems:
            raise ValueError("; ".join(problems))
        applied = apply_overrides(raw, mine, skill, path.parent)
        if applied.problems:
            raise ValueError("; ".join(applied.problems))
        warnings = [f"{m} (the override is used anyway)" for m in applied.stale]
        return applied.raw, applied.fingerprint, warnings

    return run


def _version_key(path: Path) -> tuple:
    """Sort key of a plugin cache directory: numeric parts compare as numbers ("0.10" > "0.9")."""
    parts = re.split(r"(\d+)", path.name)
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


def find_skills_dir(root: Path) -> Path | None:
    """The `skills` directory of the solo plugin, as far as it can be found, else None.

    In order: $CLAUDE_PLUGIN_ROOT, `plugins/solo` of the project, `plugins/solo` of the
    checkout this module comes from, then the newest solo plugin in the Claude plugin cache.
    Last, the definitions bundled with deskil (their version can differ from an installed plugin).
    """
    candidates: list[Path] = []
    env = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env:
        candidates.append(Path(env))
    candidates.append(root / "plugins" / SOLO_PLUGIN)
    candidates.append(CHECKOUT_PLUGIN)
    cache = Path.home() / ".claude" / "plugins" / "cache"
    try:
        found = sorted(cache.glob(f"*/{SOLO_PLUGIN}/*"), key=_version_key)
    except OSError:
        found = []
    candidates.extend(reversed(found))
    candidates.append(BUNDLED_PLUGIN)
    for plugin in candidates:
        if (plugin / "skills").is_dir() and _plugin_name(plugin) == SOLO_PLUGIN:
            return plugin / "skills"
    return None


def lint_problems(skills: dict, skills_dir: Path | None) -> list[str]:
    """Problems of the `[skills]` table against the real skill definitions.

    Skills and states that do not exist, overrides that cannot be applied, and a replaced prompt
    whose `prompt_base_sha256` does not match the base prompt. Without the solo plugin at hand
    (`skills_dir` is None) only the shape is checked, which the config check does.
    """
    if skills_dir is None:
        return []
    out: list[str] = []
    for skill, states in skills.items():
        flow_path = skills_dir / str(skill) / "flow.toml"
        raw = read_flow(flow_path) if flow_path.is_file() else None
        if raw is None:
            out.append(
                f"skills.{skill}: unknown skill (no {skill}/flow.toml in the solo plugin)"
            )
            continue
        applied = apply_overrides(raw, states, str(skill), flow_path.parent)
        out.extend(applied.problems)
        out.extend(applied.stale)
    if skills_dir == BUNDLED_PLUGIN / "skills":
        # the version your agent runs may differ, so say what was compared
        out = [
            f"{m} (checked against the definitions bundled with deskil)" for m in out
        ]
    return out
