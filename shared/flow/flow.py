#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""flow: a deterministic state-machine runner for step-by-step skills.

Python 3.11+, standard library only. It uses the sibling modules `atomic`, `timeline` and
`usage` in this directory, and does not know about solo: the entry point (`deskil.py`) may pass
`default_state_dir` to `main` to say where the runs go when no option or variable names a place,
and an `overlay` to change a definition after it is read (see `set_overlay`).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import posixpath
import random
import re
import shlex
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import timeline as timeline_mod
import usage
from atomic import write_atomic

try:
    import fcntl
except ImportError:  # Windows: runs are not locked
    fcntl = None

# The version of the deskil command. A plain string literal: pyproject.toml reads it statically.
__version__ = "1.1.0"

# ---------------------------------------------------------------------------
# errors and issues
# ---------------------------------------------------------------------------


class FlowError(Exception):
    """A user-facing error. The CLI prints it without a traceback."""


@dataclass(frozen=True)
class Issue:
    """One finding reported by the linter."""

    level: str  # "error", "warning" or "info"
    code: str
    where: str
    message: str


# ---------------------------------------------------------------------------
# reading definitions
# ---------------------------------------------------------------------------


def read_source(path: Path) -> bytes:
    """Read a file's bytes, converting I/O errors into FlowError."""
    try:
        return path.read_bytes()
    except OSError as e:
        raise FlowError(f"{path}: cannot read file ({e.strerror})") from e


ENGINE_RE = re.compile(r"^>=\s*(\d+)\.(\d+)(?:\.(\d+))?$")


def check_engine(raw: dict, path: Path | None = None) -> None:
    """Stop if the definition asks for a newer engine than this one.

    A missing or badly formed `engine` passes here: the linter reports a bad value.
    """
    req = raw.get("engine")
    m = ENGINE_RE.match(req) if isinstance(req, str) else None
    if m is None:
        return
    need = tuple(int(g or 0) for g in m.groups())
    have = tuple(int(n) for n in __version__.split("."))
    if need > have:
        shown = ".".join(g for g in m.groups() if g is not None)
        where = f"{path}: " if path else ""
        raise FlowError(
            f"{where}this definition needs deskil {shown} or newer "
            f"(installed: {__version__}); run `uv tool upgrade deskil`"
        )


def parse_toml(path: Path, data: bytes) -> dict:
    """Parse TOML text read from `path`, converting encoding and syntax errors into FlowError.

    Every command reads definitions through here, so the engine version is checked once, here.
    """
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except UnicodeDecodeError as e:
        raise FlowError(f"{path}: not valid UTF-8 ({e.reason})") from e
    except tomllib.TOMLDecodeError as e:
        raise FlowError(f"{path}: {e}") from e
    check_engine(raw, path)
    return raw


def read_toml(path: Path) -> dict:
    """Parse a TOML file, converting I/O and syntax errors into FlowError."""
    return parse_toml(path, read_source(path))


# An overlay changes the root file of a definition after it is parsed and before it is linted,
# so that lint, dry-run and runs all see the changed definition. It gets the parsed definition and
# its resolved path and returns (the definition to use, a fingerprint of the change, warnings). The
# fingerprint is "" when nothing was changed; otherwise it is mixed into the definition hash, so a
# change of the overlay is noticed like a change of the file. The engine knows nothing else about it.
Overlay = Callable[[dict, Path], tuple[dict, str, list[str]]]
_overlay: Overlay | None = None


def set_overlay(overlay: Overlay | None) -> None:
    """Install (or, with None, remove) the overlay applied to every definition that is read."""
    global _overlay
    _overlay = overlay


def _apply_overlay(raw: dict, path: Path) -> tuple[dict, str, list[str]]:
    if _overlay is None:
        return raw, "", []
    return _overlay(raw, Path(path).resolve())


# ---------------------------------------------------------------------------
# linter: schema checks
# ---------------------------------------------------------------------------

ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LABEL_RE = re.compile(r"^[A-Za-z0-9_]+$")

TOP_KEYS = {"schema", "engine", "start", "notes", "args", "states"}
ARG_KEYS = {"required", "default"}
# A reference to a start argument in a prompt, a note or a choice criterion.
ARG_REF_RE = re.compile(r"\{\{arg\.([^{}\s]*)\}\}")
# A reference to the id of the flow run, in the same texts.
RUN_ID_REF = "{{run.id}}"
NOTES_KEYS = {"always", "common"}
STATE_KEYS = {
    "prompt",
    "notes",
    "goto",
    "choices",
    "end",
    "max_visits",
    "on_exceed",
    "delegate",
    "gate",
    "run",
    "timeout",
    "cwd",
    "output_lines",
    "include",
    "exits",
}
# An include state is replaced by the states of another definition; it takes only these keys.
INCLUDE_KEYS = ("include", "exits")
# Joins a state id and an included state id in the expanded definition (`<state>__<sub state>`).
INCLUDE_SEP = "__"
# Options that only make sense together with `run`.
RUN_OPTION_KEYS = ("timeout", "cwd", "output_lines")
DEFAULT_TIMEOUT = 300
DEFAULT_OUTPUT_LINES = 100
DEFAULT_REF = "main"
# The only variable flow expands in a `run` argument: the directory of the definition file.
DEF_DIR_VAR = "${DEF_DIR}"
VARIABLE_RE = re.compile(r"\$\{[^}]*\}")
CHOICE_KEYS = {"label", "when", "goto"}
# Subagent type names, optionally namespaced by a plugin (e.g. "reviewer", "plugin:agent").
AGENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]*$")


def _err(issues: list[Issue], code: str, where: str, message: str) -> None:
    issues.append(Issue("error", code, where, message))


def expand_argv(argv: list[str], base_dir: Path) -> list[str]:
    """Replace ${DEF_DIR} in each argument with the definition's directory; nothing else changes."""
    return [a.replace(DEF_DIR_VAR, str(base_dir)) for a in argv]


def _check_keys(obj: dict, allowed: set[str], where: str, issues: list[Issue]) -> None:
    for key in obj:
        if key not in allowed:
            _err(issues, "unknown-key", where, f"unknown key '{key}'")


def _check_text(value: object, where: str, base_dir: Path, issues: list[Issue]) -> None:
    """A text value is a string or a table of the form { file = "relative/path" }."""
    if isinstance(value, str):
        return
    if not (
        isinstance(value, dict)
        and set(value) == {"file"}
        and isinstance(value["file"], str)
    ):
        _err(issues, "type", where, 'expected a string or { file = "path" }')
        return
    rel = Path(value["file"])
    base = base_dir.resolve()
    try:
        target = (base / rel).resolve()
        # `..` is refused (like in cwd): its meaning depends on the links on the way.
        outside = (
            rel.is_absolute() or ".." in rel.parts or not target.is_relative_to(base)
        )
        is_file = not outside and target.is_file()
    except ValueError:  # e.g. an embedded NUL character
        _err(issues, "file-missing", where, f"invalid file path: {value['file']!r}")
        return
    if outside:
        _err(
            issues,
            "file-outside",
            where,
            f"'{value['file']}' is outside the definition directory",
        )
    elif not is_file:
        _err(issues, "file-missing", where, f"file not found: {value['file']}")


def _check_args(args: object, issues: list[Issue]) -> None:
    """Check the [args] table: names, and `required` / `default` of each argument."""
    if not isinstance(args, dict):
        _err(issues, "type", "args", "args must be a table")
        return
    for name, spec in args.items():
        where = f"args.{name}"
        if not ID_RE.match(name):
            _err(issues, "arg-name", where, f"argument name must match {ID_RE.pattern}")
        if not isinstance(spec, dict):
            _err(issues, "type", where, "an argument must be a table")
            continue
        _check_keys(spec, ARG_KEYS, where, issues)
        if "required" in spec and type(spec["required"]) is not bool:
            _err(issues, "type", f"{where}.required", "required must be true or false")
        if "default" in spec and not isinstance(spec["default"], str):
            _err(issues, "type", f"{where}.default", "default must be a string")
        if spec.get("required") is True and "default" in spec:
            _err(
                issues,
                "arg-default-required",
                where,
                "a required argument cannot have a default",
            )


def _check_arg_refs(raw: dict, issues: list[Issue]) -> None:
    """Every {{arg.NAME}} in the inline texts of the root definition must be declared."""
    declared = set(raw.get("args", {}))
    notes = raw.get("notes", {})
    texts: list[tuple[str, object]] = [
        (f"notes.always[{i}]", v) for i, v in enumerate(notes.get("always", []))
    ]
    texts += [(f"notes.common.{n}", v) for n, v in notes.get("common", {}).items()]
    for sid, st in raw["states"].items():
        texts.append((f"states.{sid}.prompt", st.get("prompt")))
        for i, ch in enumerate(st.get("choices", [])):
            texts.append((f"states.{sid}.choices[{i}].when", ch.get("when")))
    for where, value in texts:
        if not isinstance(value, str):
            continue
        for name in ARG_REF_RE.findall(value):
            if name not in declared:
                _err(issues, "unknown-arg", where, f"argument '{name}' is not declared")


def _check_merged_arg_refs(
    merged: dict,
    declared: set[str],
    base_dir: Path,
    issues: list[Issue],
    sources: dict[Path, bytes] | None = None,
) -> None:
    """Check {{arg.NAME}} in the texts of an expanded definition, including parts and { file } texts.

    A part cannot be checked alone (it has no [args] of its own that apply), so this runs on the
    expanded definition against the root's [args]. Inline texts of the root are already checked
    by _check_arg_refs; only the other texts are read here.
    """
    # (where, text, from a part): inline texts of the root are skipped, those of a part are not
    texts: list[tuple[str, object, bool]] = [
        (f"notes.common.{n}", v, INCLUDE_SEP in n)
        for n, v in merged["notes"]["common"].items()
    ]
    for sid, st in merged["states"].items():
        sub = INCLUDE_SEP in sid
        texts.append((f"states.{sid}.prompt", st["prompt"], sub))
        texts += [
            (f"states.{sid}.notes.always[{i}]", v, sub)
            for i, v in enumerate(st.get("_always", []))
        ]
        for i, ch in enumerate(st.get("choices", [])):
            texts.append((f"states.{sid}.choices[{i}].when", ch["when"], sub))
    seen: set[tuple[str, str]] = set()
    for where, value, sub in texts:
        if isinstance(value, dict):
            try:
                p = base_dir / value["file"]
                if sources is not None and p not in sources:
                    sources[p] = read_source(p)  # kept: the build reads it from here
                value = read_text_value(value, base_dir, sources)
            except (FlowError, OSError):
                continue  # a missing or unreadable file is reported elsewhere
        elif not isinstance(value, str) or not sub:
            continue
        for name in ARG_REF_RE.findall(value):
            if name not in declared and (value, name) not in seen:
                seen.add((value, name))  # the same text is reported once
                _err(issues, "unknown-arg", where, f"argument '{name}' is not declared")


# A snake_case identifier (it has an underscore) that stands alone, not part of a path or option.
SNAKE_MENTION_RE = re.compile(
    r"(?<![\w.\-/$#])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w(/\-]|\.\w)"
)
# A state id in the form the engine prints it: [id].
BRACKET_MENTION_RE = re.compile(r"(?<!\[)\[([A-Za-z_][A-Za-z0-9_]+)\](?![(:\[])")
# An inline code span. [id] beside other code in one is a quotation (`[loop] parallel`).
CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")


def _load_text(
    value: object, base_dir: Path, sources: dict[Path, bytes] | None
) -> str | None:
    """Read a prompt or criterion text; None if its file is missing or unreadable."""
    try:
        if sources is not None and isinstance(value, dict):
            p = base_dir / value["file"]
            if p not in sources:
                sources[p] = read_source(p)  # kept: the build reads it from here
        return read_text_value(value, base_dir, sources)
    except (FlowError, OSError):
        return None  # a missing or unreadable file is reported elsewhere


def _check_state_mentions(
    raw: dict,
    merged: dict,
    base_dir: Path,
    issues: list[Issue],
    sources: dict[Path, bytes] | None = None,
) -> None:
    """Warn about words in prompts and criteria that look like a state id but match none.

    A rename fixes the TOML references only, so an old id can stay behind in the prose. Only
    snake_case words and [id] forms are checked, which keeps generic nouns out. Texts of
    included parts are skipped (their ids are local to the part).
    """
    known = set(raw["states"]) | set(merged["states"]) | set(raw.get("args", {}))
    known |= {sid.rsplit(INCLUDE_SEP, 1)[-1] for sid in merged["states"]}
    known |= set(merged["notes"]["common"]) | STATE_KEYS | set(TOP_KEYS)
    for st in merged["states"].values():
        known |= {ch["label"] for ch in st.get("choices", []) if "label" in ch}
    texts: list[tuple[str, object]] = []
    for sid, st in merged["states"].items():
        if INCLUDE_SEP in sid:
            continue
        texts.append((f"states.{sid}.prompt", st["prompt"]))
        for i, ch in enumerate(st.get("choices", [])):
            texts.append((f"states.{sid}.choices[{i}].when", ch["when"]))
    for where, value in texts:
        text = _load_text(value, base_dir, sources)
        if text is None:
            continue
        text = ARG_REF_RE.sub("", text)
        prose = CODE_SPAN_RE.sub(
            lambda m: m[0] if BRACKET_MENTION_RE.fullmatch(m[1].strip()) else " ", text
        )
        words = SNAKE_MENTION_RE.findall(text) + BRACKET_MENTION_RE.findall(prose)
        for word in dict.fromkeys(words):  # once per text, in order
            if word not in known:
                issues.append(
                    Issue(
                        "warning",
                        "unknown-state-mention",
                        where,
                        f"'{word}' looks like a state id but no state has that id",
                    )
                )


# A command a prompt tells the agent to run; a failure of these is common and needs an exit.
COMMAND_MENTION_RE = re.compile(
    r"(?<![\w./\-])(git|gh|docker|npm|pnpm|uv|curl|kubectl)(?![\w/\-]|\.\w)",
    re.ASCII,  # a Japanese particle right after the command must not hide it
)


def _check_failure_exit(
    merged: dict,
    base_dir: Path,
    issues: list[Issue],
    sources: dict[Path, bytes] | None = None,
) -> None:
    """Hint that a state which runs a command has a single choice, so no failure exit.

    Only a hint (info): the match is a word list, so prose can trigger it. Texts of included
    parts are skipped, as in _check_state_mentions.
    """
    for sid, st in merged["states"].items():
        if INCLUDE_SEP in sid or len(st.get("choices", [])) != 1:
            continue
        text = _load_text(st["prompt"], base_dir, sources)
        m = COMMAND_MENTION_RE.search(text) if text is not None else None
        if m:
            issues.append(
                Issue(
                    "info",
                    "no-failure-exit",
                    f"states.{sid}",
                    f"the prompt mentions '{m.group(1)}' but the only choice is the success path;"
                    " consider a choice for when the command fails",
                )
            )


def _check_target(
    value: object, where: str, state_ids: set[str], issues: list[Issue]
) -> None:
    """A transition target must be the id of an existing state."""
    if isinstance(value, str):
        if value not in state_ids:
            _err(issues, "missing-target", where, f"target state not found: {value!r}")
    elif value is None:
        _err(issues, "missing-target", where, "target state is missing")
    else:
        _err(issues, "type", where, "target must be a state id (a string)")


def _check_notes(notes: object, base_dir: Path, issues: list[Issue]) -> set[str]:
    """Check the [notes] table and return the names defined in notes.common."""
    common_names: set[str] = set()
    if not isinstance(notes, dict):
        _err(issues, "type", "notes", "notes must be a table")
        return common_names
    _check_keys(notes, NOTES_KEYS, "notes", issues)
    always = notes.get("always", [])
    if not isinstance(always, list):
        _err(issues, "type", "notes.always", "notes.always must be a list")
    else:
        for i, item in enumerate(always):
            _check_text(item, f"notes.always[{i}]", base_dir, issues)
    common = notes.get("common", {})
    if not isinstance(common, dict):
        _err(issues, "type", "notes.common", "notes.common must be a table")
    else:
        for name, item in common.items():
            common_names.add(name)
            _check_text(item, f"notes.common.{name}", base_dir, issues)
    return common_names


