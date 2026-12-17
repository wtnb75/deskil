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
    "max_consecutive_failures": 3,
    "min_remaining_5h": 20,
    "min_remaining_weekly": 20,
    "merge_method": "squash",
    # "auto": merge when every condition holds; "never": check the conditions, leave the pull
    # request open and hand it to a person.
    "merge": "auto",
    "update_wiki": False,
    "state_dir": "",
    "ci_appear_timeout": 120,  # seconds to wait for the first CI check to be registered
    "ci_timeout": 1800,  # seconds to wait for the CI checks to finish
    "local_check_timeout": 1800,  # seconds each build / test / lint command may run before merge
    "git_timeout": 120,  # seconds a git / gh call may run (network git commands: 5 times that)
    # The loop runs an independent review of an item's change that has at least this many
    # changed lines (or that the security signals flag).
    "review_min_lines": 200,
    # "auto": wait when the pull request has required checks (or a pull_request workflow
    # exists); "always": wait for the checks even then; "never": do not wait for CI.
    "require_ci": "auto",
    # A pull request that edits .github/workflows is refused unless the owner allows it.
    "allow_workflow_changes": False,
}

# The numeric thresholds and limits: the only `[loop]` keys that `loop start` can override
# for one run, with the inclusive range each one accepts (in the config file and as an override).
LOOP_INT_RANGES: dict[str, tuple[int, int]] = {
    "max_items": (1, 100),
    "max_open_prs": (1, 100),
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

# section -> allowed keys

KNOWN_KEYS: dict[str, set[str]] = {
    "project": {"id_prefix", "backlog_dir"},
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


_git_timeout: int = 120


def current_git_timeout() -> int:
    """`[loop] git_timeout` of the config loaded last (the default before any is loaded)."""
    return _git_timeout


def _remember_git_timeout(loop: dict[str, object]) -> None:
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


@dataclass
class Config:
    root: Path
    id_prefix: str = "B"
    backlog_dir: Path = Path("docs/backlog")
    language: str = "ja"
    image: str | None = None
    prefix: list[str] | None = None
    commands: dict[str, Command] = field(default_factory=dict)
    loop: dict[str, object] = field(default_factory=dict)
    wiki_remote: str = ""
    sensitive_paths: list[str] = field(default_factory=list)
    protected_paths: list[str] = field(default_factory=list)  # prefixes for `merge`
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
        if not isinstance(project.get("backlog_dir", ""), str):
            out.append("project.backlog_dir must be a string")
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

    Only the numeric thresholds and limits can be overridden: the keys that matter for safety
    (`require_ci`, `allow_workflow_changes`, `merge_method`, ...) are set in the config file only.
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
    """A copy of the config whose `[loop]` values are replaced by the overrides of a run."""
    if not overrides:
        return cfg
    merged = {**cfg.loop, **overrides}
    _remember_git_timeout(merged)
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
    _remember_git_timeout(loop)
    return Config(
        root=root,
        id_prefix=project.get("id_prefix", "B"),
        backlog_dir=root / project.get("backlog_dir", "docs/backlog"),
        language=raw.get("docs", {}).get("language", "ja"),
        image=env.get("image"),
        prefix=env.get("prefix"),
        commands=commands,
        loop=loop,
        wiki_remote=raw.get("wiki", {}).get("remote", ""),
        sensitive_paths=list(raw.get("security", {}).get("sensitive_paths", [])),
        protected_paths=list(raw.get("security", {}).get("protected_paths", [])),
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


def read_cache_text(cfg: Config, path: Path, what: str, limit: int) -> str:
    """Text for the CLI from a file directly in `.solo/cache/` of the project, and nowhere else.

    The AI names the file; so that a file it names cannot be one that holds secrets (the text
    ends up in a pull request, a commit message, a wiki or a record), the path must resolve to a
    file directly inside the cache directory (not in a subdirectory such as the wiki clone with
    its `.git/config`), neither the file nor the cache directory may be a symlink, and the text
    must not look like a secret.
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
    if has_secret(text):
        raise SoloError(
            f"the {what} file looks like it holds a secret (a token, a private key or a password in a URL)"
        )
    return text
