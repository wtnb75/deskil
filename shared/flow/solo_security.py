"""solo_security: mechanical signals that decide whether `impl` runs its security review.

The decision never rests on the model's impression. Four signals are read from the change
against the default branch of origin: a sensitive path (config `[security] sensitive_paths`),
an added line that uses a risky API, a changed dependency file, and a symlink or a gitlink
that is added or changed (by its git file mode, wherever it is: it can replace a directory
that the other signals guard). A change of documents and tests only does not run the review
unless it holds such a link; a change that cannot be read does. The diffs are taken so
that neither `.gitattributes` nor the git settings of the user change what they show.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import solo_branch
import solo_publish
from solo_config import Config, SoloError

Rule = tuple[str, "re.Pattern[str]"]

# For the diffs against the working tree. It overrides `ignore = all` in .gitmodules, which would
# drop a gitlink from the diff; unlike `none`, it does not count uncommitted content inside a
# submodule, which is not part of this change.
SUBMODULES = "--ignore-submodules=dirty"

LINK_MODES = {"120000", "160000"}  # git file modes: symlink, gitlink

# For every patch that is read: the options override what the user's git settings would change.
PATCH_OPTIONS = (
    "--no-ext-diff",
    "--no-textconv",
    "--no-color",
    "--no-renames",
    "--no-relative",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--submodule=short",
    "--diff-algorithm=myers",
    "--inter-hunk-context=0",
    SUBMODULES,
)
HUNK_HEADER = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# The lines between `diff --git` and the first hunk that carry nothing to read.
FILE_HEADERS = (
    "index ",
    "old mode ",
    "new mode ",
    "new file mode ",
    "deleted file mode ",
)


def _rules(pairs: tuple[tuple[str, str], ...], flags: int = 0) -> tuple[Rule, ...]:
    return tuple((name, re.compile(rx, flags)) for name, rx in pairs)


# Strong patterns always count: they run code, a shell or a deserializer. Weak patterns count in
# loop mode (nobody looks in between), and in interactive mode only together with another signal:
# they are common in harmless code. The common patterns apply to every file (also to a file of an
# unknown extension); the language patterns only to the extensions of that language.
COMMON_STRONG = _rules((("chmod", r"\bchmod\b"), ("symlink", r"\bsymlink\b")))
COMMON_WEAK = _rules(
    (
        ("parent path", r"\.\./|/\.\."),
        ("network", r"https?://"),
        ("credential", r"token|password|secret|credential|\bauth|api[_-]?key"),
        ("permission", r"\bpermission|\bsudo\b|\bchown\b"),
    ),
    re.IGNORECASE,
)

# language -> (extensions, strong patterns, weak patterns)
LANG_PATTERNS: dict[str, tuple[tuple[str, ...], tuple[Rule, ...], tuple[Rule, ...]]] = {
    "python": (
        (".py", ".pyi"),
        _rules(
            (
                ("subprocess", r"\bsubprocess\b"),
                ("shell=True", r"\bshell\s*=\s*True\b"),
                ("os.system", r"\bos\.(?:system|popen)\b"),
                ("eval/exec", r"\b(?:eval|exec)\s*\("),
                ("pickle", r"\bpickle\b"),
                ("yaml.load", r"\byaml\.load\b"),
            )
        ),
        _rules(
            (
                ("open", r"\bopen\s*\("),
                ("path join", r"os\.path\.join|\.joinpath\(|\bPath\s*\("),
                ("network", r"\bsocket\b|\burllib\b|\brequests\."),
                ("environment", r"\bos\.environ\b|\bgetenv\b"),
            ),
            re.IGNORECASE,
        ),
    ),
    "typescript": (
        (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"),
        _rules(
            (
                ("child_process", r"\bchild_process\b|\bexecSync\b|\bspawnSync\b"),
                ("eval", r"\beval\s*\(|\bnew\s+Function\s*\("),
                ("vm", r"\bvm\.(?:run|Script)|\brequire\(\s*['\"](?:node:)?vm['\"]"),
            )
        ),
        _rules(
            (
                ("environment", r"\bprocess\.env\b"),
                (
                    "file write",
                    r"\bfs\.(?:promises\.)?(?:write|append|rm|unlink)|\bwriteFile",
                ),
                ("file access", r"\bfs\.(?:promises\.)?(?:read|open)|\breadFile"),
                ("network", r"\bfetch\s*\(|\bXMLHttpRequest\b|\bnet\.connect\b"),
                ("path join", r"\bpath\.(?:join|resolve)\b"),
            ),
            re.IGNORECASE,
        ),
    ),
    "go": (
        (".go",),
        _rules(
            (
                ("exec", r"\bos/exec\b|\bexec\.Command"),
                ("syscall", r"\bsyscall\.(?:Exec|ForkExec)\b|\bunsafe\."),
            )
        ),
        _rules(
            (
                ("environment", r"\bos\.(?:Getenv|LookupEnv|Environ|Setenv)\b"),
                (
                    "file write",
                    r"\bos\.(?:WriteFile|Create|OpenFile|Remove|RemoveAll)\b",
                ),
                ("file access", r"\bos\.(?:ReadFile|Open)\b|\bioutil\."),
                (
                    "network",
                    r"\bnet/http\b|\bnet\.(?:Dial|Listen)\b|\bhttp\.(?:Get|Post|Client)",
                ),
                ("path join", r"\bfilepath\.(?:Join|Clean)\b"),
            ),
            re.IGNORECASE,
        ),
    ),
    "rust": (
        (".rs",),
        _rules(
            (
                ("process", r"\bstd::process\b|\bCommand::new\b"),
                ("unsafe", r"\bunsafe\b"),
            )
        ),
        _rules(
            (
                ("environment", r"\bstd::env::(?:var|vars|set_var)\b|\benv::var\b"),
                (
                    "file write",
                    r"\bstd::fs::(?:write|remove|create)|\bfs::(?:write|remove_|File::create)",
                ),
                ("file access", r"\bstd::fs::(?:read|File::open)|\bfs::read"),
                ("network", r"\bstd::net\b|\bTcpStream\b|\breqwest\b"),
                ("path join", r"\.join\(|\bPathBuf\b"),
            ),
            re.IGNORECASE,
        ),
    ),
}
LANG_ALIASES = {"javascript": "typescript"}

# A language of `[security.patterns.<lang>]`: the built-in name (or an alias) adds to the built-in
# patterns; any other name needs its own `extensions`.
PATTERN_KEYS = {"extensions", "strong", "weak"}

Rules = dict[
    str, tuple[tuple[Rule, ...], tuple[Rule, ...]]
]  # extension -> (strong, weak)


def lang_name(lang: str) -> str:
    return LANG_ALIASES.get(lang, lang)


def pattern_problems(table: object) -> list[str]:
    """Messages for a bad `[security.patterns]` table (unknown key, wrong type, bad regex)."""
    if not isinstance(table, dict):
        return ["security.patterns must be a table"]
    out: list[str] = []
    for lang, body in table.items():
        where = f"security.patterns.{lang}"
        if not isinstance(body, dict):
            out.append(f"{where} must be a table")
            continue
        for key, value in body.items():
            if key not in PATTERN_KEYS:
                out.append(f"unknown key: {where}.{key}")
            elif not (
                isinstance(value, list) and all(isinstance(v, str) for v in value)
            ):
                out.append(f"{where}.{key} must be a list of strings")
                continue
            elif key == "extensions":
                out.extend(
                    f"{where}.extensions: {v!r} must look like '.ext'"
                    for v in value
                    if not re.fullmatch(r"\.[A-Za-z0-9_+-]+", v)
                )
            else:
                for v in value:
                    try:
                        re.compile(v)
                    except re.error as exc:
                        out.append(f"{where}.{key}: invalid regex {v!r}: {exc}")
        if lang_name(lang) not in LANG_PATTERNS and not body.get("extensions"):
            out.append(f"{where}: a language that is not built in needs extensions")
    return out


def build_rules(extra: dict[str, dict[str, list[str]]] | None = None) -> Rules:
    """The patterns per extension: the built-in ones plus the ones the config adds."""
    langs: dict[str, tuple[set[str], list[Rule], list[Rule]]] = {
        name: (set(exts), list(strong), list(weak))
        for name, (exts, strong, weak) in LANG_PATTERNS.items()
    }
    for lang, body in (extra or {}).items():
        exts, strong, weak = langs.setdefault(lang_name(lang), (set(), [], []))
        exts.update(e.lower() for e in body.get("extensions", []))
        strong.extend(
            (f"config: {rx}", re.compile(rx)) for rx in body.get("strong", [])
        )
        weak.extend(
            (f"config: {rx}", re.compile(rx, re.IGNORECASE))
            for rx in body.get("weak", [])
        )
    rules: Rules = {}
    for exts, strong, weak in langs.values():
        for ext in exts:
            prev = rules.get(ext, ((), ()))
            rules[ext] = ((*prev[0], *strong), (*prev[1], *weak))
    return rules


DEFAULT_RULES = build_rules()


def rules_for(path: str, rules: Rules) -> tuple[tuple[Rule, ...], tuple[Rule, ...]]:
    """Strong and weak rules for a file: its language first, then the common ones."""
    strong, weak = rules.get(PurePosixPath(path).suffix.lower(), ((), ()))
    return (*strong, *COMMON_STRONG), (*weak, *COMMON_WEAK)


DEPENDENCY_NAMES = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "pipfile",
    "pipfile.lock",
    "poetry.lock",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "go.mod",
    "go.sum",
    "cargo.toml",
    "cargo.lock",
    "gemfile",
    "gemfile.lock",
}
DOC_SUFFIXES = {".md", ".rst", ".txt"}
DOC_DIRS = {"docs", "doc"}
TEST_DIRS = {"tests", "test", "__tests__"}


@dataclass
class Signals:
    paths: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)  # strong matches: `path:line: name`
    weak: list[str] = field(default_factory=list)  # weak matches, same format
    deps: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)  # symlinks and gitlinks
    changed: int = 0
    unknown: str = ""  # why the change could not be read
    notes: list[str] = field(
        default_factory=list
    )  # warnings; they never change the verdict

    def verdict(self, mode: str) -> tuple[bool, str]:
        """`(run, reason)`: whether the security review runs."""
        if self.unknown:
            return True, f"the change cannot be read ({self.unknown})"
        if self.paths or self.lines or self.deps or self.links:
            hit = [
                n
                for n, v in (
                    ("sensitive path", self.paths),
                    ("risky code", self.lines),
                    ("dependency file", self.deps),
                    ("symlink or gitlink", self.links),
                )
                if v
            ]
            return True, "signal: " + ", ".join(hit)
        if self.weak and mode == "loop":
            return True, "weak signal in loop mode: " + self.weak[0].split(": ", 1)[1]
        if self.changed == 0:
            return False, "no changed files"
        if self.weak:
            return False, "only weak signals (" + self.weak[0].split(": ", 1)[1] + ")"
        return False, "no signal (documents and tests only, or no risky change)"

    def report(self, mode: str) -> list[str]:
        out = [f"signal 1 (sensitive path): {p}" for p in self.paths]
        out += [f"signal 2 (added line): {x}" for x in self.lines]
        out += [f"signal 2 (weak, added line): {x}" for x in self.weak]
        out += [f"signal 3 (dependency): {p}" for p in self.deps]
        out += [f"signal 4 (symlink or gitlink): {p}" for p in self.links]
        out += [f"note: {n}" for n in self.notes]
        run, reason = self.verdict(mode)
        out.append(f"{'run' if run else 'skip'}: {reason}")
        return out


def is_doc_or_test(path: str) -> bool:
    p = PurePosixPath(path)
    parts = [x.lower() for x in p.parts]
    name = p.name.lower()
    if parts[0] in DOC_DIRS or any(d in TEST_DIRS for d in parts[:-1]):
        return True
    if p.suffix.lower() in DOC_SUFFIXES:
        return True
    return name.startswith("test_") or name.endswith(
        ("_test.py", ".test.ts", ".test.js")
    )


def is_dependency_file(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return (
        name in DEPENDENCY_NAMES
        or (name.startswith("requirements") and name.endswith(".txt"))
        or name.endswith(".lock")
    )


def matches_glob(path: str, pattern: str) -> bool:
    """A project-relative glob: `dir/` or `dir` covers what is below it; `*` crosses `/`."""
    pat = pattern.strip().removeprefix("./")
    if not pat:
        return False
    base = pat.rstrip("/")
    if path == base or path.startswith(base + "/"):
        return True
    variants = [pat, pat[3:]] if pat.startswith("**/") else [pat]
    # A pattern with `*` also covers what is below it (`*` crosses `/`).
    return any(
        fnmatch.fnmatchcase(path, v)
        or ("*" in v and fnmatch.fnmatchcase(path, v.rstrip("/") + "/*"))
        for v in variants
    )


def sensitive_globs(cfg: Config, modules: list[str] | None = None) -> list[str]:
    """The top-level `sensitive_paths` and those of the given modules (all when None).

    A module's globs are relative to its `path`; they are returned relative to the project.
    """
    names = list(cfg.modules) if modules is None else modules
    globs = list(cfg.sensitive_paths)
    for name in dict.fromkeys(names):
        mod = cfg.modules.get(name)
        if mod is None:
            continue
        for g in mod.sensitive_paths:
            g = g.strip().removeprefix("./")
            globs.append(g if mod.path == "." else f"{mod.path}/{g}")
    return globs


def unmatched_globs(cfg: Config) -> list[str]:
    """The `sensitive_paths` globs that match no tracked file (`git ls-files`).

    Untracked files do not count. When the tracked files cannot be listed, nothing is reported.
    """
    globs = sensitive_globs(cfg)
    tracked = _tracked_files(cfg) if globs else None
    if tracked is None:
        return []
    return [g for g in globs if not any(matches_glob(t, g) for t in tracked)]


def unmatched_protected_paths(cfg: Config) -> list[str]:
    """The `protected_paths` entries that match no tracked file, compared as `merge` does.

    When the tracked files cannot be listed, nothing is reported.
    """
    entries = cfg.protected_paths
    tracked = _tracked_files(cfg) if entries else None
    if tracked is None:
        return []
    return [
        e
        for e in entries
        if not any(solo_publish.matches_protected(t, (e,)) for t in tracked)
    ]


def _tracked_files(cfg: Config) -> list[str] | None:
    """`git ls-files`, or None when it fails."""
    try:
        out = solo_publish.git(cfg.root, "ls-files", "-z").stdout
    except SoloError:
        return None
    return [n for n in out.decode("utf-8", errors="surrogateescape").split("\0") if n]


def scan_added(
    path: str,
    number: int,
    text: str,
    signals: Signals,
    rules: Rules = DEFAULT_RULES,
) -> None:
    where = f"{path}:{number}"
    # A NUL does not stop a script, so a word that it splits is matched without it; the line as it
    # is counts too, as a NUL can be the boundary of a word. CRLF: `$` in a pattern is the end.
    texts = [t.removesuffix("\r") for t in (text, text.replace("\0", ""))]
    strong, weak = rules_for(path, rules)
    for found, matched in ((signals.lines, strong), (signals.weak, weak)):
        for name, rx in matched:
            if any(rx.search(t) for t in texts):
                found.append(f"{where}: {name}")
                return


def diff_lines(diff: str) -> Iterator[tuple[str, str, int, str]]:
    """`(path, "+" or "-", line number in the new file, text)` of every changed line of a patch.

    A hunk is read by the line counts of its header, so that its content is never taken for a
    header of a file. Only `\\n` separates lines. Anything that cannot be read is a SoloError.
    """
    lines = diff.removesuffix("\n").split("\n") if diff else []
    old_path = path = None
    old = new = number = 0  # lines left in the hunk, and the line of the new file
    for raw in lines:
        if raw.startswith("\\"):  # "\\ No newline at end of file"
            continue
        if old or new:
            # diff.suppressBlankEmpty leaves an empty context line
            sign = raw[:1] or " "
            if sign == "+" and new:
                yield path, sign, number, raw[1:]
                new -= 1
                number += 1
            elif sign == "-" and old:
                yield path, sign, number, raw[1:]
                old -= 1
            elif sign == " " and old and new:
                old -= 1
                new -= 1
                number += 1
            else:
                raise SoloError("unreadable diff: a hunk does not match its header")
        elif raw.startswith("diff --git "):
            old_path = path = None
        elif raw.startswith("--- "):
            old_path = _header_path(raw[4:], "a/")
        elif raw.startswith("+++ "):
            path = _header_path(raw[4:], "b/") or old_path  # a deleted file
        elif raw.startswith("@@"):
            m = HUNK_HEADER.match(raw)
            if not m or path is None:
                raise SoloError(f"unreadable diff: {raw[:80]!r}")
            old, number, new = (int(x) if x else 1 for x in m.groups())
        elif not raw.startswith(FILE_HEADERS):
            raise SoloError(f"unreadable diff: {raw[:80]!r}")
    if old or new:
        raise SoloError("unreadable diff: a hunk is cut off")


def _header_path(target: str, prefix: str) -> str | None:
    """The path of a `---` / `+++` header; None for `/dev/null`."""
    target = target.split("\t")[0]  # git ends a path that holds a space with a tab
    if target == "/dev/null":
        return None
    # this also catches a quoted path (`"`, `\\` or a control character in the name)
    if not target.startswith(prefix):
        raise SoloError(f"unreadable diff: path {target[:80]!r}")
    return target[len(prefix) :]


def parse_diff(diff: str, signals: Signals, rules: Rules = DEFAULT_RULES) -> None:
    """Scan the added lines of a patch for risky code (not doc or test files)."""
    try:
        for path, sign, number, text in diff_lines(diff):
            if sign != "+" or is_doc_or_test(path) or is_dependency_file(path):
                continue
            scan_added(path, number, text, signals, rules)
    except SoloError as exc:
        signals.unknown = str(exc)


def _git_diff(cfg: Config, *args: str, env: dict[str, str] | None = None) -> bytes:
    # core.quotePath: a path outside ASCII stays readable in the headers of a patch.
    # diff.suppressBlankEmpty: a blank context line keeps its sign, so that it is read as one.
    settings = ("core.quotePath=false", "diff.suppressBlankEmpty=false")
    options = [x for setting in settings for x in ("-c", setting)]
    return solo_publish.git(cfg.root, *options, "diff", *args, env=env).stdout


def _changed_names(
    cfg: Config, base: str, env: dict[str, str] | None = None
) -> list[str]:
    out = _git_diff(
        cfg,
        "--name-only",
        "-z",
        "--no-renames",
        "--no-relative",
        SUBMODULES,
        base,
        env=env,
    )
    return [n for n in out.decode("utf-8", errors="surrogateescape").split("\0") if n]


def _changed_links(
    cfg: Config, base: str, env: dict[str, str] | None = None
) -> list[str]:
    """The changed paths that are a symlink or a gitlink now (a deleted link is not)."""
    out = _git_diff(
        cfg, "--raw", "-z", "--no-renames", "--no-relative", SUBMODULES, base, env=env
    ).decode("utf-8", errors="surrogateescape")
    fields = out.split("\0")
    # pairs of `:<old mode> <new mode> <old id> <new id> <status>` and `<path>`
    return [
        path
        for info, path in zip(fields[::2], fields[1::2])
        if info.split(" ")[1] in LINK_MODES
    ]


def _is_untracked_link(cfg: Config, path: str) -> bool:
    """A symlink, or a nested repository (`dir/`): `git add` makes it a gitlink."""
    return path.endswith("/") or (cfg.root / path).is_symlink()


def _is_link_section(section: str) -> bool:
    """Whether the new side of a section of a patch is a symlink or a gitlink."""
    head = section.partition("\n@@")[0]
    modes = re.findall(r"(?m)^(?:new file mode|new mode|index \S+) (\d+)$", head)
    return any(mode in LINK_MODES for mode in modes)


def _patch(
    cfg: Config,
    base: str,
    context: int,
    paths: tuple[str, ...] = (":/",),
    env: dict[str, str] | None = None,
) -> str:
    """The patch of every file, with `--text`: no attribute and no content drops a file."""
    out = _git_diff(
        cfg,
        "--text",
        f"--unified={context}",
        *PATCH_OPTIONS,
        base,
        "--",
        *paths,
        env=env,
    )
    return out.decode("utf-8", errors="surrogateescape")


def _sections(patch: str) -> list[str]:
    """The patch split per file. A line of a hunk has a sign first, so it never splits."""
    return [x for x in re.split(r"(?m)^(?=diff --git )", patch) if x]


def _numstat_binaries(
    cfg: Config,
    base: str,
    paths: tuple[str, ...] = (":/",),
    env: dict[str, str] | None = None,
) -> set[str]:
    """The paths that `git diff --numstat` shows as binary (`-`), by content or attribute."""
    out = _git_diff(
        cfg, "--numstat", "-z", *PATCH_OPTIONS, base, "--", *paths, env=env
    ).decode("utf-8", errors="surrogateescape")
    return {e[4:] for e in out.split("\0") if e.startswith("-\t-\t")}


# The share of printable characters, NULs left out, under which a side with a NUL is binary.
TEXT_PRINTABLE_PERCENT = 70
# A context larger than any file: each side of a hunk is then the whole old or new file.
WHOLE_FILE = 1_000_000_000
# What the input of the review shows for a NUL.
NUL_MARK = "\u2400"


def _is_binary_content(sides: list[str]) -> bool:
    """Whether the given sides of a file make it binary (a NUL does not stop a script).

    A side is binary when it has a NUL near its start and is not mostly printable apart from its
    NULs. A side with nothing but NULs says nothing about the other; when no side has anything
    else, the file is binary. Bytes that are not UTF-8 are surrogates here, not printable.
    """
    has_nul = has_content = False
    for side in sides:
        rest = side.replace("\0", "")
        has_content = has_content or bool(rest)
        if b"\0" not in side.encode("utf-8", errors="surrogateescape")[:8000]:
            continue
        has_nul = True
        printable = sum(c.isprintable() or c in "\t\n\r\f" for c in rest)
        if printable * 100 < TEXT_PRINTABLE_PERCENT * len(rest):
            return True
    return has_nul and not has_content


def _file_headers(section: str) -> tuple[str, str]:
    """The `---` and `+++` headers of a section: a change of the file type has two per path."""
    lines = section.partition("\n@@")[0].split("\n")
    old = next((x[4:] for x in lines if x.startswith("--- ")), "")
    new = next((x[4:] for x in lines if x.startswith("+++ ")), "")
    return old, new


def _binary_files(
    cfg: Config,
    base: str,
    rules: Rules,
    paths: tuple[str, ...] = (":/",),
    env: dict[str, str] | None = None,
) -> tuple[set[tuple[str, str]], dict[tuple[str, str], list[str]]]:
    """The sections of binary files, and those of files that were binary and are not any more.

    Both are keyed by the headers of the section; the second one holds the lines of the new file.
    Binary means all of: git says so (the `diff` attribute makes it text), the extension is not
    one of a known language, and the whole content is binary (`_is_binary_content`). The new side
    decides; one with nothing but NULs (a deleted file too) says nothing, so the old side counts
    with it. The content is not read from the patch of the caller, whose context decides what it
    holds.
    """
    candidates = {
        p
        for p in _numstat_binaries(cfg, base, paths, env)
        if PurePosixPath(p).suffix.lower() not in rules
    }
    binaries: set[tuple[str, str]] = set()
    replaced: dict[tuple[str, str], list[str]] = {}
    if not candidates:
        return binaries, replaced
    for section in _sections(_patch(cfg, base, WHOLE_FILE, paths, env)):
        old, new = _file_headers(section)
        try:
            path = _header_path(new, "b/") or _header_path(old, "a/")
        except SoloError:  # a quoted path: leave the section as it is
            continue
        if path not in candidates:
            continue
        hunks = section.partition("\n@@")[2].split("\n")[1:]
        old_lines, new_lines = (
            [x[1:] for x in hunks if x.startswith(signs)]
            for signs in (("-", " "), ("+", " "))
        )
        before, after = "\n".join(old_lines), "\n".join(new_lines)
        has_new = bool(after.replace("\0", ""))
        if _is_binary_content([after] if has_new else [before, after]):
            binaries.add((old, new))
        elif before.replace("\0", "") and _is_binary_content([before]):
            replaced[old, new] = new_lines
    return binaries, replaced


def _as_added(section: str, replaced: dict[tuple[str, str], list[str]]) -> str:
    """For a file that was binary, the section that adds every line of the new file.

    The old side is not shown, and no line of it hides a line of the new one as unchanged.
    """
    head, found, _ = section.partition("\n@@")
    lines = replaced.get(_file_headers(section))
    if not found or lines is None:
        return section
    hunk = f"@@ -0,0 +1,{len(lines)} @@ the old side is binary: all new lines follow"
    return "\n".join([head, hunk, *(f"+{x}" for x in lines), ""])


def _binary_header(section: str, binaries: set[tuple[str, str]]) -> str | None:
    """For a binary file, what replaces its section where its content is not wanted."""
    head, found, _ = section.partition("\n@@")
    headers = _file_headers(section)
    if not found or headers not in binaries:
        return None
    kept = [x for x in head.split("\n") if not x.startswith(("--- ", "+++ "))]
    names = [x.split("\t")[0] for x in headers]
    return "\n".join([*kept, f"Binary files {names[0]} and {names[1]} differ", ""])


def collect(cfg: Config, modules: list[str] | None = None) -> Signals:
    """Read the change of the working tree against `origin/<default branch>`.

    `modules` are the modules of the item: their `sensitive_paths` count with the top-level ones.
    """
    signals = Signals()
    signals.notes = [
        f"sensitive_paths {g!r} matches no file" for g in unmatched_globs(cfg)
    ]
    try:
        base = f"origin/{solo_publish.default_branch(cfg.root)}"
        rules = build_rules(cfg.security_patterns)
        names = _changed_names(cfg, base)
        # Binary files too: a hit in one runs the review. A file that is not binary any more
        # has every line of its new side scanned.
        _, replaced = _binary_files(cfg, base, rules)
        diff = "".join(_as_added(x, replaced) for x in _sections(_patch(cfg, base, 0)))
        entries = solo_branch.dirty_entries(cfg)
        links = _changed_links(cfg, base)
    except SoloError as exc:
        signals.unknown = str(exc)
        return signals
    untracked = [p for s, p in entries if s == "?"]
    # backlog files too: a link is a signal wherever it is
    untracked_links = [p for p in untracked if _is_untracked_link(cfg, p)]
    signals.links = sorted({*links, *untracked_links})
    changed = sorted(set(names) | set(untracked))
    changed = [p for p in changed if not _is_backlog_file(cfg, p)]
    signals.changed = len(changed)
    globs = sensitive_globs(cfg, modules)
    # A link at a parent of these replaces the whole directory (edits below are not signals).
    guarded = (*solo_publish.CI_PATH_PREFIXES, *cfg.protected_paths)
    for path in changed:
        if (
            is_owner_path(path)
            or _is_attributes_file(path)
            or solo_publish.is_parent_of_protected(path, guarded)
            or any(matches_glob(path, g) for g in globs)
        ):
            signals.paths.append(path)
        if is_dependency_file(path):
            signals.deps.append(path)
    parse_diff(diff, signals, rules)
    signals.lines = [x for x in signals.lines if not _is_backlog_line(cfg, x)]
    for path in untracked:
        if path in untracked_links:  # its target is not part of the change: not read
            continue
        if _is_backlog_file(cfg, path):
            continue
        if is_doc_or_test(path) or is_dependency_file(path):
            continue
        try:
            text = (cfg.root / path).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            signals.unknown = f"cannot read {path}"
            continue
        for number, line in enumerate(text.removesuffix("\n").split("\n"), 1):
            scan_added(path, number, line, signals, rules)
    return signals


def is_owner_path(path: str) -> bool:
    """The settings of solo and of Claude Code: a change of them is always a sensitive path."""
    return solo_publish.matches_protected(path, solo_publish.OWNER_PATHS)


def _is_attributes_file(path: str) -> bool:
    """It decides how git shows the other files, in whatever directory it is."""
    return PurePosixPath(path).name.lower() == ".gitattributes"


def _is_backlog_file(cfg: Config, path: str) -> bool:
    """A file of the backlog directory that the review leaves out.

    The config and `.gitattributes` are never one: they are reviewed like code.
    """
    if is_owner_path(path) or _is_attributes_file(path):
        return False
    return solo_branch._is_backlog_path(cfg, path)


def _is_backlog_line(cfg: Config, entry: str) -> bool:
    return _is_backlog_file(cfg, entry.split(":", 1)[0])


def changed_line_count(cfg: Config) -> int:
    """Added plus deleted lines of the change against `origin/<default branch>`.

    Backlog files and binary files are left out. A file that was binary and is not any more
    counts every line of its new side. The lines are counted in the patch: `--numstat` follows
    the attributes even with `--text`.
    """
    base = f"origin/{solo_publish.default_branch(cfg.root)}"
    rules = build_rules(cfg.security_patterns)
    binaries, replaced = _binary_files(cfg, base, rules)
    return sum(
        not _is_backlog_file(cfg, path)
        for section in _sections(_patch(cfg, base, 0))
        if _binary_header(section, binaries) is None
        for path, *_ in diff_lines(_as_added(section, replaced))
    )


def review_report(cfg: Config) -> list[str]:
    """Why the independent review runs or not; the last line is `run: ...` or `skip: ...`.

    It runs when the security signals say `run` (loop mode), or when the change has at least
    `[loop] review_min_lines` changed lines. A change that cannot be read runs the review.
    """
    signals = collect(cfg)
    run, reason = signals.verdict("loop")
    if run:
        return [f"run: security signals say run ({reason})"]
    threshold = int(cfg.loop["review_min_lines"])
    try:
        lines = changed_line_count(cfg)
    except SoloError as exc:
        return [f"run: the change cannot be read ({exc})"]
    if lines >= threshold:
        return [f"run: {lines} changed lines (review_min_lines is {threshold})"]
    return [f"skip: {lines} changed lines (review_min_lines is {threshold}); {reason}"]


def change_diff(cfg: Config) -> str:
    """The diff of the working tree against `origin/<default branch>` (the input of the independent review).

    Untracked files are part of it: they are marked as intent-to-add in a copy of the index, so
    that the real index stays as it is. Left out: ignored files, the state of the tools, untracked
    nested repositories, the files of `.worktreeinclude` (even when staged or committed), and the
    backlog (its items hold the decision and the rejected findings, which the reviewer must not
    see). A symlink or gitlink in the backlog, or in place of its directory, is shown (it runs the
    review), without the files that it replaces. A binary file is named without its content; a file
    that was binary and is not any more shows its new side only, every line as added. A NUL in the
    content that is shown becomes `NUL_MARK`.
    """
    base = f"origin/{solo_publish.default_branch(cfg.root)}"
    index = cfg.root / solo_publish.git(
        cfg.root, "rev-parse", "--git-path", "index"
    ).stdout.decode(errors="surrogateescape").rstrip("\n")
    untracked = [
        path
        for symbol, path in solo_branch.dirty_entries(cfg)  # no tool state
        if symbol == "?" and not path.endswith("/")  # `dir/` is a nested repository
    ]
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "index"
        if index.exists():
            shutil.copy2(index, copy)  # keeps the mtime that git compares with
        env = {"GIT_INDEX_FILE": str(copy)}
        for i in range(0, len(untracked), 200):  # keep the command line short
            solo_publish.git(
                cfg.root,
                "add",
                "--intent-to-add",
                "--",
                *untracked[i : i + 200],
                env={**env, "GIT_LITERAL_PATHSPECS": "1"},
            )
        # a copy that was staged or committed by hand: in neither the index nor base, no diff
        copied = solo_branch.included_paths(cfg.root)
        if copied:
            solo_publish.git(
                cfg.root,
                "update-index",
                "--force-remove",
                "-z",
                "--stdin",
                env=env,
                input=b"".join(os.fsencode(p) + b"\0" for p in copied),
            )
        paths = (".", f":(exclude,literal){backlog}")
        # the pathspec above also leaves these out, and the reviewer has to see them
        paths_of_attributes = tuple(
            f":(top,literal){p}"
            for p in _changed_names(cfg, base, env)
            if _is_attributes_file(p) and solo_branch._is_backlog_path(cfg, p)
        )
        backlog_links = tuple(
            f":(top,literal){p}"
            for p in _changed_links(cfg, base, env)
            if (p == backlog or p.startswith(backlog + "/"))
            and not _is_attributes_file(p)
        )
        patch = _patch(cfg, base, 3, paths, env)
        binaries, replaced = _binary_files(
            cfg, base, build_rules(cfg.security_patterns), paths, env
        )
        if paths_of_attributes:
            patch += _patch(cfg, base, 3, paths_of_attributes, env)
        if backlog_links:
            # only the link: the deleted side of its path holds the content of backlog items
            sections = _sections(_patch(cfg, base, 3, backlog_links, env))
            patch += "".join(filter(_is_link_section, sections))
    out = "".join(
        _binary_header(x, binaries) or _as_added(x, replaced) for x in _sections(patch)
    )
    out = out.replace("\0", NUL_MARK)
    return out.encode("utf-8", errors="surrogateescape").decode(
        "utf-8", errors="replace"
    )