def _check_choices(
    choices: object,
    where: str,
    state_ids: set[str],
    base_dir: Path,
    issues: list[Issue],
) -> None:
    if not isinstance(choices, list) or not choices:
        _err(issues, "type", where, "choices must be a non-empty list of tables")
        return
    seen: set[str] = set()
    for i, ch in enumerate(choices):
        cw = f"{where}.choices[{i}]"
        if not isinstance(ch, dict):
            _err(issues, "type", cw, "a choice must be a table")
            continue
        _check_keys(ch, CHOICE_KEYS, cw, issues)
        label = ch.get("label")
        if not isinstance(label, str) or not LABEL_RE.match(label):
            _err(
                issues,
                "label-format",
                cw,
                f"label must match {LABEL_RE.pattern}: {label!r}",
            )
        elif label in seen:
            _err(issues, "label-duplicate", cw, f"duplicate label '{label}'")
        else:
            seen.add(label)
        if "when" not in ch:
            _err(issues, "when-missing", cw, "a choice needs 'when' (the criterion)")
        else:
            _check_text(ch["when"], f"{cw}.when", base_dir, issues)
        _check_target(ch.get("goto"), f"{cw}.goto", state_ids, issues)


def _check_run(st: dict, where: str, issues: list[Issue]) -> None:
    """Check `run` (a command as an argument list) and its options."""
    if "run" in st:
        argv = st["run"]
        if not (
            isinstance(argv, list)
            and argv
            and all(isinstance(a, str) and a for a in argv)
        ):
            _err(
                issues,
                "type",
                f"{where}.run",
                "run must be a non-empty list of non-empty strings",
            )
        else:
            for a in argv:
                for var in VARIABLE_RE.findall(a):
                    if var != DEF_DIR_VAR:
                        issues.append(
                            Issue(
                                "warning",
                                "unknown-variable",
                                f"{where}.run",
                                f"'{var}' is not expanded (only {DEF_DIR_VAR} is) and is passed as is",
                            )
                        )
    else:
        for key in RUN_OPTION_KEYS:
            if key in st:
                _err(
                    issues,
                    "option-without-run",
                    f"{where}.{key}",
                    f"{key} has no effect without run",
                )
    for key in ("timeout", "output_lines"):
        if key in st and (type(st[key]) is not int or st[key] < 1):
            _err(issues, "type", f"{where}.{key}", f"{key} must be an integer >= 1")
    if "cwd" in st:
        cwd = st["cwd"]
        if not isinstance(cwd, str) or not cwd:
            _err(
                issues, "type", f"{where}.cwd", "cwd must be a relative path (a string)"
            )
        elif Path(cwd).is_absolute() or ".." in Path(cwd).parts:
            _err(
                issues,
                "cwd-outside",
                f"{where}.cwd",
                f"'{cwd}' must stay inside the definition directory",
            )


def _check_include(
    st: dict, where: str, state_ids: set[str], issues: list[Issue]
) -> None:
    """Check an include state: only `include` (a path) and `exits` (end state id -> state id)."""
    for key in st:
        if key in STATE_KEYS and key not in INCLUDE_KEYS:
            _err(
                issues,
                "include-with-other-keys",
                f"{where}.{key}",
                f"'{key}' cannot be used with include",
            )
    if not isinstance(st["include"], str) or not st["include"]:
        _err(issues, "type", f"{where}.include", "include must be a path (a string)")
    exits = st.get("exits", {})
    if not isinstance(exits, dict):
        _err(
            issues,
            "type",
            f"{where}.exits",
            "exits must be a table of end state id = state id",
        )
        return
    for end_id, target in exits.items():
        _check_target(target, f"{where}.exits.{end_id}", state_ids, issues)


def _check_state(
    sid: str,
    st: object,
    state_ids: set[str],
    common: set[str],
    base_dir: Path,
    issues: list[Issue],
) -> None:
    where = f"states.{sid}"
    if not ID_RE.match(sid):
        _err(issues, "id-format", where, f"state id must match {ID_RE.pattern}")
    if not isinstance(st, dict):
        _err(issues, "type", where, "a state must be a table")
        return
    _check_keys(st, STATE_KEYS, where, issues)
    if "include" in st:
        _check_include(st, where, state_ids, issues)
        return
    if "exits" in st:
        _err(
            issues,
            "exits-without-include",
            f"{where}.exits",
            "exits has no effect without include",
        )

    if "prompt" not in st:
        _err(issues, "prompt-missing", where, "a state needs 'prompt'")
    else:
        _check_text(st["prompt"], f"{where}.prompt", base_dir, issues)

    if "notes" in st:
        names = st["notes"]
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            _err(issues, "type", f"{where}.notes", "notes must be a list of names")
        else:
            for n in names:
                if n not in common:
                    _err(
                        issues,
                        "note-undefined",
                        f"{where}.notes",
                        f"'{n}' is not in notes.common",
                    )

    is_end = st.get("end") is True
    if "end" in st and not isinstance(st["end"], bool):
        _err(issues, "type", f"{where}.end", "end must be true or false")
    if is_end and any(
        k in st
        for k in (
            "goto",
            "choices",
            "max_visits",
            "on_exceed",
            "delegate",
            "gate",
            "run",
        )
    ):
        _err(
            issues,
            "end-with-transition",
            where,
            "an end state cannot have goto/choices/max_visits/on_exceed/delegate/gate/run",
        )
    else:
        count = sum(1 for k in ("goto", "choices") if k in st) + (1 if is_end else 0)
        if count != 1:
            _err(
                issues,
                "transition-count",
                where,
                "exactly one of goto / choices / end is required",
            )

    if "delegate" in st:
        agent = st["delegate"]
        if not isinstance(agent, str) or not AGENT_RE.match(agent):
            _err(
                issues,
                "type",
                f"{where}.delegate",
                f"delegate must be an agent name matching {AGENT_RE.pattern}",
            )

    if "gate" in st and not isinstance(st["gate"], bool):
        _err(issues, "type", f"{where}.gate", "gate must be true or false")
    if st.get("gate") is True and "delegate" in st:
        _err(
            issues,
            "gate-with-delegate",
            where,
            "gate cannot be combined with delegate: a subagent cannot ask the user",
        )

    _check_run(st, where, issues)

    if "goto" in st:
        _check_target(st["goto"], f"{where}.goto", state_ids, issues)
    if "choices" in st:
        _check_choices(st["choices"], where, state_ids, base_dir, issues)

    mv = st.get("max_visits")
    if "max_visits" in st and (type(mv) is not int or mv < 1):
        _err(
            issues, "type", f"{where}.max_visits", "max_visits must be an integer >= 1"
        )
    if "max_visits" in st and "on_exceed" not in st and not is_end:
        _err(issues, "on-exceed-missing", where, "max_visits requires on_exceed")
    if "on_exceed" in st:
        _check_target(st["on_exceed"], f"{where}.on_exceed", state_ids, issues)
        if "max_visits" not in st and not is_end:
            _err(
                issues,
                "on-exceed-without-max-visits",
                where,
                "on_exceed has no effect without max_visits",
            )


def lint_schema(raw: dict, base_dir: Path) -> list[Issue]:
    """Check structure and types of a parsed definition. Never raises."""
    issues: list[Issue] = []
    _check_keys(raw, TOP_KEYS, "(top level)", issues)

    if type(raw.get("schema")) is not int or raw.get("schema") != 1:
        _err(issues, "schema", "schema", "schema must be 1")

    if "engine" in raw and (
        not isinstance(raw["engine"], str) or not ENGINE_RE.match(raw["engine"])
    ):
        _err(
            issues,
            "engine",
            "engine",
            f'engine must look like ">=1.0" or ">=1.0.0": {raw["engine"]!r}',
        )

    common: set[str] = set()
    if "notes" in raw:
        common = _check_notes(raw["notes"], base_dir, issues)
    if "args" in raw:
        _check_args(raw["args"], issues)

    states = raw.get("states")
    if not isinstance(states, dict):
        _err(issues, "type", "states", "states must be a table of states")
        states = {}
    state_ids = set(states)

    start = raw.get("start")
    if not isinstance(start, str) or start not in state_ids:
        _err(issues, "start", "start", f"start must name an existing state: {start!r}")

    for sid, st in states.items():
        _check_state(sid, st, state_ids, common, base_dir, issues)
    return issues


# ---------------------------------------------------------------------------
# linter: graph checks
# ---------------------------------------------------------------------------


def _edges(st: dict) -> list[str]:
    """Targets reachable from one state: goto, every choice, and on_exceed."""
    out = []
    if "goto" in st:
        out.append(st["goto"])
    out.extend(ch["goto"] for ch in st.get("choices", []))
    if "on_exceed" in st:
        out.append(st["on_exceed"])
    return out


def _reachable(graph: dict[str, list[str]], roots: list[str]) -> set[str]:
    seen = set(roots)
    stack = list(roots)
    while stack:
        for nxt in graph.get(stack.pop(), []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _sccs(graph: dict[str, list[str]]) -> list[list[str]]:
    """Strongly connected components (iterative Kosaraju)."""
    order: list[str] = []
    seen: set[str] = set()
    for root, root_targets in graph.items():
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(root_targets))]
        while stack:
            node, it = stack[-1]
            for nxt in it:
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append((nxt, iter(graph[nxt])))
                    break
            else:
                stack.pop()
                order.append(node)
    reverse: dict[str, list[str]] = {n: [] for n in graph}
    for n, targets in graph.items():
        for t in targets:
            reverse[t].append(n)
    comps: list[list[str]] = []
    assigned: set[str] = set()
    for root in reversed(order):
        if root in assigned:
            continue
        comp = []
        assigned.add(root)
        stack2 = [root]
        while stack2:
            node = stack2.pop()
            comp.append(node)
            for prev in reverse[node]:
                if prev not in assigned:
                    assigned.add(prev)
                    stack2.append(prev)
        comps.append(comp)
    return comps


def lint_graph(raw: dict) -> list[Issue]:
    """Check reachability and loops. Expects a definition that passed lint_schema."""
    issues: list[Issue] = []
    states: dict[str, dict] = raw["states"]
    graph = {sid: _edges(st) for sid, st in states.items()}

    reachable = _reachable(graph, [raw["start"]])
    for sid in states:
        if sid not in reachable:
            issues.append(
                Issue(
                    "error",
                    "orphan",
                    f"states.{sid}",
                    "state is not reachable from start",
                )
            )

    reverse: dict[str, list[str]] = {sid: [] for sid in states}
    for sid, targets in graph.items():
        for t in targets:
            reverse[t].append(sid)
    ends = [sid for sid, st in states.items() if st.get("end") is True]
    can_end = _reachable(reverse, ends)
    for sid in states:
        if sid in reachable and sid not in can_end:
            issues.append(
                Issue(
                    "error",
                    "dead-end",
                    f"states.{sid}",
                    "no path from this state reaches an end state",
                )
            )

    used = {n for st in states.values() for n in st.get("notes", [])}
    for name in raw.get("notes", {}).get("common", {}):
        if name not in used:
            issues.append(
                Issue(
                    "warning",
                    "unused-note",
                    f"notes.common.{name}",
                    "note is not referenced by any state",
                )
            )

    for sid, st in states.items():
        if len(st.get("choices", [])) == 1:
            issues.append(
                Issue(
                    "warning",
                    "single-choice",
                    f"states.{sid}",
                    "only one choice; use goto instead",
                )
            )

    # A cycle made only of on_exceed edges cannot terminate once every member is over its limit.
    exceed_graph = {
        sid: [states[sid]["on_exceed"]]
        if sid in reachable and "on_exceed" in states[sid]
        else []
        for sid in states
    }
    for comp in _sccs(exceed_graph):
        if len(comp) > 1 or comp[0] in exceed_graph[comp[0]]:
            members = ", ".join(sorted(comp))
            issues.append(
                Issue(
                    "error",
                    "on-exceed-cycle",
                    f"states.{min(comp)}",
                    f"on_exceed chain loops forever once the limits are reached ({members})",
                )
            )

    # Look at the graph as it is once every limit is reached: an edge into a capped state goes
    # where its on_exceed chain ends. Any cycle left over is one that no limit ever stops.
    def after_limits(target: str) -> str | None:
        seen: set[str] = set()
        while "max_visits" in states[target]:
            if target in seen:
                return None  # reported as on-exceed-cycle
            seen.add(target)
            target = states[target]["on_exceed"]
        return target

    uncapped_graph = {
        sid: [t for t in map(after_limits, graph[sid]) if t is not None]
        for sid in states
        if sid in reachable and "max_visits" not in states[sid]
    }
    for comp in _sccs(uncapped_graph):
        if len(comp) > 1 or comp[0] in uncapped_graph[comp[0]]:
            members = ", ".join(sorted(comp))
            targets = {t for sid in comp for t in graph[sid]}
            back = sorted(
                t
                for t in targets
                if "max_visits" in states[t] and after_limits(t) in comp
            )
            via = f", re-entered through on_exceed of {', '.join(back)}" if back else ""
            leaves = any(t not in comp for sid in comp for t in uncapped_graph[sid])
            outcome = (
                "exit depends only on the LLM's choice"
                if leaves
                else "once every limit is reached nothing leaves it"
            )
            issues.append(
                Issue(
                    "warning",
                    "unbounded-loop",
                    f"states.{min(comp)}",
                    f"loop that no max_visits stops ({members}){via}; {outcome}",
                )
            )
    return issues


# ---------------------------------------------------------------------------
# include: expanding parts into one state machine
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Exit:
    """An edge into an end state of an included definition, to be replaced by its `exits` target."""

    end_id: str


def _rewrite_text(value: Text, reldir: str) -> Text:
    """Make a { file = ... } path relative to the root definition's directory."""
    if reldir == "." or isinstance(value, str):
        return value
    # Lint refuses `..` in a file path, so joining is safe (no lexical vs. link-aware mismatch).
    return {"file": posixpath.join(reldir, value["file"])}


def _localize(st: dict, reldir: str, prefix: str) -> dict:
    """Copy a state of an included definition, rewriting what depends on where the part lives."""
    out = dict(st)
    if prefix and "notes" in out:
        out["notes"] = [prefix + n for n in out["notes"]]
    if reldir == ".":
        return out
    if "prompt" in out:
        out["prompt"] = _rewrite_text(out["prompt"], reldir)
    if "choices" in out:
        out["choices"] = [
            {**c, "when": _rewrite_text(c["when"], reldir)} for c in out["choices"]
        ]
    if "run" in out:  # ${DEF_DIR} is the directory of the part that wrote the command
        out["run"] = [
            a.replace(DEF_DIR_VAR, f"{DEF_DIR_VAR}/{reldir}") for a in out["run"]
        ]
    if "cwd" in out:
        out["cwd"] = posixpath.normpath(posixpath.join(reldir, out["cwd"]))
    return out


def _map_edges(st: dict, fn) -> dict:
    """Copy a state with every transition target (goto, choices, on_exceed) passed through fn."""
    out = dict(st)
    if "goto" in out:
        out["goto"] = fn(out["goto"])
    if "on_exceed" in out:
        out["on_exceed"] = fn(out["on_exceed"])
    if "choices" in out:
        out["choices"] = [{**c, "goto": fn(c["goto"])} for c in out["choices"]]
    return out


def _include_link_leaves_repo(base: Path, norm: str) -> bool:
    """True if a symlink on the way from `base` along `norm` resolves outside the git repository.

    Without a repository there is nothing to compare with, so nothing is refused here (the
    commands are then only shown, never run).
    """
    current = base
    top_real: Path | None = None
    try:
        for part in norm.split("/"):
            current = current / part
            if not current.is_symlink():
                continue
            if top_real is None:
                top = _toplevel(base)
                if top is None:
                    return False
                top_real = Path(os.path.realpath(top))
            if not Path(os.path.realpath(current)).is_relative_to(top_real):
                return True
    except (OSError, ValueError, subprocess.SubprocessError):
        # A link was met but could not be judged (e.g. git failed): refuse rather than follow it.
        return True
    return False


