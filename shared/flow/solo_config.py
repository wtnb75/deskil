"""solo_config: locate and read .solo/config.toml."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

import solo_skills

CONFIG_PATH = Path(".solo") / "config.toml"
COMMAND_NAMES = ("build", "test", "lint")

LOOP_DEFAULTS: dict[str, object] = {
    "max_items": 10,
    "max_open_prs": 3,
    "parallel": 1,
    "max_consecutive_failures": 3,
    "min_remaining_5h": 20,
    "min_remaining_weekly": 20,
    "merge_method": "squash",
    # "auto": merge when every condition holds; "never": check the conditions, leave the pull
    # request open and hand it to a person.
    "merge": "auto",
    # Let `loop start merge=auto` merge in one run although `merge` is "never".
    "allow_merge_override": False,
    "update_wiki": False,
    "state_dir": "",
    "ci_appear_timeout": 120,  # seconds to wait for the first CI check to be registered
    "ci_timeout": 1800,  # seconds to wait for the CI checks to finish
    "local_check_timeout": 1800,  # seconds each build / test / lint command may run before merge
    "git_timeout": 120,  # seconds a git / gh call may run (network git commands: 5 times that)
    # The loop runs an independent review of an item's change that has at least this many
    # changed lines (or that the security signals flag).
    "review_min_lines": 200,
    # "auto": wait for the required checks, or, when there are none, for all checks if a
    # pull_request workflow exists; "always": the same, but without required checks wait for
    # all checks even without such a workflow; "never": do not wait for CI.
    "require_ci": "auto",
    # A pull request that edits .github/workflows is refused unless the owner allows it.
    "allow_workflow_changes": False,
}

# The numeric thresholds and limits that `loop start` can override for one run (besides them,
# only `merge`), with the inclusive range each one accepts (in the config file and as an override).
LOOP_INT_RANGES: dict[str, tuple[int, int]] = {
    "max_items": (1, 100),
    "max_open_prs": (1, 100),
    "parallel": (1, 100),
    "max_consecutive_failures": (1, 100),
    "min_remaining_5h": (0, 100),
    "min_remaining_weekly": (0, 100),
    "ci_appear_timeout": (0, 604800),
    "ci_timeout": (0, 604800),
    "local_check_timeout": (1, 604800),
    "git_timeout": (1, 3600),
    "review_min_lines": (0, 1000000),
}

REQUIRE_CI_VALUES = ("auto", "always", "never")
MERGE_VALUES = ("auto", "never")
# `gh pr merge --<method>`; any other word (`admin`) would change what the merge does.
MERGE_METHOD_VALUES = ("squash", "merge", "rebase")

# section -> allowed keys

KNOWN_KEYS: dict[str, set[str]] = {
    "project": {"id_prefix", "backlog_dir", "default_parallel"},
    "docs": {"language"},
    "env": {"image", "prefix"},
    "commands": set(COMMAND_NAMES),
    "loop": set(LOOP_DEFAULTS) | {"max_cost_usd"},
    "wiki": {"remote"},
    "security": {"sensitive_paths", "protected_paths", "patterns"},
    "skills": set(),  # skill names: checked by solo_skills
    "modules": set(),  # module names: checked by _module_problems
    "categories": {"names"},
}

# The categories an item may have when `[categories] names` is not declared.
DEFAULT_CATEGORIES = (
    "security",
    "performance",
    "feature",
    "bugfix",
    "refactor",
    "docs",
)
CATEGORY_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

MODULE_COMMAND_NAMES = ("test", "lint")
MODULE_KEYS = {"path", "sensitive_paths", *MODULE_COMMAND_NAMES}
MODULE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


# `description` of every table and key in the schema below, by dotted path (`*`: a free name).
SCHEMA_DESCRIPTIONS = {
    "project": "Where the backlog is and how its items are numbered.",
    "project.id_prefix": "Prefix of the item ids, upper-case letters.",
    "project.backlog_dir": "Directory of the item files, relative to the project root.",
    "project.default_parallel": "Mark new items with `parallel = true`; refine then "
    "leaves the mark on unless there is a concrete reason not to.",
    "docs": "The project's documents.",
    "docs.language": "Language the documents and the item templates are written in.",
    "env": "Where build / test / lint run. Set `image` or `prefix`, not both.",
    "env.image": "Container image the commands run in.",
    "env.prefix": "Words put in front of every command.",
    "commands": "The project's commands: a shell command, or a table with its own image.",
    "commands.build": "Command that builds the project.",
    "commands.test": "Command that runs the tests.",
    "commands.lint": "Command that runs the linters.",
    "commands.*.run": "Shell command.",
    "commands.*.image": "Container image for this command.",
    "loop": "Limits and behaviour of the unattended loop and of `merge`.",
    "loop.max_items": "Items one run of the loop implements at most.",
    "loop.max_open_prs": "Stop when this many implementation pull requests are open.",
    "loop.parallel": "The most items implemented at the same time (items marked parallel, with disjoint modules).",
    "loop.max_consecutive_failures": "Stop after this many failures in a row.",
    "loop.min_remaining_5h": "Stop below this remaining share (%) of the 5 hour limit.",
    "loop.min_remaining_weekly": "Stop below this remaining share (%) of the weekly limit.",
    "loop.merge_method": "How pull requests are merged (squash, merge, rebase).",
    "loop.merge": '"auto": merge when every condition holds; "never": check the conditions '
    "and leave the pull request to a person.",
    "loop.allow_merge_override": "Let `loop start merge=auto` merge the pull requests of "
    'one run although `merge` is "never" (read from the default branch of origin).',
    "loop.update_wiki": "Update the wiki when the loop ends.",
    "loop.state_dir": "Directory of the run records (empty: the default place).",
    "loop.ci_appear_timeout": "Seconds to wait for the first CI check to be registered.",
    "loop.ci_timeout": "Seconds to wait for the CI checks to finish.",
    "loop.local_check_timeout": "Seconds each build / test / lint command may run before merge.",
    "loop.git_timeout": "Seconds a git / gh call may run (network git commands: 5 times that).",
    "loop.review_min_lines": "Changed lines from which the loop runs an independent review.",
    "loop.require_ci": '"auto": wait for the required checks, or, when there are none, for '
    'all checks if a pull_request workflow exists; "always": the same, but without required '
    'checks wait for all checks even without such a workflow; "never": do not wait for CI.',
    "loop.allow_workflow_changes": "Let `merge` accept a pull request that edits "
    ".github/workflows.",
    "loop.max_cost_usd": "Cost limit of a run, an estimate in USD (unset: no limit).",
    "wiki": "The project's wiki.",
    "wiki.remote": "Git address of the wiki, when it is not the origin's with .wiki.git.",
    "security": "What counts as security relevant.",
    "security.sensitive_paths": "Globs of the paths whose changes are security reviewed.",
    "security.protected_paths": "Path prefixes (not globs) that `merge` refuses to change "
    "and `publish --include` refuses to carry.",
    "security.patterns": "Patterns added to the built-in ones, per language.",
    "security.patterns.*.extensions": "File extensions of the language, such as `.java`.",
    "security.patterns.*.strong": "Regexes of lines that need a security review.",
    "security.patterns.*.weak": "Regexes of weaker signals: alone they start a "
    "security review only in loop mode.",
    "skills": "Overrides of the solo skills: `[skills.<skill>.<state>]`.",
    "skills.*.*.prompt_append": "Text added to the prompt of the state.",
    "skills.*.*.prompt": "Text that replaces the prompt of the state.",
    "skills.*.*.prompt_base_sha256": "SHA-256 of the prompt that `prompt` replaces.",
    "skills.*.*.max_visits": "Visit limit of the state (only a state that has one).",
    "modules": "Directories with their own test / lint: `[modules.<name>]`.",
    "modules.*.path": "Directory of the module, relative to the project root.",
    "modules.*.test": "Command that runs the tests of the module, in its path.",
    "modules.*.lint": "Command that runs the linters of the module, in its path.",
    "modules.*.sensitive_paths": "Sensitive path globs, relative to `path`.",
    "categories": "The categories of the items.",
    "categories.names": "Names an item's `category` may have.",
}


def _described(path: str, schema: dict) -> dict:
    return {"description": SCHEMA_DESCRIPTIONS[path], **schema}


def _table(properties: dict, **extra: object) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        **extra,
        "properties": properties,
    }


def _anchored(pattern: re.Pattern[str]) -> str:
    """A `pattern` of JSON Schema for a regex that the checker uses with `fullmatch`."""
    return f"^{pattern.pattern}$"


def _string_list() -> dict:
    return {"type": "array", "items": {"type": "string"}}


def _command_schema() -> dict:
    return {
        "oneOf": [
            {"type": "string"},
            _table(
                {
                    "run": _described("commands.*.run", {"type": "string"}),
                    "image": _described("commands.*.image", {"type": "string"}),
                },
                required=["run"],
            ),
        ]
    }


def _loop_key_schema(key: str, default: object) -> dict:
    # `bool` is matched by its exact type: it is a subclass of `int`.
    kind = {bool: "boolean", int: "integer", str: "string"}[type(default)]
    out: dict = {"type": kind, "default": default}
    if key in LOOP_INT_RANGES:
        out["minimum"], out["maximum"] = LOOP_INT_RANGES[key]
    enums = {
        "require_ci": REQUIRE_CI_VALUES,
        "merge": MERGE_VALUES,
        "merge_method": MERGE_METHOD_VALUES,
    }
    if key in enums:
        out["enum"] = list(enums[key])
    return out


def _key_schemas() -> dict[str, dict[str, dict]]:
    """section -> key -> schema, for the sections whose keys are fixed."""
    import solo_security  # late: solo_security imports this module

    pattern_lists = {key: _string_list() for key in sorted(solo_security.PATTERN_KEYS)}
    pattern_lists["extensions"] = {
        "type": "array",
        "items": {"type": "string", "pattern": r"^\.[A-Za-z0-9_+-]+$"},
    }
    patterns = {
        "type": "object",
        # Any language name: one that is not built in only needs `extensions`.
        "propertyNames": {"pattern": "^.+$"},
        "additionalProperties": _table(
            {
                key: _described(f"security.patterns.*.{key}", value)
                for key, value in pattern_lists.items()
            }
        ),
    }
    loop = {key: _loop_key_schema(key, value) for key, value in LOOP_DEFAULTS.items()}
    loop["max_cost_usd"] = {"type": "number", "exclusiveMinimum": 0}
    return {
        "project": {
            "id_prefix": {"type": "string", "pattern": "^[A-Z]+$", "default": "B"},
            "backlog_dir": {"type": "string", "default": "docs/backlog"},
            "default_parallel": {"type": "boolean", "default": False},
        },
        "docs": {"language": {"type": "string", "default": "ja"}},
        "env": {"image": {"type": "string"}, "prefix": _string_list()},
        "commands": {name: _command_schema() for name in COMMAND_NAMES},
        "loop": loop,
        "wiki": {"remote": {"type": "string", "pattern": "^([^-]|$)"}},
        "security": {
            "sensitive_paths": _string_list(),
            "protected_paths": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[^*]*$"},
            },
            "patterns": patterns,
        },
        "categories": {
            "names": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "string", "pattern": _anchored(CATEGORY_NAME_RE)},
                "default": list(DEFAULT_CATEGORIES),
            }
        },
    }


def _skills_schema() -> dict:
    keys = {
        "prompt_append": {"type": "string", "pattern": r"\S"},
        "prompt": {"type": "string", "pattern": r"\S"},
        "prompt_base_sha256": {
            "type": "string",
            "pattern": _anchored(solo_skills.SHA256_RE),
        },
        "max_visits": {
            "type": "integer",
            "minimum": solo_skills.MAX_VISITS_RANGE[0],
            "maximum": solo_skills.MAX_VISITS_RANGE[1],
        },
    }
    state = _table(
        {
            key: _described(f"skills.*.*.{key}", keys[key])
            for key in solo_skills.OVERRIDE_KEYS
        }
    )
    # The names are free here: `deskil solo lint` checks that the skill and the state exist.
    return {
        "type": "object",
        "additionalProperties": {"type": "object", "additionalProperties": state},
    }


def _modules_schema() -> dict:
    keys = {
        "path": {"type": "string"},
        "sensitive_paths": _string_list(),
        **{name: _command_schema() for name in MODULE_COMMAND_NAMES},
    }
    module = _table(
        {key: _described(f"modules.*.{key}", keys[key]) for key in sorted(MODULE_KEYS)},
        required=["path"],
    )
    return {
        "type": "object",
        "propertyNames": {"pattern": _anchored(MODULE_NAME_RE)},
        "additionalProperties": module,
    }


def config_schema() -> dict:
    """The JSON Schema (draft-07) of the config file, built from the constants of the checker.

    It covers the structure, types, ranges and allowed values. What needs more than that (paths
    inside the project, valid regexes, skills and states that exist, ...) is left to `lint`.
    Sets are sorted, so that the output is the same in every process.
    """
    fixed = _key_schemas()
    free = {"skills": _skills_schema, "modules": _modules_schema}
    sections = {}
    for section, keys in KNOWN_KEYS.items():
        if section in free:
            sections[section] = _described(section, free[section]())
            continue
        order = list(LOOP_DEFAULTS) if section == "loop" else []
        order += sorted(keys - set(order))
        sections[section] = _described(
            section,
            _table(
                {
                    key: _described(f"{section}.{key}", fixed[section][key])
                    for key in order
                }
            ),
        )
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "title": "deskil solo configuration (.solo/config.toml)",
        "description": "Structure of .solo/config.toml. Checks that a schema cannot express "
        "are done by `deskil solo lint`.",
        **_table(sections),
    }


_git_timeout: int = 120


def current_git_timeout() -> int:
    """`[loop] git_timeout` of the config loaded last (the default before any is loaded)."""
    return _git_timeout


def remember_git_timeout(loop: dict[str, object]) -> None:
    global _git_timeout
    value = loop.get("git_timeout")
    low, high = LOOP_INT_RANGES["git_timeout"]
    if type(value) is int and low <= value <= high:
        _git_timeout = value


class SoloError(Exception):
    """A user-facing error. The CLI prints it as `solo: <message>` without a traceback."""


@dataclass
class Command:
    run: str
    image: str | None = None


@dataclass
class Module:
    """A `[modules.<name>]` table: a directory with its own test / lint and sensitive paths."""

    path: str  # relative to the project root, with `/`
    commands: dict[str, Command] = field(default_factory=dict)
    sensitive_paths: list[str] = field(default_factory=list)  # relative to `path`


def module_globs(mod: Module) -> list[str]:
    """The `sensitive_paths` of a module, relative to the project instead of to its `path`."""
    globs = (g.strip().removeprefix("./") for g in mod.sensitive_paths)
    return [g if mod.path == "." else f"{mod.path}/{g}" for g in globs]


@dataclass
class Config:
    root: Path
    id_prefix: str = "B"
    backlog_dir: Path = Path("docs/backlog")
    language: str = "ja"
    default_parallel: bool = False
    image: str | None = None
    prefix: list[str] | None = None
    commands: dict[str, Command] = field(default_factory=dict)
    loop: dict[str, object] = field(default_factory=dict)
    wiki_remote: str = ""
    sensitive_paths: list[str] = field(default_factory=list)
    # prefixes that `merge` and `publish --include` refuse
    protected_paths: list[str] = field(default_factory=list)
    security_patterns: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    skills: dict[str, dict[str, dict]] = field(default_factory=dict)
    modules: dict[str, Module] = field(default_factory=dict)
    categories: list[str] = field(default_factory=lambda: list(DEFAULT_CATEGORIES))


def find_root(start: Path) -> Path:
    """The nearest directory at or above `start` that holds `.solo/config.toml`."""
    start = start.resolve()
    for d in (start, *start.parents):
        if (d / CONFIG_PATH).is_file():
            return d
    raise SoloError("not initialized: run the init skill (no .solo/config.toml found)")


def _parse(text: str) -> tuple[dict, list[str]]:
    try:
        return tomllib.loads(text), []
    except tomllib.TOMLDecodeError as exc:
        return {}, [f"cannot read {CONFIG_PATH}: {exc}"]


def _read(root: Path) -> tuple[dict, list[str]]:
    try:
        text = (root / CONFIG_PATH).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {}, [f"cannot read {CONFIG_PATH}: {exc}"]
    return _parse(text)


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _problems(raw: dict) -> list[str]:
    out: list[str] = []
    for section, table in raw.items():
        if section not in KNOWN_KEYS:
            out.append(f"unknown section: [{section}]")
            continue
        if not isinstance(table, dict):
            out.append(f"{section} must be a table")
            continue
        if section == "skills":
            out.extend(solo_skills.shape_problems(table))
            continue
        if section == "modules":
            out.extend(_module_problems(table))
            continue
        for key in table:
            if key not in KNOWN_KEYS[section]:
                out.append(f"unknown key: {section}.{key}")
    categories = raw.get("categories", {})
    if isinstance(categories, dict) and "names" in categories:
        out.extend(_category_problems(categories["names"]))
    project = raw.get("project", {})
    if isinstance(project, dict):
        prefix = project.get("id_prefix", "B")
        if not isinstance(prefix, str) or not re.fullmatch(r"[A-Z]+", prefix):
            out.append("project.id_prefix must be upper-case letters")
        if "backlog_dir" in project:
            backlog = project["backlog_dir"]
            if not isinstance(backlog, str):
                out.append("project.backlog_dir must be a string")
            elif why := _relative_dir_problem(backlog):
                out.append(f"project.backlog_dir {why}")
        if not isinstance(project.get("default_parallel", False), bool):
            out.append("project.default_parallel must be true or false")
    wiki = raw.get("wiki", {})
    if isinstance(wiki, dict) and not isinstance(wiki.get("remote", ""), str):
        out.append("wiki.remote must be a string")
    elif isinstance(wiki, dict) and wiki.get("remote", "").startswith("-"):
        out.append("wiki.remote must not start with '-'")
    security = raw.get("security", {})
    for key in ("sensitive_paths", "protected_paths"):
        if (
            isinstance(security, dict)
            and key in security
            and not _is_str_list(security[key])
        ):
            out.append(f"security.{key} must be a list of strings")
    protected = security.get("protected_paths") if isinstance(security, dict) else None
    if _is_str_list(protected):
        # A prefix with `*` matches nothing, so the protection would be silently off.
        out.extend(
            f"security.protected_paths: {p!r} is a path prefix, globs are not supported"
            for p in protected
            if "*" in p
        )
    if isinstance(security, dict) and "patterns" in security:
        import solo_security  # late: solo_security imports this module

        out.extend(solo_security.pattern_problems(security["patterns"]))
    docs = raw.get("docs", {})
    if isinstance(docs, dict) and not isinstance(docs.get("language", ""), str):
        out.append("docs.language must be a string")
    env = raw.get("env", {})
    if isinstance(env, dict):
        if "image" in env and not isinstance(env["image"], str):
            out.append("env.image must be a string")
        if "prefix" in env and not _is_str_list(env["prefix"]):
            out.append("env.prefix must be a list of strings")
        if "image" in env and "prefix" in env:
            out.append("env.image and env.prefix cannot both be set")
    commands = raw.get("commands", {})
    if isinstance(commands, dict):
        for name, value in commands.items():
            if name in COMMAND_NAMES and not _command_ok(value):
                out.append(f"commands.{name} must be {_COMMAND_SHAPE}")
    loop = raw.get("loop", {})
    if isinstance(loop, dict):
        for key, default in LOOP_DEFAULTS.items():
            if key in loop and type(loop[key]) is not type(default):
                out.append(f"loop.{key} must be {type(default).__name__}")
        mode = loop.get("require_ci")
        if type(mode) is str and mode not in REQUIRE_CI_VALUES:
            out.append(f"loop.require_ci must be one of {', '.join(REQUIRE_CI_VALUES)}")
        merge = loop.get("merge")
        if type(merge) is str and merge not in MERGE_VALUES:
            out.append(f"loop.merge must be one of {', '.join(MERGE_VALUES)}")
        method = loop.get("merge_method")
        if type(method) is str and method not in MERGE_METHOD_VALUES:
            out.append(
                f"loop.merge_method must be one of {', '.join(MERGE_METHOD_VALUES)}"
            )
        # An estimate in USD, not in LOOP_DEFAULTS: unset means no cost limit.
        cost = loop.get("max_cost_usd")
        if "max_cost_usd" in loop and (type(cost) not in (int, float) or not cost > 0):
            out.append("loop.max_cost_usd must be a number greater than 0")
        for key in LOOP_INT_RANGES:
            problem = loop_range_problem(key, loop.get(key))
            if problem:
                out.append(f"loop.{problem}")
    return out


_COMMAND_SHAPE = 'a string or { run = "...", image = "..." }'


def _command_ok(value: object) -> bool:
    if isinstance(value, str):
        return True
    return (
        isinstance(value, dict)
        and isinstance(value.get("run"), str)
        and set(value) <= {"run", "image"}
        and isinstance(value.get("image", ""), str)
    )


def _relative_dir_problem(value: str) -> str | None:
    """Why `value` is not a directory inside the project (relative, no `..`), or None."""
    parts = value.replace("\\", "/").split("/")
    if (
        not value.strip()
        or value.startswith(("/", "-"))
        or re.match(r"[A-Za-z]:", value)
    ):
        return "must be a relative path inside the project"
    if ".." in parts:
        return "must not contain '..'"
    return None


def _module_problems(table: dict) -> list[str]:
    out: list[str] = []
    for name, mod in table.items():
        label = f"modules.{name}"
        if not MODULE_NAME_RE.fullmatch(name):
            out.append(f"{label}: the name must match {MODULE_NAME_RE.pattern}")
        if not isinstance(mod, dict):
            out.append(f"{label} must be a table")
            continue
        for key in mod:
            if key not in MODULE_KEYS:
                out.append(f"unknown key: {label}.{key}")
        path = mod.get("path")
        if not isinstance(path, str):
            out.append(f"{label}.path is required and must be a string")
        else:
            why = _relative_dir_problem(path)
            if why:
                out.append(f"{label}.path {why}")
        for key in MODULE_COMMAND_NAMES:
            if key in mod and not _command_ok(mod[key]):
                out.append(f"{label}.{key} must be {_COMMAND_SHAPE}")
        sens = mod.get("sensitive_paths", [])
        if not _is_str_list(sens):
            out.append(f"{label}.sensitive_paths must be a list of strings")
    return out


def _category_problems(names: object) -> list[str]:
    if not _is_str_list(names) or not names:
        return ["categories.names must be a non-empty list of strings"]
    out = [
        f"categories.names: {n!r} must match {CATEGORY_NAME_RE.pattern}"
        for n in names
        if not CATEGORY_NAME_RE.fullmatch(n)
    ]
    if len(set(names)) != len(names):
        out.append("categories.names must not repeat a name")
    return out


def loop_range_problem(key: str, value: object) -> str | None:
    """`<key> must be between <lo> and <hi>` when an int value is out of its range."""
    bounds = LOOP_INT_RANGES.get(key)
    if bounds is None or type(value) is not int:
        return None
    if bounds[0] <= value <= bounds[1]:
        return None
    return f"{key} must be between {bounds[0]} and {bounds[1]}"


def parse_loop_overrides(pairs: list[str]) -> dict[str, int]:
    """`key=value` words to a dict of overrides for `[loop]`; raise SoloError on any bad word.

    Only the numeric thresholds and limits are taken here (`loop start` takes `merge` out
    before): the keys that matter for safety (`require_ci`, `allow_workflow_changes`,
    `merge_method`, ...) are set in the config file only.
    """
    out: dict[str, int] = {}
    for pair in pairs:
        key, sep, text = pair.partition("=")
        key, text = key.strip(), text.strip()
        if not sep or not key:
            raise SoloError(f"an override must be key=value (got {pair!r})")
        if key not in LOOP_INT_RANGES:
            if key in LOOP_DEFAULTS:
                raise SoloError(
                    f"loop.{key} cannot be overridden (set it in {CONFIG_PATH})"
                )
            raise SoloError(f"unknown loop key: {key}")
        if key in out:
            raise SoloError(f"loop.{key} is given twice")
        if not re.fullmatch(r"[0-9]+", text):
            raise SoloError(f"loop.{key} must be an integer (got {text!r})")
        value = int(text)
        problem = loop_range_problem(key, value)
        if problem:
            raise SoloError(f"loop.{problem} (it is {value})")
        out[key] = value
    return out


def with_loop_overrides(cfg: Config, overrides: dict[str, int]) -> Config:
    """A copy of the config whose `[loop]` values are replaced by the overrides of a run.

    Only the numeric keys are applied: the record of a run is a file that can be edited, and it
    must not be able to set `merge` or any other key that guards a merge.
    """
    numbers = {k: v for k, v in overrides.items() if k in LOOP_INT_RANGES}
    if not numbers:
        return cfg
    merged = {**cfg.loop, **numbers}
    remember_git_timeout(merged)
    return replace(cfg, loop=merged)


def read_skills(root: Path) -> dict:
    """The raw `[skills]` table of the config at `root`; {} when it is missing or unreadable.

    The shape is not checked here: `solo_skills.overlay` and `config_problems` do that.
    """
    raw, problems = _read(root)
    table = raw.get("skills") if not problems else None
    return table if isinstance(table, dict) else {}


def config_problems(root: Path) -> list[str]:
    raw, problems = _read(root)
    return problems or _problems(raw)


def _strip_dot_slash(path: str) -> str:
    """`path` without its leading `./`; git names no path with it, so it would protect nothing."""
    while path.startswith("./") and path != "./":
        path = path[2:]
    return path


def load_config(root: Path) -> Config:
    return _build(root, *_read(root))


def load_config_text(root: Path, text: str) -> Config:
    """The config written in `text` (for example a file of another revision), for the project at `root`."""
    return _build(root, *_parse(text))


def _build(root: Path, raw: dict, problems: list[str]) -> Config:
    problems = problems or _problems(raw)
    if problems:
        raise SoloError("; ".join(problems))
    project = raw.get("project", {})
    env = raw.get("env", {})
    commands = {
        name: _command(value) for name, value in raw.get("commands", {}).items()
    }
    loop = {**LOOP_DEFAULTS, **raw.get("loop", {})}
    remember_git_timeout(loop)
    return Config(
        root=root,
        id_prefix=project.get("id_prefix", "B"),
        backlog_dir=root / project.get("backlog_dir", "docs/backlog"),
        language=raw.get("docs", {}).get("language", "ja"),
        default_parallel=project.get("default_parallel", False),
        image=env.get("image"),
        prefix=env.get("prefix"),
        commands=commands,
        loop=loop,
        wiki_remote=raw.get("wiki", {}).get("remote", ""),
        sensitive_paths=list(raw.get("security", {}).get("sensitive_paths", [])),
        protected_paths=[
            _strip_dot_slash(p)
            for p in raw.get("security", {}).get("protected_paths", [])
        ],
        security_patterns=dict(raw.get("security", {}).get("patterns", {})),
        skills=dict(raw.get("skills", {})),
        modules=_build_modules(raw.get("modules", {})),
        categories=list(raw.get("categories", {}).get("names", DEFAULT_CATEGORIES)),
    )


def _command(value: str | dict) -> Command:
    if isinstance(value, str):
        return Command(value, None)
    return Command(value["run"], value.get("image"))


def _build_modules(table: dict) -> dict[str, Module]:
    return {
        name: Module(
            path=mod["path"].replace("\\", "/").strip("/") or ".",
            commands={k: _command(mod[k]) for k in MODULE_COMMAND_NAMES if k in mod},
            sensitive_paths=list(mod.get("sensitive_paths", [])),
        )
        for name, mod in table.items()
    }


def build_argv(cfg: Config, name: str, module: str | None = None) -> list[str] | None:
    """The argv that runs build / test / lint as configured, or None when it is not set.

    With `module`, the command of `[modules.<module>]`; the caller runs it in `module_cwd`.
    """
    mod = cfg.modules.get(module) if module else None
    cmd = (mod.commands if mod else cfg.commands).get(name)
    if cmd is None:
        return None
    image = cmd.image or cfg.image
    if image:
        workdir = "/work" if mod is None else f"/work/{mod.path}"
        return [
            "docker", "run", "--rm", "-v", f"{cfg.root}:/work", "-w", workdir,
            image, "sh", "-c", cmd.run,
        ]  # fmt: skip
    if cfg.prefix:
        return [*cfg.prefix, "sh", "-c", cmd.run]
    return ["sh", "-c", cmd.run]


def module_cwd(cfg: Config, module: str | None = None) -> Path:
    """The directory a command runs in: the project root, or the path of the module."""
    mod = cfg.modules.get(module) if module else None
    return cfg.root if mod is None else cfg.root / mod.path


def check_runs(
    cfg: Config, name: str, modules: list[str]
) -> list[tuple[list[str], Path]]:
    """Every `(argv, cwd)` that `name` (test / lint) needs for an item of the given modules.

    A module that declares the command runs it in its own path. A module without one, and an
    item without modules, use the top-level `[commands]` (once, in the project root).
    """
    runs: list[tuple[list[str], Path]] = []
    fallback = False
    for mod in dict.fromkeys(modules):
        argv = build_argv(cfg, name, mod) if mod in cfg.modules else None
        if argv is None:
            fallback = True
        else:
            runs.append((argv, module_cwd(cfg, mod)))
    if fallback or not modules:
        argv = build_argv(cfg, name)
        if argv is not None:
            runs.insert(0, (argv, cfg.root))
    return runs


CACHE_DIR = Path(".solo") / "cache"


SECRET_RES = [
    re.compile(p)
    for p in (
        r"gh[pousr]_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"AKIA[0-9A-Z]{16}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"xox[abprs]-[A-Za-z0-9-]{10,}",
        r"://[^/\s:@]+:[^/\s@]+@",  # credentials in a URL
    )
]


def has_secret(text: str) -> bool:
    """Whether the text looks like it holds a token, a private key or a URL with a password."""
    return any(rx.search(text) for rx in SECRET_RES)


def read_cache_text(
    cfg: Config, path: Path, what: str, limit: int, *, refuse_secret: bool = True
) -> str:
    """Text for the CLI from a file directly in `.solo/cache/` of the project, and nowhere else.

    The AI names the file; so that a file it names cannot be one that holds secrets (the text
    ends up in a pull request, a commit message, a wiki or a record), the path must resolve to a
    file directly inside the cache directory (not in a subdirectory such as the wiki clone with
    its `.git/config`), neither the file nor the cache directory may be a symlink, and the text
    must not look like a secret. A caller that passes `refuse_secret=False` has to withhold
    the secret itself before the text goes anywhere.
    """
    root = cfg.root.resolve()
    for part in (root / ".solo", root / CACHE_DIR):
        if part.is_symlink():
            raise SoloError(
                f"refusing to read through a symlink: {part.relative_to(root)}"
            )
    given = Path(path)
    absolute = given if given.is_absolute() else Path.cwd() / given
    if absolute.is_symlink():
        raise SoloError(f"refusing to read a symlink: {given}")
    cache = (root / CACHE_DIR).resolve()
    resolved = absolute.resolve()
    try:
        resolved.relative_to(cache)
    except ValueError:
        raise SoloError(
            f"the {what} file must be inside .solo/cache/ of the project (write it there): {given}"
        ) from None
    if resolved.parent != cache:
        raise SoloError(
            f"the {what} file must sit directly in .solo/cache/ (not in a subdirectory): {given}"
        )
    try:
        text = resolved.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SoloError(f"cannot read the {what} file: {exc}") from exc
    if not text.strip():
        raise SoloError(f"the {what} file is empty")
    if len(text) > limit:
        raise SoloError(
            f"the {what} file is too long ({len(text)} > {limit} characters)"
        )
    if refuse_secret and has_secret(text):
        raise SoloError(
            f"the {what} file looks like it holds a secret (a token, a private key or a password in a URL)"
        )
    return text