def _expand_include(
    sid: str,
    st: dict,
    base: Path,
    reldir: str,
    prefix: str,
    stack: list[Path],
    read,
    issues: list[Issue],
    label: str,
) -> tuple[dict, dict, str] | None:
    """Load and expand the part named by an include state: (states, common notes, entry state).

    Returns None after reporting why the part cannot be used. `stack` holds the resolved paths
    of the definitions being expanded (the ancestors), so a part may be included twice but never
    inside itself.
    """
    where = f"{label}states.{sid}"
    rel = st["include"]
    norm = posixpath.normpath(rel)
    # `..` is refused anywhere in the path: normalizing it lexically would not match what the
    # kernel does when a symlink is on the way.
    if os.path.isabs(rel) or ".." in rel.split("/"):
        _err(
            issues,
            "include-outside",
            f"{where}.include",
            f"'{rel}' is outside the definition directory",
        )
        return None
    # The path is judged as written (not after following symlinks): a symlink is how a part
    # is shared between definitions. A link may leave the directory but not the repository.
    if _include_link_leaves_repo(base, norm):
        _err(
            issues,
            "include-outside",
            f"{where}.include",
            f"'{rel}' goes through a symlink that points outside the repository",
        )
        return None
    target = base / norm
    try:
        real = target.resolve()
        is_file = target.is_file()
    except (OSError, ValueError, RuntimeError):
        real, is_file = target, False
    if not is_file:
        _err(issues, "include-missing", f"{where}.include", f"file not found: {rel}")
        return None
    if real in stack:
        _err(
            issues,
            "include-cycle",
            f"{where}.include",
            f"'{rel}' includes itself (directly or not)",
        )
        return None
    try:
        sub_raw = read(target)
    except FlowError as e:
        _err(issues, "include-unreadable", f"{where}.include", str(e))
        return None
    sub_label = f"{label}{norm}: "
    sub_issues = [
        Issue(i.level, i.code, sub_label + i.where, i.message)
        for i in lint_schema(sub_raw, target.parent)
    ]
    issues.extend(sub_issues)
    if "engine" in sub_raw:
        _err(
            issues,
            "include-engine",
            f"{sub_label}engine",
            "engine is only allowed in the root definition",
        )
        return None
    if "args" in sub_raw:
        _err(
            issues,
            "include-args",
            f"{sub_label}args",
            "a part cannot declare args; declare them in the root definition",
        )
        return None
    if any(i.level == "error" for i in sub_issues):
        return None
    sub_reldir = posixpath.normpath(
        posixpath.join(reldir, posixpath.dirname(norm) or ".")
    )
    states, common, start, ends = _expand_level(
        sub_raw,
        target.parent,
        sub_reldir,
        prefix,
        True,
        [*stack, real],
        read,
        issues,
        sub_label,
    )
    if isinstance(start, _Exit):
        _err(issues, "include-start-end", where, f"'{rel}' starts at an end state")
        return None
    exits = st.get("exits", {})
    missing, unknown = sorted(ends - set(exits)), sorted(set(exits) - ends)
    for end_id in missing:
        _err(
            issues,
            "exits-missing",
            f"{where}.exits",
            f"no exit for the end state '{end_id}' of {rel}",
        )
    for end_id in unknown:
        _err(
            issues,
            "exits-unknown",
            f"{where}.exits.{end_id}",
            f"'{end_id}' is not an end state of {rel}",
        )
    if missing or unknown:
        return None
    return states, common, start


def _expand_level(
    raw: dict,
    base: Path,
    reldir: str,
    prefix: str,
    is_sub: bool,
    stack: list[Path],
    read,
    issues: list[Issue],
    label: str,
) -> tuple[dict, dict, str | _Exit, set[str]]:
    """Expand the include states of one (already schema-checked) definition.

    Returns (states, common notes, entry state, end state ids). In a part (`is_sub`), end states
    are dropped and edges into them become _Exit; the includer replaces those with its `exits`.
    """
    src = raw["states"]
    notes = raw.get("notes", {})
    always = [_rewrite_text(a, reldir) for a in notes.get("always", [])]
    common = {
        prefix + n: _rewrite_text(v, reldir) for n, v in notes.get("common", {}).items()
    }
    out: dict[str, dict] = {}
    entries: dict[str, str] = {}  # include state id -> entry state of its part
    parts: dict[
        str, tuple[dict, dict]
    ] = {}  # include state id -> (its part's states, exits)
    for sid, st in src.items():
        if "include" not in st:
            continue
        res = _expand_include(
            sid,
            st,
            base,
            reldir,
            f"{prefix}{sid}{INCLUDE_SEP}",
            stack,
            read,
            issues,
            label,
        )
        if res is None:
            entries[sid] = prefix + sid  # the error is already reported
            continue
        sub_states, sub_common, sub_start = res
        entries[sid] = sub_start
        parts[sid] = (sub_states, st.get("exits", {}))
        for name, item in sub_common.items():
            if name in common:
                _err(
                    issues,
                    "id-collision",
                    f"{label}notes.common.{name}",
                    f"note name '{name}' is defined twice",
                )
            common[name] = item

    def local(target: str) -> str | _Exit:
        if target in entries:
            return entries[target]
        if is_sub and src[target].get("end") is True:
            return _Exit(target)
        return prefix + target

    def add(new_id: str, st: dict) -> None:
        if new_id in out:
            _err(
                issues,
                "id-collision",
                f"{label}states.{new_id}",
                f"state id '{new_id}' is defined twice",
            )
        out[new_id] = st

    for (
        sid,
        st,
    ) in src.items():  # in definition order; a part's states take its include's place
        if sid in parts:
            sub_states, exits = parts[sid]

            def through_exits(target, exits=exits):
                return (
                    local(exits[target.end_id]) if isinstance(target, _Exit) else target
                )

            for sub_id, sub_st in sub_states.items():
                new = _map_edges(sub_st, through_exits)
                # The root level runs last, so a nested part gets its id too.
                if not is_sub:
                    new["_group"] = sid
                add(sub_id, new)
        elif "include" not in st and not (is_sub and st.get("end") is True):
            new = _map_edges(_localize(st, reldir, prefix), local)
            new["_always"] = always
            add(prefix + sid, new)
    ends = {sid for sid, st in src.items() if st.get("end") is True}
    return out, common, local(raw["start"]), ends


def expand_includes(raw: dict, path: Path, read=read_toml) -> tuple[dict, list[Issue]]:
    """Expand include states into one definition; return it with the problems found.

    `raw` is the parsed root definition at `path` and has passed lint_schema. `read(path)`
    returns the parsed TOML of a part. The result has no include states; every state has `_always`
    (the `notes.always` of the definition that wrote it) and part states are named
    `<include state>__<state>`.
    """
    issues: list[Issue] = []
    root = path.resolve()
    states, common, start, _ = _expand_level(
        raw, root.parent, ".", "", False, [root], read, issues, ""
    )
    return {
        "schema": 1,
        "start": start,
        "notes": {"common": common},
        "states": states,
    }, issues


def lint(path: Path) -> list[Issue]:
    """Lint a definition file. Graph checks run only if the schema is clean."""
    raw, _, warnings = _apply_overlay(read_toml(path), path)
    issues = lint_raw(raw, path)
    issues += [Issue("warning", "overlay", "(overlay)", w) for w in warnings]
    return issues


def lint_raw(raw: dict, path: Path, read=read_toml) -> list[Issue]:
    """Lint an already parsed definition that was read from `path`."""
    return _lint_expanded(raw, path, read)[0]


def _lint_expanded(
    raw: dict, path: Path, read, sources: dict[Path, bytes] | None = None
) -> tuple[list[Issue], dict | None]:
    """Lint a definition and its parts; also return the expanded definition if it is free of errors."""
    issues = lint_schema(raw, path.resolve().parent)
    if any(i.level == "error" for i in issues):
        return issues, None
    _check_arg_refs(raw, issues)
    merged, more = expand_includes(raw, path, read)
    issues += more
    if any(i.level == "error" for i in issues):
        return issues, None
    _check_merged_arg_refs(
        merged, set(raw.get("args", {})), path.resolve().parent, issues, sources
    )
    if any(i.level == "error" for i in issues):
        return issues, None
    issues += lint_graph(merged)
    _check_state_mentions(raw, merged, path.resolve().parent, issues, sources)
    _check_failure_exit(merged, path.resolve().parent, issues, sources)
    return issues, merged


def format_issue(issue: Issue) -> str:
    return f"{issue.level}[{issue.code}] {issue.where}: {issue.message}"


LINT_FORMATS = ("text", "json", "github")


def _gh_data(text: str) -> str:
    """Escape the message of a GitHub Actions workflow command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _gh_property(text: str) -> str:
    """Escape a property value (such as file=) of a GitHub Actions workflow command."""
    return _gh_data(text).replace(":", "%3A").replace(",", "%2C")


def format_lint(path: Path, issues: list[Issue], fmt: str) -> str:
    """Render lint results. Issues carry no line numbers, so `github` points at the file only."""
    if fmt == "json":
        data = {"file": str(path), "issues": [asdict(i) for i in issues]}
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if fmt == "github":
        return "".join(
            f"::{'notice' if i.level == 'info' else i.level} file={_gh_property(str(path))}::"
            f"{_gh_data(f'[{i.code}] {i.where}: {i.message}')}\n"
            for i in issues
        )
    return "".join(format_issue(i) + "\n" for i in issues)


# ---------------------------------------------------------------------------
# loading definitions
# ---------------------------------------------------------------------------

Text = str | dict  # a string, or {"file": "relative/path"}


@dataclass(frozen=True)
class Choice:
    label: str
    when: Text
    goto: str


@dataclass(frozen=True)
class State:
    id: str
    prompt: Text
    notes: tuple[str, ...]
    goto: str | None
    choices: tuple[Choice, ...]
    end: bool
    max_visits: int | None
    on_exceed: str | None
    delegate: str | None = None
    run: tuple[str, ...] | None = None
    timeout: int | None = None
    cwd: str | None = None
    output_lines: int | None = None
    gate: bool = False
    always: tuple[
        Text, ...
    ] = ()  # notes.always of the definition that wrote this state
    group: str | None = None  # the root include state this state came from


@dataclass(frozen=True)
class Definition:
    path: Path
    base_dir: Path
    start: str
    always: tuple[Text, ...]  # notes.always of the root definition
    common: dict[str, Text]
    states: dict[str, State]
    sources: dict[Path, bytes] = field(
        default_factory=dict
    )  # every file read, with its bytes
    hash: str = ""  # identifies the exact text of all the files
    args: dict[str, dict] = field(
        default_factory=dict
    )  # declared start arguments: name -> {"required", "default"}
    text_files: frozenset[Path] = frozenset()  # the sources that are { file } texts
    warnings: tuple[str, ...] = ()  # what the overlay warned about


def read_text_value(
    value: Text, base_dir: Path, sources: dict[Path, bytes] | None = None
) -> str:
    """Return the text of a string or { file = ... } value (one trailing newline removed).

    A file already in `sources` is taken from there (the bytes the definition was hashed from).
    """
    if isinstance(value, str):
        return value
    path = base_dir / value["file"]
    if sources is not None and path in sources:
        data = sources[path]
    else:
        data = read_source(path)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise FlowError(f"{path}: not valid UTF-8 ({e.reason})") from e
    return text.removesuffix("\n")


def _text_files(raw: dict, merged: dict) -> list[str]:
    """Every { file } path of the merged definition (relative to the root directory)."""
    items: list[Text] = list(raw.get("notes", {}).get("always", []))
    items += merged["notes"]["common"].values()
    for st in merged["states"].values():
        items.append(st["prompt"])
        items += st.get("_always", [])
        items += (c["when"] for c in st.get("choices", []))
    return sorted({v["file"] for v in items if isinstance(v, dict)})


def _definition_hash(path: Path, sources: dict[Path, bytes], salt: str = "") -> str:
    """sha256 of the root file; with more files (parts, { file } texts), of all (names included).

    A non-empty `salt` (the fingerprint of an overlay) is part of the hash.
    """
    h = hashlib.sha256(sources[path])
    if salt:
        h.update(b"\0overlay\0" + salt.encode())
    for part in sorted(p for p in sources if p != path):
        h.update(
            b"\0"
            + part.relative_to(path.parent).as_posix().encode()
            + b"\0"
            + sources[part]
        )
    return h.hexdigest()


def load_definition(path: Path) -> Definition:
    """Lint a definition (and its parts) and build it. Any lint error raises FlowError."""
    path = Path(path).resolve()
    sources: dict[Path, bytes] = {}

    def read(p: Path) -> dict:
        # Each file is read once: the lint, the build and the hash must see the same text.
        if p not in sources:
            sources[p] = read_source(p)
        return parse_toml(p, sources[p])

    raw, salt, warnings = _apply_overlay(read(path), path)
    issues, merged = _lint_expanded(raw, path, read, sources)
    errors = [i for i in issues if i.level == "error"]
    if errors or merged is None:
        lines = "\n".join(format_issue(i) for i in errors)
        raise FlowError(f"{path}: definition has errors\n{lines}")
    # The files behind { file } texts are part of the definition: hashed, checked against the
    # ref, and rendered from the bytes read here.
    texts = set()
    for rel in _text_files(raw, merged):
        p = path.parent / rel
        if p not in sources:
            sources[p] = read_source(p)
        texts.add(p)
    states = {}
    for sid, st in merged["states"].items():
        states[sid] = State(
            id=sid,
            prompt=st["prompt"],
            notes=tuple(st.get("notes", [])),
            goto=st.get("goto"),
            choices=tuple(
                Choice(c["label"], c["when"], c["goto"]) for c in st.get("choices", [])
            ),
            end=st.get("end") is True,
            max_visits=st.get("max_visits"),
            on_exceed=st.get("on_exceed"),
            delegate=st.get("delegate"),
            run=tuple(st["run"]) if "run" in st else None,
            timeout=st.get("timeout"),
            cwd=st.get("cwd"),
            output_lines=st.get("output_lines"),
            gate=st.get("gate") is True,
            always=tuple(st["_always"]),
            group=st.get("_group"),
        )
    return Definition(
        path=path,
        base_dir=path.parent,
        start=merged["start"],
        always=tuple(raw.get("notes", {}).get("always", [])),
        common=dict(merged["notes"]["common"]),
        states=states,
        sources=sources,
        hash=_definition_hash(path, sources, salt),
        args={n: dict(spec) for n, spec in raw.get("args", {}).items()},
        text_files=frozenset(texts),
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# rendering a step for the LLM
# ---------------------------------------------------------------------------


def substitute_args(value: str, args: dict[str, str] | None) -> str:
    """Replace {{arg.NAME}} with the run's argument; None leaves the text as written."""
    if args is None:
        return value

    def one(m: re.Match) -> str:
        if m.group(1) not in args:
            raise FlowError(f"unknown argument in a text: {m.group(1)}")
        return args[m.group(1)]

    return ARG_REF_RE.sub(one, value)


def parse_args(items: list[str] | None) -> dict[str, str]:
    """Parse repeated `--arg key=value` options (the value may contain '=')."""
    out: dict[str, str] = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise FlowError(f"--arg must be key=value: {item!r}")
        if key in out:
            raise FlowError(f"argument given twice: {key}")
        out[key] = value
    return out


def resolve_args(defn: Definition, given: dict[str, str]) -> dict[str, str]:
    """Check the given arguments against the declarations and apply the defaults."""
    for key in given:
        if key not in defn.args:
            raise FlowError(f"unknown argument: {key}")
    out: dict[str, str] = {}
    for name, spec in defn.args.items():
        if name in given:
            out[name] = given[name]
        elif spec.get("required") is True:
            raise FlowError(
                f"missing required argument: {name} (use --arg {name}=VALUE)"
            )
        else:
            out[name] = spec.get("default", "")
    return out


def render_command(result: dict) -> str:
    """Render the command section of a step: the outcome, or why nothing was run."""
    shown = shlex.join(result["argv"])
    if not result["executed"]:
        return f"Command not executed ({result['reason']}): `{shown}`"
    lines = [f"Command: `{shown}`"]
    if result.get("error"):
        lines.append(f"Failed to start: {result['error']}")
        return "\n".join(lines)
    if result["exit_code"] is None:
        lines.append(f"Exit code: timeout (killed after {result['timeout']}s)")
    else:
        lines.append(f"Exit code: {result['exit_code']}")
    for name in ("stdout", "stderr"):
        text = result[name]
        cut = result[f"{name}_truncated"]
        if not text and not cut:
            lines.append(f"{name}: (empty)")
            continue
        head = f"{name} (last {result['output_lines']} lines"
        if cut:
            head += f"; {cut} lines truncated"
            if result[f"{name}_file"]:
                head += f"; full output: {result[f'{name}_file']}"
        lines.append(head + "):")
        lines.append(text.rstrip("\n"))
    return "\n".join(lines)


def render_step(
    defn: Definition,
    state_id: str,
    run_id: str,
    cmd: str = "flow",
    command: dict | None = None,
    args: dict[str, str] | None = None,
    seen_notes: set[str] | None = None,
) -> str:
    """Render what the LLM sees for one state. Reads only the files that state needs.

    `command` is the outcome of the state's `run` (see execute_state), if there is one.
    `args` are the run's start arguments: {{arg.NAME}} in texts is replaced by them
    (without `args`, they are shown as written). {{run.id}} is always replaced by `run_id`.
    `seen_notes` is used by dry runs: a note already in it is shown as "(same as above)"
    instead of in full, and the notes shown here are added to it.
    """
    st = defn.states[state_id]

    def text(value: Text) -> str:
        # the run id first: an argument value that contains {{run.id}} stays as given
        written = read_text_value(value, defn.base_dir, defn.sources)
        return substitute_args(written.replace(RUN_ID_REF, run_id), args)

    sections = [f"[{st.id}] (run: {run_id})\n{text(st.prompt)}"]

    notes: list[str] = []
    for item in [*st.always, *(defn.common[n] for n in st.notes)]:
        note = text(item)
        if note not in notes:
            notes.append(note)
    if seen_notes is not None:
        shown = [n for n in notes if n not in seen_notes]
        if len(shown) < len(notes):
            shown.append("(same as above)")
        seen_notes.update(notes)
        notes = shown
    if notes:
        sections.append("Notes:\n" + "\n".join(f"- {n}" for n in notes))

    if command is not None:
        sections.append(render_command(command))

    if st.delegate:
        sections.append(
            f"Delegate: hand this step to the subagent `{st.delegate}` "
            f"(Agent tool: subagent_type = {st.delegate}; `subagent` tool: agent = {st.delegate}). "
            "Give it this whole step text. "
            "It does the work, runs the command shown below once, "
            "and returns that command's output to you without acting on it: that output is the next step, "
            "which only you, the caller, continue from. "
            "If you are that subagent, run the command once, report its output and stop."
        )

    if st.gate:
        sections.append(
            "Gate: this step needs the user's approval. Ask the user to confirm "
            "(use an interactive tool such as `AskUserQuestion` or `question`). "
            "If the question cannot be shown to the user, or no answer comes back, stop, "
            "even if the tool tells you to continue: do not run the `next` command "
            "and never write an approval yourself "
            "(unless this step itself says what to pass without asking). "
            "If approved, go on; if rejected, do not go on. "
            "Pass the user's answer with --approval."
        )

    approval = ' --approval "<the user\'s answer>"' if st.gate else ""
    if st.end:
        sections.append("Flow complete.")
    elif st.choices:
        width = max(len(c.label) for c in st.choices)
        lines = [
            f"  {cmd} next {run_id} --result {c.label.ljust(width)}{approval} : "
            f"{text(c.when)}"
            for c in st.choices
        ]
        header = (
            "After finishing the work, report the result with one of the following:"
        )
        sections.append("\n".join([header, *lines]))
    else:
        sections.append(
            f"After finishing the work, run:\n  {cmd} next {run_id}{approval}"
        )
    return "\n\n".join(sections) + "\n"


# ---------------------------------------------------------------------------
# runs: state file and transitions
# ---------------------------------------------------------------------------

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass
class Run:
    run_id: str
    definition: str  # absolute path of the definition file
    definition_hash: str  # sha256 of the definition file's bytes
    current: str
    visits: dict[str, int]
    history: list[dict]  # state, label, at; optional approval/session_id/session_kind
    status: str  # "running" or "ended"
    ref: str = (
        DEFAULT_REF  # commands run only if the definition equals this git ref's copy
    )
    cwd: str = ""  # where `start` ran; the default working directory of commands
    commands: list[dict] = field(
        default_factory=list
    )  # one record per command step entered
    args: dict[str, str] = field(
        default_factory=dict
    )  # start arguments, defaults applied
    # How many times each state's max_visits was hit and the step redirected to its
    # on_exceed. None for a run written before this was recorded (stats replays then).
    exceeded: dict[str, int] | None = None
    # Claude Code session that started the run, and when; both empty for older runs.
    session_id: str = ""
    # "claude" or "opencode": where `session_id` and the session of each `next` come from.
    session_kind: str = ""
    started_at: str = ""
    # Marks left with `note`: {"state", "text", "at"}. Read back by `status` and `stalls`.
    notes: list[dict] = field(default_factory=list)


def _run_path(state_dir: Path, run_id: str) -> Path:
    return state_dir / f"{run_id}.json"


def _lock_path(state_dir: Path, run_id: str) -> Path:
    return state_dir / f"{run_id}.lock"


def _not_found(run_id: str, state_dir: Path) -> FlowError:
    return FlowError(f"run not found: {run_id} (looked in {state_dir})")


def load_run(state_dir: Path, run_id: str) -> Run:
    if not RUN_ID_RE.match(run_id):
        raise _not_found(run_id, state_dir)
    path = _run_path(state_dir, run_id)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise _not_found(run_id, state_dir) from None
    except OSError as e:
        raise FlowError(f"{path}: cannot read run file ({e.strerror})") from e
    except UnicodeDecodeError as e:
        raise FlowError(f"{path}: run file is corrupt ({e.reason})") from e
    try:
        data = json.loads(text)
        return Run(
            run_id=data["run_id"],
            definition=data["definition"],
            definition_hash=data["definition_hash"],
            current=data["current"],
            visits=dict(data["visits"]),
            history=list(data["history"]),
            status=data["status"],
            ref=data.get("ref", DEFAULT_REF),
            cwd=data.get("cwd", ""),
            commands=list(data.get("commands", [])),
            args=dict(data.get("args", {})),
            exceeded=(None if data.get("exceeded") is None else dict(data["exceeded"])),
            session_id=data.get("session_id", ""),
            session_kind=data.get("session_kind", ""),
            started_at=data.get("started_at", ""),
            notes=list(data.get("notes", [])),
        )
    except (ValueError, KeyError, TypeError) as e:
        raise FlowError(f"{path}: run file is corrupt ({e})") from e


def save_run(state_dir: Path, run: Run) -> None:
    """Write the run atomically (temp file + rename)."""
    _private_dir(state_dir)
    path = _run_path(state_dir, run.run_id)
    write_atomic(path, json.dumps({"schema": 1, **asdict(run)}, indent=2) + "\n")


@contextlib.contextmanager
def _run_lock(state_dir: Path, run_id: str):
    """Hold an exclusive lock on a run, or fail at once if another process has it.

    The lock is `flock` on `<run id>.lock` (not on the run file, which is replaced
    on every save). The OS drops it when the process dies. Without `fcntl`
    (Windows) there is no locking.
    """
    if fcntl is None:
        yield
        return
    _private_dir(state_dir)
    fd = os.open(_lock_path(state_dir, run_id), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise FlowError(
                f"run is in use by another process: {run_id} (wait for it to finish)"
            ) from None
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def _new_run_id(state_dir: Path, stack: contextlib.ExitStack | None = None) -> str:
    """Pick an unused run id and reserve it by creating its (empty) run file.

    With `stack`, the run is locked before its file is created and stays locked
    until the stack closes, so `gc` never sees the reserved file unlocked.
    """
    _private_dir(state_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    while True:
        suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=3))
        run_id = f"{stamp}-{suffix}"
        with contextlib.ExitStack() as attempt:
            if stack is not None:
                try:
                    attempt.enter_context(_run_lock(state_dir, run_id))
                except FlowError:
                    continue
            try:
                os.close(
                    os.open(
                        _run_path(state_dir, run_id),
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                        0o600,
                    )
                )
            except FileExistsError:
                continue
            if stack is not None:
                stack.enter_context(attempt.pop_all())
        return run_id


def step_target(
    defn: Definition, visits: dict[str, int], current: str, label: str | None
) -> str:
    """Return the state to enter next, applying max_visits / on_exceed."""
    return _resolve_target(defn, visits, current, label)[0]


def _resolve_target(
    defn: Definition, visits: dict[str, int], current: str, label: str | None
) -> tuple[str, list[str]]:
    """Return (the state to enter next, the states whose max_visits was hit on the way)."""
    st = defn.states[current]
    if st.end:
        raise FlowError(f"state '{current}' is an end state")
    if st.choices:
        labels = ", ".join(c.label for c in st.choices)
        if label is None:
            raise FlowError(f"a result is required; choose one of: {labels}")
        match = next((c for c in st.choices if c.label == label), None)
        if match is None:
            raise FlowError(f"unknown result '{label}'; choose one of: {labels}")
        target = match.goto
    else:
        if label is not None:
            raise FlowError(f"step '{current}' takes no --result")
        target = st.goto
    exceeded: list[str] = []
    for _ in range(len(defn.states) + 1):
        t = defn.states[target]
        if t.max_visits is not None and visits.get(target, 0) >= t.max_visits:
            exceeded.append(target)
            target = t.on_exceed
            continue
        return target, exceeded
    raise FlowError("on_exceed chain does not terminate")


@contextlib.contextmanager
def _open_output(state_dir: Path | None, run_id: str, name: str):
    """Open a private (0o600) file for a command's output; yield (handle, path).

    The file lives in `<state_dir>/<run_id>/` (0o700). Without a state dir, or if that
    file cannot be created, an anonymous temporary file is used and `path` is None.
    """
    handle = None
    path: Path | None = None
    if state_dir is not None:
        target = state_dir / run_id / name
        try:
            _private_dir(target.parent)
            fd = os.open(target, os.O_CREAT | os.O_TRUNC | os.O_RDWR, 0o600)
            handle = os.fdopen(fd, "r+b")
            path = target
        except OSError:
            handle = None  # best effort; the tail is still reported
    if handle is None:
        # created 0o600 and removed on close (closed in the finally below)
        handle = tempfile.TemporaryFile()  # noqa: SIM115
    try:
        yield handle, path
    finally:
        handle.close()


def _private_dir(path: Path) -> None:
    """Create `path` (and missing parents) so that it is accessible to the owner only."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass  # not ours to tighten (e.g. a shared directory); do not abort the run


def _tail_file(handle, limit: int) -> tuple[str, int]:
    """Read the last `limit` lines of an output file; return (text, number of lines cut).

    The file is read line by line, so only the kept lines are held in memory.
    """
    handle.seek(0)
    kept: deque[bytes] = deque(maxlen=limit)
    total = 0
    for line in handle:
        kept.append(line)
        total += 1
    text = b"".join(kept).decode("utf-8", errors="replace")
    return text, max(0, total - limit)


def _git(directory: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(directory), *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )


def _git_fail(proc: subprocess.CompletedProcess) -> str:
    detail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
    return detail[-1] if detail else "git failed"


def _check_links(source: Path, base: Path, ref: str, top: str | None) -> str | None:
    """Return why a symlink on the way from `base` to `source` is not the committed one.

    The path is walked one component at a time, and the targets of the links met are walked
    too. Each link inside the repository (`top` is its root) must be a symlink at `ref` with
    the same target as in the working tree; otherwise it could be re-pointed at another
    committed file to pass the content comparison. Links outside the repository are only
    followed: `_ref_check` already requires the real file to be in the repository.
    """
    top_real = Path(os.path.realpath(top)) if top else None
    pending = list(reversed(source.relative_to(base).parts))
    current = base
    hops = 0
    while pending:
        part = pending.pop()
        if part == "..":
            current = current.parent
            continue
        current = current / part
        if not current.is_symlink():
            continue
        hops += 1
        if hops > 40:
            return "too many symbolic links"
        target = os.readlink(current)
        parent = current.parent.resolve()
        if top_real is not None and parent.is_relative_to(top_real):
            try:
                tree = _git(
                    parent, "ls-tree", "--end-of-options", ref, "--", current.name
                )
                blob = _git(
                    parent, "show", "--end-of-options", f"{ref}:./{current.name}"
                )
            except (OSError, subprocess.SubprocessError) as e:
                return f"cannot run git: {e}"
            mode = tree.stdout.decode("utf-8", errors="replace").split(" ", 1)[0]
            shown = (
                current.relative_to(base).as_posix()
                if current.is_relative_to(base)
                else str(current)
            )
            if tree.returncode != 0 or blob.returncode != 0 or mode != "120000":
                return f"the link '{shown}' is not a symlink at ref '{ref}'"
            if blob.stdout != target.encode():
                return f"the link '{shown}' differs from ref '{ref}'"
        # Follow the link: its target is walked from the link's directory (or from the root).
        link_parts = Path(target).parts
        if os.path.isabs(target):
            current = Path(link_parts[0])
            link_parts = link_parts[1:]
        else:
            current = current.parent
        pending.extend(reversed(link_parts))
    return None


def _toplevel(directory: Path) -> str | None:
    proc = _git(directory, "rev-parse", "--show-toplevel")
    return (
        proc.stdout.decode("utf-8", errors="replace").strip()
        if proc.returncode == 0
        else None
    )


def _ref_problem(ref: str) -> str | None:
    """Why `ref` cannot be given to git, or None. A leading `-` would be read as an option."""
    if not ref or ref.startswith("-"):
        return f"--ref '{ref}' must not be empty or start with '-'"
    return None


def _ref_check(defn: Definition, ref: str) -> str | None:
    """Return why the commands must not run, or None if every file equals its copy at `ref`.

    Every file the definition was built from (the root, all parts and all { file } texts) is compared with the
    committed bytes, so what runs is what git holds. A part reached through a symlink is
    looked up at its real path, which must be in the same repository as the root definition,
    and each symlink on the way must be the committed one.
    """
    bad = _ref_problem(ref)
    if bad:
        return bad
    try:
        root_top = _toplevel(defn.base_dir)
        for source, data in defn.sources.items():
            real = source.resolve()
            if source != defn.path:
                if _toplevel(real.parent) != root_top:
                    rel = source.relative_to(defn.base_dir).as_posix()
                    return f"the file '{rel}' is not in the definition's repository"
                reason = _check_links(source, defn.base_dir, ref, root_top)
                if reason:
                    return reason
            proc = _git(real.parent, "show", "--end-of-options", f"{ref}:./{real.name}")
            if proc.returncode != 0:
                return f"cannot read {real.name} at ref '{ref}': {_git_fail(proc)}"
            if proc.stdout != data:
                name = (
                    "the definition"
                    if source == defn.path
                    else f"the file '{source.relative_to(defn.base_dir).as_posix()}'"
                )
                return f"{name} differs from ref '{ref}'"
    except (OSError, subprocess.SubprocessError) as e:
        return f"cannot run git: {e}"
    return None


def execute_state(
    defn: Definition, st: State, run: Run, state_dir: Path | None, dry: bool = False
) -> dict | None:
    """Run the command of a state (if it has one) and return its record.

    The command runs only if every file of the definition (the root, its parts and its { file } texts) is identical
    to its copy at the run's ref (checked on every call, so editing a file and using --force
    cannot smuggle in commands). The definition was built from the bytes that were compared.
    The guarantee covers the definition files only. The program a command launches (the script
    in `sh s.sh`, the target of `uv run X`, the file behind a symlink) is not compared; it is
    trusted as the user's own code.
    Otherwise the command is only shown. A command that cannot start is reported, not raised.
    """
    if st.run is None:
        return None
    visit = run.visits.get(st.id, 1)
    limit = st.output_lines or DEFAULT_OUTPUT_LINES
    timeout = st.timeout or DEFAULT_TIMEOUT
    rec: dict = {
        "state": st.id,
        "visit": visit,
        "argv": expand_argv(list(st.run), defn.base_dir),
        "executed": False,
        "reason": "",
        "output_lines": limit,
        "timeout": timeout,
        "error": None,
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "stdout_truncated": 0,
        "stderr_truncated": 0,
        "stdout_file": None,
        "stderr_file": None,
    }
    reason = "dry run" if dry else _ref_check(defn, run.ref)
    if reason:
        rec["reason"] = reason
        return rec
    rec["executed"] = True
    argv = rec["argv"]
    cwd = defn.base_dir / st.cwd if st.cwd else Path(run.cwd or Path.cwd())
    # The child writes straight to files (not pipes), so a grandchild that keeps the
    # descriptors open cannot block us, and the output is never held in memory.
    with contextlib.ExitStack() as stack:
        sinks = {
            name: stack.enter_context(
                _open_output(state_dir, run.run_id, f"{st.id}-{visit}.{name}")
            )
            for name in ("stdout", "stderr")
        }
        try:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=sinks["stdout"][0],
                stderr=sinks["stderr"][0],
                start_new_session=True,
            )
        except OSError as e:
            rec["error"] = f"{e.strerror or e} ({argv[0]})"
            return rec
        try:
            proc.wait(timeout=timeout)
            rec["exit_code"] = proc.returncode
        except subprocess.TimeoutExpired:
            try:
                os.killpg(
                    proc.pid, signal.SIGKILL
                )  # the whole group, so grandchildren die too
            except OSError:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for name, (handle, path) in sinks.items():
            handle.flush()
            rec[name], rec[f"{name}_truncated"] = _tail_file(handle, limit)
            if path is not None:
                rec[f"{name}_file"] = str(path)
    return rec


def _enter(defn: Definition, run: Run, state_dir: Path, cmd: str) -> str:
    """Run the current state's command (if any), record it, and render the step."""
    result = execute_state(defn, defn.states[run.current], run, state_dir)
    if result is not None:
        run.commands.append(result)
    return render_step(defn, run.current, run.run_id, cmd, result, run.args)


def _current_session() -> tuple[str, str]:
    """`(session id, kind)` of the agent running this command: Claude Code, else opencode."""
    claude = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if claude:
        return claude, "claude"
    opencode = os.environ.get("OPENCODE_SESSION_ID", "")
    if opencode:
        return opencode, "opencode"
    return "", ""


def start_run(
    defn_path: Path,
    state_dir: Path,
    cmd: str = "flow",
    ref: str = DEFAULT_REF,
    args: dict[str, str] | None = None,
) -> str:
    """Create a run, save it, and return the first step's output.

    `args` are the start arguments; they are checked against the definition's `[args]`.
    """
    bad = _ref_problem(ref)
    if bad:
        raise FlowError(bad)
    defn = load_definition(defn_path)
    for warning in defn.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    resolved = resolve_args(defn, args or {})
    session_id, session_kind = _current_session()
    with contextlib.ExitStack() as stack:
        run = Run(
            run_id=_new_run_id(state_dir, stack),
            definition=str(defn.path),
            definition_hash="",
            current=defn.start,
            visits={defn.start: 1},
            history=[],
            status="ended" if defn.states[defn.start].end else "running",
            ref=ref,
            cwd=str(Path.cwd()),
            args=resolved,
            exceeded={},
            session_id=session_id,
            session_kind=session_kind,
            started_at=datetime.now().astimezone().isoformat(timespec="milliseconds"),
        )
        try:
            run.definition_hash = defn.hash
            out = _enter(defn, run, state_dir, cmd)
            save_run(state_dir, run)
        except BaseException:
            _run_path(state_dir, run.run_id).unlink(
                missing_ok=True
            )  # release the reserved id
            _lock_path(state_dir, run.run_id).unlink(missing_ok=True)
            raise
    return out


def next_step(
    run_id: str,
    label: str | None,
    state_dir: Path,
    cmd: str = "flow",
    force: bool = False,
    approval: str | None = None,
) -> str:
    """Record the result of the current step and return the next step's output.

    A `gate` step needs `approval` (the user's answer); it is kept in the history.
    Nothing is written unless every check passes. The run is locked from the read to
    the save, so two `next` on one run cannot both run the step's command.
    """
    if not RUN_ID_RE.match(run_id) or not _run_path(state_dir, run_id).exists():
        raise _not_found(run_id, state_dir)
    with _run_lock(state_dir, run_id):
        if not _run_path(state_dir, run_id).exists():  # removed since the check
            _lock_path(state_dir, run_id).unlink(missing_ok=True)
            raise _not_found(run_id, state_dir)
        return _next_step_locked(run_id, label, state_dir, cmd, force, approval)


def _left_delegated_state(run: Run, defn: Definition, session: str, kind: str) -> bool:
    """Whether `session` is a subagent that already ran `next` for a delegated state.

    Only opencode gives a subagent a session id of its own (Claude Code subagents
    share the caller's), and the session that started the run is the caller.
    """
    if kind != "opencode" or session == run.session_id:
        return False
    return any(
        entry.get("session_id") == session
        and entry["state"] in defn.states
        and defn.states[entry["state"]].delegate
        for entry in run.history
    )


def _next_step_locked(
    run_id: str,
    label: str | None,
    state_dir: Path,
    cmd: str,
    force: bool,
    approval: str | None,
) -> str:
    run = load_run(state_dir, run_id)
    if run.status == "ended":
        raise FlowError(f"run already ended: {run_id}")
    current_session, current_kind = _current_session()
    path = Path(run.definition)
    if not path.is_file():
        raise FlowError(f"definition not found: {path}")
    defn = load_definition(path)
    new_hash = defn.hash
    if new_hash != run.definition_hash and not force:
        raise FlowError(
            f"definition changed since the run started: {path} (use --force to continue anyway)"
        )
    if run.current not in defn.states:
        raise FlowError(
            f"current state '{run.current}' no longer exists in the definition"
        )
    if not force and _left_delegated_state(run, defn, current_session, current_kind):
        raise FlowError(
            "this session already reported a delegated step of this run. A subagent runs `next` once: "
            "do not run anything else for this run, report the output you already have and stop. "
            "Only the caller continues"
        )

    # Check the result first, so a wrong label is reported before a missing approval.
    target, hit = _resolve_target(defn, run.visits, run.current, label)
    gate = defn.states[run.current].gate
    if gate and not (approval and approval.strip()):
        raise FlowError(
            f"step '{run.current}' is a gate: ask the user and pass the answer with --approval"
        )
    if approval is not None and not gate:
        raise FlowError(f"step '{run.current}' takes no --approval")

    entry = {
        "state": run.current,
        "label": label,
        # Milliseconds, like the session log: the turn that runs `next` is logged
        # well under a second before this, and must stay in the state being left.
        "at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
    }
    if gate:
        entry["approval"] = approval.strip()
    if current_session:
        # The session that ran this `next` and the agent it belongs to: `usage` reads
        # the log of each session from the right place.
        entry["session_id"] = current_session
        entry["session_kind"] = current_kind
    run.history.append(entry)
    run.visits[target] = run.visits.get(target, 0) + 1
    if run.exceeded is not None:
        for sid in hit:
            run.exceeded[sid] = run.exceeded.get(sid, 0) + 1
    run.current = target
    run.definition_hash = new_hash
    if defn.states[target].end:
        run.status = "ended"
    out = _enter(defn, run, state_dir, cmd)
    save_run(state_dir, run)
    if run.status == "ended":
        _save_usage_on_end(run, state_dir)
    return out


def add_note(run_id: str, text: str, state_dir: Path) -> str:
    """Append a timestamped mark to a running run (it does not move the run)."""
    text = text.strip()
    if not text:
        raise FlowError("note text must not be empty")
    if not RUN_ID_RE.match(run_id) or not _run_path(state_dir, run_id).exists():
        raise _not_found(run_id, state_dir)
    with _run_lock(state_dir, run_id):
        run = load_run(state_dir, run_id)
        if run.status == "ended":
            raise FlowError(f"run already ended: {run_id}")
        run.notes.append(
            {
                "state": run.current,
                "text": text,
                "at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            }
        )
        save_run(state_dir, run)
    return f"noted in {run_id} at {run.current}\n"


def _parse_at(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _stalled_note(run: Run) -> dict | None:
    """The last note of a running run when no `next` ran after it, else None."""
    if run.status != "running" or not run.notes:
        return None
    note = run.notes[-1]
    note_at = _parse_at(note.get("at"))
    last_at = _parse_at(run.history[-1]["at"] if run.history else run.started_at)
    if note_at is None:
        return None
    if last_at is not None and note_at.timestamp() <= last_at.timestamp():
        return None
    return note


def stalls_text(run_ids: list[str], state_dir: Path, as_json: bool = False) -> str:
    """Count the runs whose last note has no `next` after it, per state and skill.

    The skill is the text after "calling " in the note (the whole note otherwise).
    A run that is still busy inside the skill is counted too: only the note and the
    missing `next` are known, so read the counts together with the run times.
    """
    if run_ids:
        runs = [load_run(state_dir, rid) for rid in run_ids]
    else:
        runs = [r for _, r, _ in _scan_runs(state_dir) if r is not None]
    counts: dict[tuple[str, str], list[str]] = {}
    for run in runs:
        note = _stalled_note(run)
        if note is None:
            continue
        text = str(note.get("text", ""))
        skill = text[len("calling ") :].strip() if text.startswith("calling ") else text
        counts.setdefault((str(note.get("state", "")), skill), []).append(run.run_id)
    rows = [
        {"state": st, "skill": sk, "count": len(ids), "runs": sorted(ids)}
        for (st, sk), ids in sorted(counts.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    if as_json:
        return json.dumps({"stalls": rows}, ensure_ascii=False, indent=2) + "\n"
    if not rows:
        return "no stalled runs\n"
    return "".join(f"{r['count']}  {r['state']}  {r['skill']}\n" for r in rows)


def _compute_run_usage(run: Run) -> dict | None:
    """usage.compute_usage for a run; None when its session log is not found."""
    return usage.compute_usage(
        run_id=run.run_id,
        definition=run.definition,
        definition_hash=run.definition_hash,
        session_id=run.session_id,
        session_kind=run.session_kind,
        started_at=run.started_at,
        history=run.history,
        visits=run.visits,
        status=run.status,
        current=run.current,
    )


def load_run_timeline(run_id: str, state_dir: Path) -> dict:
    """The view model of one run's timeline.

    Tries the session log, then the saved usage.json, then the history alone
    (times only, no token data).
    """
    run = load_run(state_dir, run_id)
    data = _compute_run_usage(run)
    if data is None:
        data = usage.load_usage(state_dir, run_id)
    timeline = data.get("timeline") if data else None
    if timeline is None:
        timeline = usage.timeline_from_history(
            history=run.history,
            started_at=run.started_at,
            status=run.status,
            current=run.current,
            now=datetime.now().astimezone(),
        )
    return timeline_mod.build_view(
        run_id=run.run_id, definition=run.definition, timeline=timeline
    )


def timeline_text(
    run_ids: list[str],
    state_dir: Path,
    output: str,
    open_browser: bool,
    as_json: bool,
) -> str:
    views = [load_run_timeline(rid, state_dir) for rid in run_ids]
    if as_json:
        return (
            json.dumps({"runs": views}, ensure_ascii=False, indent=2, allow_nan=False)
            + "\n"
        )
    html = timeline_mod.render_html(views)
    if output == "-":
        return html
    # New files are private (0600); a symlink at the path is refused, not followed.
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(output, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(html)
    except OSError as e:
        raise FlowError(f"cannot write {output}: {e.strerror}") from e
    if open_browser:
        import webbrowser

        with contextlib.suppress(Exception):
            webbrowser.open(Path(output).resolve().as_uri())
    return f"{output}\n"


def load_run_usage(run_id: str, state_dir: Path, save: bool = False) -> dict:
    """Usage of a run: computed from the session log, else the saved usage.json.

    With save=True a freshly computed result is written to usage.json; a saved
    file that was merely read is left alone.
    """
    run = load_run(state_dir, run_id)
    data = _compute_run_usage(run)
    if data is not None:
        if save:
            try:
                usage.save_usage(state_dir, run_id, data)
            except OSError as e:
                raise FlowError(
                    f"cannot save usage for run {run_id}: {e.strerror}"
                ) from e
        return data
    data = usage.load_usage(state_dir, run_id)
    if data is None:
        raise FlowError(
            f"no usage data for run {run_id}: no session log and no saved usage.json"
        )
    return data


def usage_text(run_ids: list[str], state_dir: Path, save: bool, as_json: bool) -> str:
    per_run = {rid: load_run_usage(rid, state_dir, save) for rid in run_ids}
    agg = usage.aggregate(list(per_run.values()))
    if as_json:
        out = {**agg, "per_run": per_run}
        return json.dumps(out, ensure_ascii=False, indent=2) + "\n"
    return usage.format_table(agg)


def _save_usage_on_end(run: Run, state_dir: Path) -> None:
    """Save the run's per-state token usage; never fail the step that ended the run."""
    try:
        data = _compute_run_usage(run)
        if data is not None:
            usage.save_usage(state_dir, run.run_id, data)
    except Exception as e:  # noqa: BLE001 - usage is best effort
        print(
            f"warning: could not save usage for run {run.run_id}: {e}",
            file=sys.stderr,
        )


def _scan_runs(state_dir: Path) -> list[tuple[str, Run | None, float]]:
    """(run id, run or None if unreadable, mtime) for each run file, oldest first."""
    found: list[tuple[str, Run | None, float]] = []
    if not state_dir.is_dir():
        return found
    for path in state_dir.glob("*.json"):
        run_id = path.stem
        if not RUN_ID_RE.match(run_id):
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        try:
            run: Run | None = load_run(state_dir, run_id)
        except FlowError:
            run = None
        found.append((run_id, run, mtime))
    found.sort(key=lambda r: (r[2], r[0]))
    return found


def _in_session(run: Run, session_id: str) -> bool:
    """True if the session started the run or ran one of its `next`s."""
    if not session_id:
        return False  # older runs record "" and must not match it
    ids = [run.session_id, *(h.get("session_id") for h in run.history)]
    return session_id in ids


def _progress_definition(definition: str) -> tuple[str, Definition | None]:
    """The definition as it is now: (it loads or not, the definition if it does)."""
    try:
        return "ok", load_definition(Path(definition))
    except (FlowError, OSError):
        return "missing", None


def _spent_seconds(run: Run) -> dict[str, float]:
    """Seconds spent in each state's finished visits, from the history alone.

    A visit lasts from the previous `at` (the run start for the first one) to its
    own `at`. The current visit is not finished, so it is not counted. A missing
    or unreadable time leaves that visit out.
    """
    spent: dict[str, float] = {}
    prev = run.started_at or None
    for h in run.history:
        at = h.get("at")
        try:
            secs = (
                datetime.fromisoformat(at) - datetime.fromisoformat(prev)
            ).total_seconds()
        except (TypeError, ValueError):
            secs = None
        prev = at
        if secs is not None and secs >= 0:
            spent[h["state"]] = round(spent.get(h["state"], 0.0) + secs, 3)
    return spent


def _progress_state(st: State, run: Run, spent: dict[str, float]) -> dict:
    if st.choices:
        edges = [{"label": c.label, "goto": c.goto} for c in st.choices]
    else:
        edges = [] if st.goto is None else [{"label": None, "goto": st.goto}]
    return {
        "id": st.id,
        "group": st.group,
        "visits": run.visits.get(st.id, 0),
        "spent": spent.get(st.id),
        "max_visits": st.max_visits,
        "gate": st.gate,
        "end": st.end,
        "next": edges,
    }


def _progress_run(run: Run, mtime: float, loaded: dict) -> dict:
    if run.definition not in loaded:
        loaded[run.definition] = _progress_definition(run.definition)
    state, defn = loaded[run.definition]
    if defn is not None and defn.hash != run.definition_hash:
        state = "changed"
    started = run.started_at or None
    spent = _spent_seconds(run)
    return {
        "run_id": run.run_id,
        "definition": run.definition,
        "name": Path(run.definition).parent.name,
        "status": run.status,
        "started_at": started,
        "updated_at": datetime.fromtimestamp(mtime)
        .astimezone()
        .isoformat(timespec="milliseconds"),
        "current": run.current,
        "current_since": run.history[-1]["at"] if run.history else started,
        "definition_state": state,
        "states": []
        if defn is None
        else [_progress_state(st, run, spent) for st in defn.states.values()],
    }


def progress_data(session_id: str, state_dir: Path) -> dict:
    """The runs of one session, newest first, for a progress display.

    Read-only: it takes no lock, writes nothing and runs no state command.
    Unreadable run files are left out.
    """
    runs: list[dict] = []
    loaded: dict[str, tuple[str, Definition | None]] = {}
    for _, run, mtime in reversed(_scan_runs(state_dir)):
        if run is None:
            continue
        try:
            if _in_session(run, session_id):
                runs.append(_progress_run(run, mtime, loaded))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue  # a field of the wrong type
    return {"schema": 1, "runs": runs}


def _definition_mark(run: Run, current: dict[str, str | None]) -> str:
    """Suffix for a run whose definition is missing or changed, else "".

    `current` caches the hash of each definition file by path (None if it
    cannot be loaded), so that runs of the same definition load it once.
    """
    path = Path(run.definition)
    if not path.is_file():
        return " [definition missing]"
    if run.definition not in current:
        try:
            current[run.definition] = load_definition(path).hash
        except FlowError:
            current[run.definition] = None
    return (
        ""
        if current[run.definition] == run.definition_hash
        else " [definition changed]"
    )


def _display_definition(definition: str) -> str:
    """The definition path relative to the working directory if it is under it,
    otherwise as stored (the full path)."""
    path = Path(definition)
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return definition


def runs_text(state_dir: Path) -> str:
    """List the runs: id, status, last update and definition.

    The definition is shown relative to the working directory when it is under
    it, otherwise as a full path. A run whose definition no longer matches the one it started with is marked:
    continue it with `next --force`, or remove it with `gc`.
    """
    rows = _scan_runs(state_dir)
    if not rows:
        return f"no runs in {state_dir}\n"
    lines = []
    current: dict[str, str | None] = {}
    for run_id, run, mtime in rows:
        updated = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        if run is None:
            lines.append(f"{run_id}  corrupt  {updated}")
        else:
            lines.append(
                f"{run_id}  {run.status}  {updated}  {_display_definition(run.definition)}"
                + _definition_mark(run, current)
            )
    return "\n".join(lines) + "\n"


def gc_runs(
    state_dir: Path,
    older_than: float | None = None,
    done: bool = False,
    corrupt: bool = False,
) -> str:
    """Delete runs that match every given filter; unreadable run files are kept
    unless `corrupt` is given.

    `older_than` is a number of days since the run was last updated; `done`
    selects runs that have ended. `corrupt` instead deletes the unreadable run
    files (such as the empty file a killed `start` leaves) and nothing else.
    A run that another process holds is skipped. At least one filter is required.
    """
    if older_than is None and not done and not corrupt:
        raise FlowError("gc needs --older-than DAYS, --done and/or --corrupt")
    if corrupt and (older_than is not None or done):
        raise FlowError("--corrupt cannot be combined with --older-than or --done")
    if older_than is not None and not 0 <= older_than < float("inf"):
        raise FlowError("--older-than must be a non-negative number of days")
    cutoff = None if older_than is None else time.time() - older_than * 86400

    def selected(run: Run | None, mtime: float) -> bool:
        if corrupt != (run is None):
            return False
        if run is not None:
            if done and run.status != "ended":
                return False
            if cutoff is not None and mtime > cutoff:
                return False
        return True

    removed = []
    for run_id, run, mtime in _scan_runs(state_dir):
        if not selected(run, mtime):
            continue
        try:
            with _run_lock(state_dir, run_id):
                # The run may have been saved or removed since the scan: check again.
                try:
                    mtime = _run_path(state_dir, run_id).stat().st_mtime
                except OSError:
                    continue  # already removed
                try:
                    run = load_run(state_dir, run_id)
                except FlowError:
                    run = None
                if not selected(run, mtime):
                    continue
                _run_path(state_dir, run_id).unlink(missing_ok=True)
                shutil.rmtree(state_dir / run_id, ignore_errors=True)
                _lock_path(state_dir, run_id).unlink(missing_ok=True)
        except FlowError:
            continue  # in use by another process
        removed.append(run_id)
    if not removed:
        return "no runs removed\n"
    return (
        "".join(f"removed {r}\n" for r in removed) + f"{len(removed)} run(s) removed\n"
    )


def status_text(run_id: str, state_dir: Path) -> str:
    run = load_run(state_dir, run_id)
    visits = ", ".join(f"{k}={v}" for k, v in run.visits.items())
    lines = [
        f"Run: {run.run_id}",
        f"Definition: {run.definition}",
        f"Status: {run.status}",
        f"Current: {run.current}",
        f"Visits: {visits}",
    ]
    if run.args:
        lines.insert(4, "Args: " + ", ".join(f"{k}={v}" for k, v in run.args.items()))
    if run.history:
        lines.append("History:")
        lines += [
            f"  {i}. {h['state']} (result: {h['label'] or '-'})"
            + (f" (approval: {h['approval']})" if "approval" in h else "")
            for i, h in enumerate(run.history, 1)
        ]
    else:
        lines.append("History: (none)")
    if run.notes:
        lines.append("Notes:")
        lines += [
            f"  {n.get('at', '-')} [{n.get('state', '-')}] {n.get('text', '')}"
            for n in run.notes
        ]
    return "\n".join(lines) + "\n"


def show_step(run_id: str, state_dir: Path, cmd: str = "flow") -> str:
    """Render the current step again, exactly as `next` printed it on entering it.

    The run keeps no copy of its definition, so the definition must be unchanged
    since the run last advanced (the check `next` makes without --force): the text
    shown is then the text the run follows. A command the step ran is not run
    again; its recorded outcome is shown. An ended run gives only `Flow complete.`.
    """
    run = load_run(state_dir, run_id)
    if run.status == "ended":
        return "Flow complete.\n"
    path = Path(run.definition)
    if not path.is_file():
        raise FlowError(f"definition not found: {path}")
    defn = load_definition(path)
    if defn.hash != run.definition_hash:
        raise FlowError(
            f"definition changed since the run started: {path}; "
            "the step text the run follows can no longer be shown"
        )
    if run.current not in defn.states:
        raise FlowError(
            f"current state '{run.current}' no longer exists in the definition"
        )
    visit = run.visits.get(run.current, 1)
    result = next(
        (
            c
            for c in reversed(run.commands)
            if c.get("state") == run.current and c.get("visit") == visit
        ),
        None,
    )
    return render_step(defn, run.current, run.run_id, cmd, result, run.args)


def _replay_exceeded(run: Run) -> dict[str, int]:
    """Count on_exceed entries of a run with no recorded counts by replaying its history."""
    path = Path(run.definition)
    if not path.is_file():
        raise FlowError(f"definition not found: {path}")
    defn = load_definition(path)
    if defn.hash != run.definition_hash:
        raise FlowError(
            f"definition changed since the run last advanced: {path}; "
            "the history cannot be replayed to count on_exceed entries"
        )
    exceeded: dict[str, int] = {}
    visits = {defn.start: 1}
    for h in run.history:
        if h["state"] not in defn.states:
            raise FlowError(f"state '{h['state']}' no longer exists in the definition")
        target, hit = _resolve_target(defn, visits, h["state"], h["label"])
        for sid in hit:
            exceeded[sid] = exceeded.get(sid, 0) + 1
        visits[target] = visits.get(target, 0) + 1
    return exceeded


def stats_json(run_id: str, state_dir: Path) -> str:
    """Per-state visit counts and on_exceed entries of one run, as JSON.

    Visits and exceed counts both come from the run record: `next` counts a state
    each time its max_visits was hit and the step was redirected to its on_exceed.
    A run written before that was recorded has no counts; for it they are found by
    replaying the history against the definition, which must be unchanged.
    """
    run = load_run(state_dir, run_id)
    exceeded = run.exceeded if run.exceeded is not None else _replay_exceeded(run)
    states = {
        sid: {"visits": run.visits.get(sid, 0), "exceeded": exceeded.get(sid, 0)}
        for sid in run.visits
    }
    data = {
        "run_id": run.run_id,
        "definition": run.definition,
        "status": run.status,
        "steps": len(run.history),
        "exceeded_total": sum(exceeded.values()),
        "states": states,
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# dry run
# ---------------------------------------------------------------------------

DRY_RUN_ID = "dry-run"
DRY_RUN_SEPARATOR = "\n---\n\n"
DRY_RUN_MAX_STEPS = 1000


def _dry_step(defn: Definition, state_id: str, cmd: str, seen_notes: set[str]) -> str:
    """Render one step for a dry run: a state's command is shown, never executed."""
    run = Run(DRY_RUN_ID, str(defn.path), "", state_id, {}, [], "running")
    result = execute_state(defn, defn.states[state_id], run, None, dry=True)
    return render_step(defn, state_id, DRY_RUN_ID, cmd, result, seen_notes=seen_notes)


def dry_run(
    defn_path: Path,
    results: list[str] | None,
    cmd: str = "flow",
    brief: bool = False,
) -> str:
    """Show what a run would print, without creating any state.

    Without results, every state is rendered in definition order. With results, the
    flow is walked from the start state; steps without choices advance on their own.
    With brief, only the state ids (and the result taken at each step) are printed.
    A note that an earlier step already showed is replaced by "(same as above)".
    """
    defn = load_definition(defn_path)
    seen: set[str] = set()
    if results is None:
        if brief:
            return "\n".join(defn.states) + "\n"
        return DRY_RUN_SEPARATOR.join(
            _dry_step(defn, sid, cmd, seen) for sid in defn.states
        )

    queue = list(results)
    total = len(results)
    visits = {defn.start: 1}
    current = defn.start
    steps = [current if brief else _dry_step(defn, current, cmd, seen)]
    note = ""
    for _ in range(DRY_RUN_MAX_STEPS):
        st = defn.states[current]
        if st.end:
            break
        if st.choices:
            if not queue:
                note = f"(results exhausted at {current})"
                break
            label = queue.pop(0)
            if all(c.label != label for c in st.choices):
                labels = ", ".join(c.label for c in st.choices)
                raise FlowError(
                    f"result #{total - len(queue)} '{label}' is unknown at state "
                    f"'{current}'; choose one of: {labels}"
                )
        else:
            label = None
        prev = current
        current = step_target(defn, visits, current, label)
        visits[current] = visits.get(current, 0) + 1
        if brief:
            steps.append(
                f"{prev} --{label}--> {current}" if label else f"{prev} -> {current}"
            )
        else:
            steps.append(_dry_step(defn, current, cmd, seen))
    else:
        raise FlowError(f"dry-run did not finish within {DRY_RUN_MAX_STEPS} steps")
    if queue:
        note = f"(results left over: {', '.join(queue)})"
    if brief:
        return "\n".join(steps) + (f"\n{note}" if note else "") + "\n"
    out = DRY_RUN_SEPARATOR.join(steps)
    return out + (f"\n{note}\n" if note else "")


# ---------------------------------------------------------------------------
# scenario test
# ---------------------------------------------------------------------------

SCENARIO_KEYS = {"name", "choices", "expect"}


def _read_scenarios(path: Path) -> list[dict]:
    """Read and validate the [[scenario]] tables of a scenario file."""
    raw = parse_toml(path, read_source(path))
    extra = set(raw) - {"scenario"}
    items = raw.get("scenario")
    if extra or not isinstance(items, list) or not items:
        raise FlowError(
            f"{path}: expected one or more [[scenario]] tables and nothing else"
        )
    for i, sc in enumerate(items, 1):
        where = f"{path}: scenario #{i}"
        if not isinstance(sc, dict):
            raise FlowError(f"{where}: must be a table")
        if set(sc) - SCENARIO_KEYS:
            raise FlowError(f"{where}: unknown keys {sorted(set(sc) - SCENARIO_KEYS)}")
        if not isinstance(sc.get("name"), str) or not sc["name"]:
            raise FlowError(f"{where}: name must be a non-empty string")
        for key in ("choices", "expect"):
            v = sc.get(key)
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise FlowError(f"{where}: {key} must be a list of strings")
    return items


def _walk_scenario(defn: Definition, choices: list[str]) -> list[str]:
    """Walk the definition from the start with the given results; return the states passed.

    Mirrors a real run (max_visits / on_exceed apply) but never executes a state's command.
    """
    queue = list(choices)
    visits = {defn.start: 1}
    current = defn.start
    path = [current]
    for _ in range(DRY_RUN_MAX_STEPS):
        st = defn.states[current]
        if st.end:
            break
        if st.choices:
            if not queue:
                raise FlowError(f"results exhausted at {current}")
            label = queue.pop(0)
        else:
            label = None
        current = step_target(defn, visits, current, label)
        visits[current] = visits.get(current, 0) + 1
        path.append(current)
    else:
        raise FlowError(f"did not finish within {DRY_RUN_MAX_STEPS} steps")
    if queue:
        raise FlowError(f"results left over: {', '.join(queue)}")
    return path


def run_scenarios(defn_path: Path, scenario_path: Path) -> tuple[str, bool]:
    """Check every scenario against the definition; return (report, all passed)."""
    defn = load_definition(defn_path)
    lines = []
    ok = True
    for sc in _read_scenarios(scenario_path):
        try:
            got = _walk_scenario(defn, sc["choices"])
        except FlowError as e:
            ok = False
            lines.append(f"FAIL: {sc['name']}: {e}")
            continue
        if got == sc["expect"]:
            lines.append(f"ok: {sc['name']}")
        else:
            ok = False
            lines.append(
                f"FAIL: {sc['name']}: expected {' -> '.join(sc['expect']) or '(none)'}, "
                f"got {' -> '.join(got)}"
            )
    return "\n".join(lines) + "\n", ok


# ---------------------------------------------------------------------------
# graph
# ---------------------------------------------------------------------------


_HEAT_FILLS = ("#fff3cd", "#ffd966", "#f4a259", "#e4572e")


def _format_tokens(n: float) -> str:
    """1234 -> '1.2k', 1234567 -> '1.2M'; values under 1000 are plain integers."""
    if round(n) < 1000:
        return str(round(n))
    # Thresholds sit where the one-decimal value would round up to 1000 of the unit.
    if n < 999_950:
        return f"{n / 1000:.1f}k"
    if n < 999_950_000:
        return f"{n / 1_000_000:.1f}M"
    return f"{n / 1_000_000_000:.1f}G"


def _heat_step(share: float) -> int:
    """Map a share of the total (0 < share <= 1) to a heat step 1..4."""
    for step, upper in enumerate((0.25, 0.5, 0.75), start=1):
        if share < upper:
            return step
    return 4


def _run_warnings(defn_path: Path, run: Run) -> list[str]:
    """Reasons why the colours of `run` may not fit the definition being drawn."""
    defn = load_definition(defn_path)
    warnings = []
    if defn.path.resolve() != Path(run.definition).resolve():
        warnings.append(f"run {run.run_id} was started from {run.definition}")
    elif defn.hash != run.definition_hash:
        warnings.append(f"{defn_path} has changed since run {run.run_id} last advanced")
    extra = sorted({run.current, *run.visits} - set(defn.states))
    if extra:
        warnings.append(
            f"run has states that are not in {defn_path}: " + ", ".join(extra)
        )
    return warnings


def graph_mermaid(
    defn_path: Path,
    usage_agg: dict | None = None,
    run_position: tuple[str, set[str]] | None = None,
) -> str:
    """Draw the state transitions of a definition as a Mermaid flowchart.

    Node ids are prefixed with `n_` so a state named like a Mermaid keyword (`end`) is safe.
    A goto or a choice is a solid arrow (a choice carries its label); on_exceed is dashed.
    With `usage_agg` (the result of usage.aggregate) nodes show mean tokens and visits,
    and are shaded by their share of the total tokens.
    With `run_position` (the current state and the visited states of one run) the current
    node and the other visited nodes are coloured. Do not combine it with `usage_agg`:
    both set the fill.
    """
    defn = load_definition(defn_path)
    stats = (usage_agg or {}).get("states", {})
    grand = sum(
        s.get("total_mean", 0) for sid, s in stats.items() if sid in defn.states
    )
    lines = ["flowchart TD", f"  start_node((start)) --> n_{defn.start}"]
    heat: list[tuple[str, int]] = []
    for st in defn.states.values():
        label = st.id
        s = stats.get(st.id)
        if s and s.get("total_mean", 0) > 0 and grand > 0:
            label += (
                f"<br/>{_format_tokens(s['total_mean'])} tokens"
                f"<br/>{s['visits_mean']:.1f} visits"
            )
            heat.append((st.id, _heat_step(s["total_mean"] / grand)))
        shape = f'(["{label}"])' if st.end else f'["{label}"]'
        lines.append(f"  n_{st.id}{shape}")
    for st in defn.states.values():
        if st.goto is not None:
            lines.append(f"  n_{st.id} --> n_{st.goto}")
        for c in st.choices:
            lines.append(f"  n_{st.id} -->|{c.label}| n_{c.goto}")
        if st.on_exceed is not None:
            lines.append(f"  n_{st.id} -.->|max {st.max_visits}| n_{st.on_exceed}")
    if usage_agg is not None:
        for i, fill in enumerate(_HEAT_FILLS, start=1):
            lines.append(f"  classDef heat{i} fill:{fill},color:#222")
        lines.extend(f"  class n_{sid} heat{step}" for sid, step in heat)
    if run_position is not None:
        current, visited = run_position
        lines.append("  classDef visited fill:#cfe8cf,color:#222")
        lines.append(
            "  classDef current fill:#4c8eda,color:#fff,stroke:#1f4e8c,stroke-width:3px"
        )
        for sid in defn.states:
            if sid == current:
                lines.append(f"  class n_{sid} current")
            elif sid in visited:
                lines.append(f"  class n_{sid} visited")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# export: write a definition back as plain skill instructions
# ---------------------------------------------------------------------------

# The only wording the export owns. Everything else is copied from the definition
# or written with symbols (`->`, ids in backticks), so a round trip does not depend on a language.
EXPORT_WORDS = {
    "en": {
        "start": "Start at `{id}`.",
        "always": "Notes for every step:",
        "notes": "Notes:",
        "end": "(End of the procedure.)",
        "limit": "(at most {n} times → `{target}`)",
        "unenforced": "Not enforced without the flow engine: {items}.",
        "run": "Run `{cmd}` first.",
        "delegate": "Hand this step to the subagent `{name}`.",
        "gate": "Ask the user to confirm before going on; do not go on if rejected.",
        "run_id": "Before you start, choose a new id for this run (never used before; "
        "letters, digits, `-` and `_`, such as the date and time plus a few random "
        "characters) and write it wherever `{ref}` appears.",
    },
    "ja": {
        "start": "`{id}` から始める。",
        "always": "すべての手順に共通する注意:",
        "notes": "注意:",
        "end": "（手順はここで終わり。）",
        "limit": "（最大 {n} 回 → `{target}`）",
        "unenforced": "flow エンジンがないと強制されない: {items}。",
        "run": "まず `{cmd}` を実行する。",
        "delegate": "この手順はサブエージェント `{name}` に任せる。",
        "gate": "進む前にユーザーに確認し、却下されたら進めない。",
        "run_id": "始める前に、この実行の新しい id を 1 つ決め（これまでに使っていないもの。"
        "英数字と `-`、`_`。日時に数文字の乱数を足すなど）、`{ref}` の箇所にはその id を書く。",
    },
}
EXPORT_LANGS = ("auto", *EXPORT_WORDS)
_CJK_RE = re.compile(r"[぀-ヿ]")


def detect_export_lang(texts: list[str]) -> str:
    """`ja` if any text has kana (kanji alone also appears in English prose), else `en`."""
    return "ja" if any(_CJK_RE.search(t) for t in texts) else "en"


def export_skill(defn_path: Path, lang: str = "auto") -> tuple[str, list[str]]:
    """Write a definition as skill instructions that need no engine.

    Returns (markdown, dropped): `dropped` lists what the text can no longer enforce.
    Each state is a `## <id>` section; a choice is "- `label` → `goto`: when",
    a plain transition is "→ `goto`", and a visit limit is `(at most N times → target)`.
    """
    if lang not in EXPORT_LANGS:
        raise FlowError(
            f"unknown language {lang!r} (choose from {', '.join(EXPORT_LANGS)})"
        )
    defn = load_definition(defn_path)
    base = defn.base_dir

    def text(value: Text) -> str:
        return read_text_value(value, base, defn.sources)

    if lang == "auto":
        samples = [text(s.prompt) for s in defn.states.values()]
        samples += [text(c.when) for s in defn.states.values() for c in s.choices]
        lang = detect_export_lang(samples)
    w = EXPORT_WORDS[lang]

    dropped: list[str] = []
    if len(defn.sources.keys() - defn.text_files) > 1:
        dropped.append(
            "include: the parts were merged into one text (ids may be prefixed)"
        )
    texts = [*defn.always, *defn.common.values()]
    for st in defn.states.values():
        texts += [st.prompt, *st.always, *(c.when for c in st.choices)]
    out = [w["start"].format(id=defn.start)]
    if any(RUN_ID_REF in text(t) for t in texts):
        dropped.append(
            f"{RUN_ID_REF}: left as written, the reader of the skill has to choose the id"
        )
        out += ["", w["run_id"].format(ref=RUN_ID_REF)]
    always_texts = [text(n) for n in defn.always]
    if always_texts:
        out += ["", w["always"], *(f"- {t}" for t in always_texts)]
    for st in defn.states.values():
        out += ["", f"## {st.id}", ""]
        if isinstance(st.prompt, dict):
            dropped.append(
                f"state {st.id}: the prompt file {st.prompt['file']} was copied in"
            )
        if st.run is not None:
            out += [w["run"].format(cmd=shlex.join(st.run)), ""]
        if st.delegate:
            out += [w["delegate"].format(name=st.delegate), ""]
        if st.gate:
            out += [w["gate"], ""]
        out.append(text(st.prompt))
        notes: list[str] = []
        for item in [*st.always, *(defn.common[n] for n in st.notes)]:
            t = text(item)
            if t not in notes and t not in always_texts:
                notes.append(t)
        if notes:
            out += ["", w["notes"], *(f"- {n}" for n in notes)]
        out.append("")
        if st.end:
            out.append(w["end"])
        elif st.choices:
            out += [f"- `{c.label}` → `{c.goto}`: {text(c.when)}" for c in st.choices]
        else:
            out.append(f"→ `{st.goto}`")
        unenforced: list[str] = []
        if st.max_visits is not None:
            out.append(w["limit"].format(n=st.max_visits, target=st.on_exceed))
            unenforced.append("max_visits")
            dropped.append(
                f"state {st.id}: max_visits {st.max_visits} is no longer enforced (on_exceed: {st.on_exceed})"
            )
        if st.run is not None:
            unenforced.append("run")
            dropped.append(f"state {st.id}: run is no longer executed by the engine")
        if st.delegate:
            unenforced.append("delegate")
            dropped.append(f"state {st.id}: delegate is no longer set up by the engine")
        if st.gate:
            unenforced.append("gate")
            dropped.append(f"state {st.id}: gate is no longer recorded by the engine")
        if unenforced:
            out.append(w["unenforced"].format(items=", ".join(unenforced)))
    return "\n".join(out) + "\n", dropped


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------


def _split_comment(line: str) -> tuple[str, str]:
    """Split a TOML line into (code, trailing comment); a # inside a string is not a comment."""
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return line[:i], line[i:]
        i += 1
    return line, ""


def _rewrite_ids(text: str, old: str, new: str) -> str:
    """Rename a state id in table headers and in start/goto/on_exceed values.

    Comments and multi-line strings (prompt bodies) are left untouched.
    """
    old_re = re.escape(old)
    # Accept `[states.b]`, `[states . b]` and `[states."b"]` (the quotes are kept).
    head_re = re.compile(
        rf"""^(\s*\[\[?\s*states\s*\.\s*)(["']?){old_re}\2(?=[.\]\s])"""
    )
    # A key must start the line, or follow `{` / `,` inside an inline table.
    key_re = re.compile(
        rf"""(?:^|(?<=[{{,]))(\s*)(start|goto|on_exceed)(\s*=\s*)(["']){old_re}\4"""
    )
    # The values of an include state's `exits` (parent state ids) are references too.
    # They appear as `exits = { k = "v" }`, `exits.k = "v"` or under `[states.X.exits]`.
    exits_head_re = re.compile(
        r"""^\s*\[\s*states\s*\.\s*(?:"[^"]*"|'[^']*'|[^.\]\s]+)\s*\.\s*exits\s*\]"""
    )
    exits_val_re = re.compile(rf"""(=\s*)(["']){old_re}\2(?=\s*[,}}]|\s*$)""")
    exits_inline_re = re.compile(r"""(?:^|(?<=[{,]))(\s*exits\s*=\s*)(\{.*\})""")
    exits_dotted_re = re.compile(
        rf"""^(\s*exits\s*\.\s*(?:"[^"]*"|'[^']*'|[^\s=]+)\s*=\s*)(["']){old_re}\2"""
    )

    def swap_id(m: re.Match[str]) -> str:
        # group 1 = text before the id, group 2 = its opening quote (may be empty)
        return f"{m.group(1)}{m.group(2)}{new}{m.group(2)}"

    out: list[str] = []
    delim: str | None = None  # open multi-line string delimiter, if inside one
    in_exits = False  # inside a `[states.X.exits]` table
    for line in text.splitlines(keepends=True):
        if delim is not None:
            if delim in line:
                delim = None
            out.append(line)
            continue
        if not line.lstrip().startswith("#"):
            code, comment = _split_comment(line)
            if code.lstrip().startswith("["):
                in_exits = bool(exits_head_re.match(code))
            elif in_exits:
                code = exits_val_re.sub(swap_id, code)
            code = head_re.sub(swap_id, code)
            code = exits_dotted_re.sub(swap_id, code)
            code = exits_inline_re.sub(
                lambda m: m.group(1) + exits_val_re.sub(swap_id, m.group(2)),
                code,
            )
            code = key_re.sub(
                lambda m: (
                    f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}{new}{m.group(4)}"
                ),
                code,
            )
            line = code + comment
            for d in ('"""', "'''"):
                if line.count(d) % 2 == 1:
                    delim = d
                    break
        out.append(line)
    return "".join(out)


def rename_state(defn_path: Path, old: str, new: str, allow_end: bool = False) -> None:
    """Rename a state everywhere it is referenced in this file.

    Limit: only this file is rewritten. An end state (`end = true`) of a part is
    named by the `exits` keys of every include state that uses the part; those
    live in other files and are not updated. The tool cannot tell a part from a
    root definition, so renaming an end state is refused unless `allow_end` is
    set (for a root definition, or when the includers are fixed by hand).

    The result is linted before it replaces the file; if it introduces any new
    lint error, the original file is left untouched and FlowError is raised.
    """
    path = Path(defn_path)
    states = read_toml(path).get("states")
    if not isinstance(states, dict) or old not in states:
        raise FlowError(f"state not found: {old}")
    if not ID_RE.match(new):
        raise FlowError(f"invalid state id '{new}': must match {ID_RE.pattern}")
    if new in states:
        raise FlowError(f"state already exists: {new}")
    old_st = states[old]
    if not allow_end and isinstance(old_st, dict) and old_st.get("end") is True:
        raise FlowError(
            f"'{old}' is an end state: if this file is included by another definition, "
            f"the `exits` keys of its include states would still say '{old}' "
            "(exits-missing / exits-unknown). Rename the matching `exits` keys in every "
            f"includer by hand, then re-run with --allow-end; {path} was not changed"
        )

    def errors_of(p: Path) -> Counter:
        return Counter(i.code for i in lint(p) if i.level == "error")

    before = errors_of(path)
    new_text = _rewrite_ids(path.read_bytes().decode("utf-8"), old, new)
    try:
        renamed = tomllib.loads(new_text).get("states")
    except tomllib.TOMLDecodeError:
        renamed = {new: None}  # a syntax error is reported by the lint below
    if not isinstance(renamed, dict) or new not in renamed:
        raise FlowError(
            f"cannot find the table header of state '{old}' in a supported form "
            f"([states.{old}]); {path} was not changed"
        )
    # Lint the new text from a scratch file next to the flow (relative parts resolve the same).
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new_text.encode("utf-8"))
        after = errors_of(tmp)
        worse = sorted(code for code, n in after.items() if n > before.get(code, 0))
        if worse:
            raise FlowError(
                f"rename would introduce lint errors ({', '.join(worse)}); {path} was not changed"
            )
        write_atomic(path, new_text)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# new / fmt
# ---------------------------------------------------------------------------

# Canonical key order per kind of table; keys not listed keep their order after the listed ones.
FMT_ORDER = {
    "top": ("schema", "engine", "start"),
    "notes": ("always", "common"),
    "arg": ("required", "default"),
    "state": (
        "prompt",
        "notes",
        "delegate",
        "gate",
        "run",
        "timeout",
        "cwd",
        "output_lines",
        "include",
        "exits",
        "goto",
        "end",
        "max_visits",
        "on_exceed",
    ),
    "choice": ("label", "when", "goto"),
}
FMT_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=\s*(.*)$")

NEW_TEMPLATE = """\
schema = 1
# engine = ">=1.0"  # minimum deskil version this definition needs
start = "do_work"

[states.do_work]
prompt = "Describe what to do at this step."
goto = "check"

[states.check]
prompt = "Check the result of the previous step."

[[states.check.choices]]
label = "pass"
when = "The result is correct"
goto = "report"

[[states.check.choices]]
label = "fail"
when = "The result is not correct"
goto = "fix"

[states.fix]
prompt = "Find the cause and fix it."
goto = "check"
max_visits = 2
on_exceed = "report_fail"

[states.report]
prompt = "Report the result."
end = true

[states.report_fail]
prompt = "Report that the work could not be completed."
end = true
"""


# JSON Schema of a definition, for editors (Taplo reads the `#:schema` directive).
SCHEMA_FILE = Path(__file__).resolve().parent / "flow.schema.json"


def _schema_directive(path: Path) -> str:
    """The `#:schema <relative path>` line for a new definition.

    Returns "" unless the schema is shipped and the definition lives in the same repository
    as it: a path into a plugin cache would be machine-specific once committed elsewhere.
    """
    if not SCHEMA_FILE.is_file():
        return ""
    # Resolve the directory so a link on the way does not change what `..` means.
    start = path.parent.resolve()
    repo = SCHEMA_FILE.parents[2]
    if not start.is_relative_to(repo):
        return ""
    try:
        rel = os.path.relpath(SCHEMA_FILE, start)
    except ValueError:  # e.g. another drive on Windows
        return ""
    return f"#:schema {Path(rel).as_posix()}\n"


def new_definition(path: Path) -> None:
    """Write a template definition; never overwrite an existing file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        _schema_directive(path) + NEW_TEMPLATE
    )  # before open: a failure leaves no empty file
    try:
        # Mode "x" fails if the path exists (a symlink included), so nothing is overwritten.
        with open(path, "x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError:
        raise FlowError(f"already exists: {path}") from None


def _advance(line: str, delim: str | None, depth: int) -> tuple[str | None, int]:
    """Scan one line of a TOML value; return the open multi-line string delimiter and bracket depth."""
    i = 0
    while i < len(line):
        if delim:
            if delim == '"""' and line[i] == "\\":
                i += 2
            elif line.startswith(delim, i):
                i += 3
                # Up to two extra quotes may directly precede the closing delimiter.
                while i < len(line) and line[i] == delim[0]:
                    i += 1
                delim = None
            else:
                i += 1
            continue
        ch = line[i]
        if line.startswith('"""', i) or line.startswith("'''", i):
            delim = line[i : i + 3]
            i += 3
        elif ch in "\"'":
            i += 1
            while i < len(line) and line[i] != ch:
                i += 2 if ch == '"' and line[i] == "\\" else 1
            i += 1
        elif ch == "#":
            break
        else:
            depth += (ch in "[{") - (ch in "]}")
            i += 1
    return delim, depth


def _trim_blank(lines: list[str]) -> list[str]:
    """Drop blank lines at both ends and trailing spaces of the (comment) lines."""
    out = [ln.rstrip() for ln in lines]
    while out and not out[0]:
        out.pop(0)
    while out and not out[-1]:
        out.pop()
    return out


def _table_kind(header: str | None) -> str | None:
    if header is None:
        return "top"
    name = _split_comment(header)[0].strip().strip("[]")
    parts = [p.strip().strip("\"'") for p in name.split(".")]
    if parts == ["notes"]:
        return "notes"
    if parts[0] == "args" and len(parts) == 2:
        return "arg"
    if parts[0] == "states" and len(parts) == 2:
        return "state"
    if parts[0] == "states" and len(parts) == 3 and parts[2] == "choices":
        return "choice"
    return None


def _format_entry(lines: list[str], key: str, rest: str) -> list[str]:
    """Normalise `key = value` on the first line unless it carries a comment; keep the value as is."""
    first = lines[0]
    if not _split_comment(first)[1]:
        first = f"{key} = {rest}"
        if len(lines) == 1:
            first = first.rstrip()
    return [first, *lines[1:]]


def format_text(text: str) -> str:
    """Sort the keys of each known table and normalise the layout of a definition.

    Line based: a comment stays with the key below it, a line that has a trailing
    comment is kept as is, and multi-line strings are never touched.
    """
    lines = text.splitlines()
    # Each section: [header, leading comments, entries, trailing comments];
    # the first one holds the top-level keys.
    sections: list[list] = [[None, [], [], []]]
    trivia: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            trivia.append(line)
            i += 1
        elif stripped.startswith("["):
            # Only comments that touch the header belong to it; the rest end the previous table.
            cut = max((n + 1 for n, t in enumerate(trivia) if not t.strip()), default=0)
            sections[-1][3] = _trim_blank(trivia[:cut])
            sections.append([stripped, _trim_blank(trivia[cut:]), [], []])
            trivia = []
            i += 1
        else:
            m = FMT_KEY_RE.match(line)
            if not m:
                raise FlowError(
                    f"cannot format line {i + 1}: only bare keys are supported"
                )
            delim, depth = _advance(m.group(2), None, 0)
            j = i + 1
            while (delim or depth > 0) and j < len(lines):
                delim, depth = _advance(lines[j], delim, depth)
                j += 1
            entry = (
                m.group(1),
                _trim_blank(trivia),
                _format_entry(lines[i:j], m.group(1), m.group(2)),
            )
            sections[-1][2].append(entry)
            trivia = []
            i = j
    blocks: list[list[str]] = []
    for header, lead, entries, tail in sections:
        order = FMT_ORDER.get(_table_kind(header) or "", ())
        entries = sorted(
            entries, key=lambda e: order.index(e[0]) if e[0] in order else len(order)
        )
        block = lead + ([header] if header else [])
        for _, comments, body in entries:
            block += comments + body
        block += tail
        if block:
            blocks.append(block)
    if _trim_blank(trivia):
        blocks.append(_trim_blank(trivia))
    return "\n\n".join("\n".join(b) for b in blocks) + "\n"


def format_definition(path: Path, check: bool = False) -> bool:
    """Format a definition file in place; return True if it changed (or would, with check).

    The result must parse to the same data as the original, otherwise the file is left untouched.
    """
    path = Path(path)
    data = read_source(path)
    before = parse_toml(path, data)
    old = data.decode("utf-8")
    new = format_text(old)
    try:
        same = tomllib.loads(new) == before
    except tomllib.TOMLDecodeError:
        same = False
    if not same:
        raise FlowError(f"formatting would change the meaning; {path} was not changed")
    if new == old:
        return False
    if not check:
        write_atomic(path, new)
    return True


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------


def _default_cmd(cmd: str | None = None) -> str:
    """The command prefix printed in 'next' hints; copy-pasteable as is.

    $FLOW_CMD wins, then `cmd` (how the caller was started, for example "deskil flow").
    """
    return (
        os.environ.get("FLOW_CMD")
        or cmd
        or f"uv run {shlex.quote(str(Path(sys.argv[0]).absolute()))}"
    )


def _resolve_state_dir(
    arg: Path | None, default_state_dir: Callable[[], Path | None] | None = None
) -> Path:
    if arg is not None:
        return arg.expanduser()
    env = os.environ.get("FLOW_STATE_DIR")
    if env:
        # The shell does not expand "~" inside a quoted or dotenv-style value.
        return Path(env).expanduser()
    if default_state_dir is not None:
        chosen = default_state_dir()
        if chosen is not None:
            return chosen
    return _state_root() / ".flow" / "runs"


def _state_root() -> Path:
    """The git root (so a shifted working directory still finds the runs), or the current directory outside a repository."""
    try:
        top = _toplevel(Path.cwd())
    except (OSError, subprocess.TimeoutExpired):
        top = None
    return Path(top) if top else Path.cwd()


def _build_parser(prog: str = "flow") -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--state-dir",
        type=Path,
        help="directory for run state files (default: $FLOW_STATE_DIR or <git root>/.flow/runs, or ./.flow/runs outside a repository)",
    )
    parser = argparse.ArgumentParser(prog=prog, description="Step-by-step flow runner.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "start", parents=[common], help="start a run and print the first step"
    )
    p.add_argument("definition", type=Path)
    p.add_argument(
        "--ref",
        default=DEFAULT_REF,
        help=f"git ref whose copy of the definition may run its commands (default: {DEFAULT_REF}); "
        "a definition that differs from it is shown only",
    )
    p.add_argument(
        "--arg",
        action="append",
        metavar="KEY=VALUE",
        help="a start argument declared in [args]; may be repeated",
    )

    p = sub.add_parser(
        "next", parents=[common], help="record a result and print the next step"
    )
    p.add_argument("run_id")
    p.add_argument("--result", help="the chosen result label")
    p.add_argument(
        "--approval",
        help="the user's answer; required to leave a gate step, recorded in the run",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="continue even if the definition changed or a subagent session is refused",
    )

    p = sub.add_parser("status", parents=[common], help="show where a run is")
    p.add_argument("run_id")
    p.add_argument(
        "--show",
        action="store_true",
        help="print the current step again as `next` showed it (prompt, notes, "
        "choices, next command) instead of the status; an ended run gives "
        "`Flow complete.`; needs the definition unchanged since the run advanced",
    )

    p = sub.add_parser(
        "note",
        parents=[common],
        help="append a timestamped mark to a running run (e.g. before calling a skill)",
    )
    p.add_argument("run_id")
    p.add_argument("text")

    p = sub.add_parser(
        "stalls",
        parents=[common],
        help="count runs whose last note has no `next` after it, per state and skill",
    )
    p.add_argument("run_ids", nargs="*", metavar="RUN_ID", help="default: every run")
    p.add_argument("--json", action="store_true", help="output JSON")

    p = sub.add_parser(
        "stats",
        parents=[common],
        help="print per-state visits and on_exceed entries of a run",
    )
    p.add_argument("run_id")
    p.add_argument("--json", action="store_true", required=True, help="output JSON")

    p = sub.add_parser(
        "progress",
        parents=[common],
        help="print the states and the position of the runs of a session",
    )
    p.add_argument("--session", required=True, help="Claude Code session id")
    p.add_argument("--json", action="store_true", required=True, help="output JSON")

    p = sub.add_parser(
        "usage",
        parents=[common],
        help="aggregate per-state token usage over runs",
    )
    p.add_argument("run_ids", nargs="+", metavar="RUN_ID")
    p.add_argument(
        "--save", action="store_true", help="write usage.json for computed runs"
    )
    p.add_argument("--json", action="store_true", help="output JSON")

    p = sub.add_parser(
        "timeline",
        parents=[common],
        help="render the per-visit timeline of runs as an HTML page",
    )
    p.add_argument("run_ids", nargs="+", metavar="RUN_ID")
    p.add_argument(
        "-o",
        "--output",
        default="flow-timeline.html",
        metavar="FILE",
        help="HTML file to write; '-' prints the HTML (default: flow-timeline.html)",
    )
    p.add_argument(
        "--open", action="store_true", help="open the written file in a browser"
    )
    p.add_argument("--json", action="store_true", help="output the page data as JSON")

    sub.add_parser(
        "runs",
        parents=[common],
        help="list the runs (id, status, updated, definition); marks runs whose definition changed",
    )

    p = sub.add_parser(
        "gc",
        parents=[common],
        help="delete old and/or ended runs (every given filter must match)",
    )
    p.add_argument(
        "--older-than",
        type=float,
        metavar="DAYS",
        help="runs not updated for more than DAYS days",
    )
    p.add_argument("--done", action="store_true", help="runs that have ended")
    p.add_argument(
        "--corrupt",
        action="store_true",
        help="unreadable run files, e.g. left by a killed start (not combined with the others)",
    )

    p = sub.add_parser("lint", help="check a definition")
    p.add_argument("definition", type=Path)
    p.add_argument(
        "--format",
        choices=LINT_FORMATS,
        default="text",
        help="output format: text (default), json, or github (Actions workflow commands)",
    )

    p = sub.add_parser("dry-run", help="show the steps without creating a run")
    p.add_argument("definition", type=Path)
    p.add_argument("--results", help="comma-separated result labels to walk through")
    p.add_argument(
        "--brief",
        action="store_true",
        help="print only the state ids and the path instead of every step",
    )

    p = sub.add_parser(
        "test", help="check a definition against the scenarios in a TOML file"
    )
    p.add_argument("definition", type=Path)
    p.add_argument("scenario", type=Path)

    p = sub.add_parser(
        "graph",
        parents=[common],
        help="print the state transitions as a Mermaid flowchart",
    )
    p.add_argument("definition", type=Path)
    overlay = p.add_mutually_exclusive_group()
    overlay.add_argument(
        "--usage",
        nargs="+",
        metavar="RUN_ID",
        help="shade the states by the mean token usage of these runs",
    )
    overlay.add_argument(
        "--run",
        metavar="RUN_ID",
        help="colour the current state and the visited states of this run",
    )

    p = sub.add_parser(
        "export",
        help="print the definition as plain skill instructions (the dropped items go to stderr)",
    )
    p.add_argument("definition", type=Path)
    p.add_argument(
        "--lang",
        choices=EXPORT_LANGS,
        default="auto",
        help="wording of the few fixed phrases (default: auto, from the prompts)",
    )

    p = sub.add_parser("rename", help="rename a state and all references to it")
    p.add_argument("definition", type=Path)
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument(
        "--allow-end",
        action="store_true",
        help="allow renaming an end state (the `exits` keys of includers are not updated)",
    )

    p = sub.add_parser(
        "new", help="write a template definition (fails if the file exists)"
    )
    p.add_argument("definition", type=Path)

    p = sub.add_parser(
        "fmt", help="sort the keys and normalise the layout of a definition in place"
    )
    p.add_argument("definition", type=Path)
    p.add_argument(
        "--check",
        action="store_true",
        help="do not write; exit 1 if the file would change",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    prog: str = "flow",
    cmd: str | None = None,
    default_state_dir: Callable[[], Path | None] | None = None,
    overlay: Overlay | None = None,
) -> int:
    """Run the CLI. `prog` names the command in the usage; `cmd` is the prefix of the 'next' hints.

    `default_state_dir` is asked for the state directory when neither `--state-dir` nor
    $FLOW_STATE_DIR is given; None (or a None answer) keeps `<git root>/.flow/runs`.
    `overlay` changes every definition that is read (see `set_overlay`); None means none.
    """
    set_overlay(overlay)
    args = _build_parser(prog).parse_args(argv)
    try:
        if args.command == "lint":
            try:
                issues = lint(args.definition)
            except FlowError as e:
                if args.format == "text":
                    raise
                issues = [Issue("error", "read-error", "(file)", str(e))]
            sys.stdout.write(format_lint(args.definition, issues, args.format))
            return 1 if any(i.level == "error" for i in issues) else 0
        if args.command == "test":
            report, ok = run_scenarios(args.definition, args.scenario)
            sys.stdout.write(report)
            return 0 if ok else 1
        if args.command == "graph":
            agg = None
            if args.usage:
                sd = _resolve_state_dir(args.state_dir, default_state_dir)
                agg = usage.aggregate([load_run_usage(rid, sd) for rid in args.usage])
                extra = sorted(
                    set(agg["states"]) - set(load_definition(args.definition).states)
                )
                if extra:
                    print(
                        f"warning: usage has states that are not in {args.definition}: "
                        + ", ".join(extra),
                        file=sys.stderr,
                    )
            position = None
            if args.run is not None:
                run = load_run(
                    _resolve_state_dir(args.state_dir, default_state_dir), args.run
                )
                for warning in _run_warnings(args.definition, run):
                    print(f"warning: {warning}", file=sys.stderr)
                position = (run.current, set(run.visits))
            sys.stdout.write(graph_mermaid(args.definition, agg, position))
            return 0
        if args.command == "export":
            body, dropped = export_skill(args.definition, args.lang)
            sys.stdout.write(body)
            if dropped:
                print("dropped information:", file=sys.stderr)
                for line in dropped:
                    print(f"- {line}", file=sys.stderr)
            return 0
        if args.command == "rename":
            rename_state(args.definition, args.old, args.new, args.allow_end)
            print(f"renamed {args.old} -> {args.new}")
            return 0
        if args.command == "new":
            new_definition(args.definition)
            print(f"created {args.definition}")
            return 0
        if args.command == "fmt":
            changed = format_definition(args.definition, args.check)
            if args.check:
                if changed:
                    print(f"would reformat {args.definition}")
                return 1 if changed else 0
            print(f"{'formatted' if changed else 'unchanged'} {args.definition}")
            return 0
        if args.command == "dry-run":
            results = None
            if args.results is not None:
                results = [r.strip() for r in args.results.split(",") if r.strip()]
            sys.stdout.write(
                dry_run(args.definition, results, _default_cmd(cmd), args.brief)
            )
            return 0
        state_dir = _resolve_state_dir(args.state_dir, default_state_dir)
        if args.command == "start":
            out = start_run(
                args.definition,
                state_dir,
                _default_cmd(cmd),
                args.ref,
                parse_args(args.arg),
            )
        elif args.command == "next":
            out = next_step(
                args.run_id,
                args.result,
                state_dir,
                _default_cmd(cmd),
                args.force,
                args.approval,
            )
        elif args.command == "note":
            out = add_note(args.run_id, args.text, state_dir)
        elif args.command == "stalls":
            out = stalls_text(args.run_ids, state_dir, args.json)
        elif args.command == "stats":
            out = stats_json(args.run_id, state_dir)
        elif args.command == "progress":
            data = progress_data(args.session, state_dir)
            out = json.dumps(data, ensure_ascii=False) + "\n"
        elif args.command == "usage":
            out = usage_text(args.run_ids, state_dir, args.save, args.json)
        elif args.command == "timeline":
            out = timeline_text(
                args.run_ids, state_dir, args.output, args.open, args.json
            )
        elif args.command == "runs":
            out = runs_text(state_dir)
        elif args.command == "gc":
            out = gc_runs(state_dir, args.older_than, args.done, args.corrupt)
        elif args.show:
            out = show_step(args.run_id, state_dir, _default_cmd(cmd))
        else:
            out = status_text(args.run_id, state_dir)
        sys.stdout.write(out)
        return 0
    except FlowError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
