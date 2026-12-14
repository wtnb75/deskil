"""solo_security: mechanical signals that decide whether `impl` runs its security review.

The decision never rests on the model's impression. Three signals are read from the change
against the default branch of origin: a sensitive path (config `[security] sensitive_paths`),
an added line that uses a risky API, and a changed dependency file. A change of documents and
tests only does not run the review; a change that cannot be read does.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import solo_branch
import solo_publish
from solo_config import Config, SoloError

# Added lines with these always count: they run code, a shell or a deserializer.
STRONG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rx))
    for name, rx in (
        ("subprocess", r"\bsubprocess\b"),
        ("shell=True", r"\bshell\s*=\s*True\b"),
        ("os.system", r"\bos\.(?:system|popen)\b"),
        ("eval/exec", r"\b(?:eval|exec)\s*\("),
        ("pickle", r"\bpickle\b"),
        ("yaml.load", r"\byaml\.load\b"),
        ("chmod", r"\bchmod\b"),
        ("symlink", r"\bsymlink\b"),
    )
)
# Added lines with these count in loop mode (nobody looks in between), and in interactive mode
# only together with another signal: they are common in harmless code.
WEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rx, re.IGNORECASE))
    for name, rx in (
        ("open", r"\bopen\s*\("),
        ("path join", r"os\.path\.join|\.joinpath\(|\bPath\s*\("),
        ("parent path", r"\.\./|/\.\."),
        ("network", r"https?://|\bsocket\b|\burllib\b|\brequests\."),
        ("credential", r"token|password|secret|credential|\bauth|api[_-]?key"),
        ("environment", r"\bos\.environ\b|\bgetenv\b"),
        ("permission", r"\bpermission|\bsudo\b|\bchown\b"),
    )
)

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
    changed: int = 0
    unknown: str = ""  # why the change could not be read

    def verdict(self, mode: str) -> tuple[bool, str]:
        """`(run, reason)`: whether the security review runs."""
        if self.unknown:
            return True, f"the change cannot be read ({self.unknown})"
        if self.paths or self.lines or self.deps:
            hit = [
                n
                for n, v in (
                    ("sensitive path", self.paths),
                    ("risky code", self.lines),
                    ("dependency file", self.deps),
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


def scan_added(path: str, number: int, text: str, signals: Signals) -> None:
    where = f"{path}:{number}"
    for name, rx in STRONG_PATTERNS:
        if rx.search(text):
            signals.lines.append(f"{where}: {name}")
            return
    for name, rx in WEAK_PATTERNS:
        if rx.search(text):
            signals.weak.append(f"{where}: {name}")
            return


def parse_diff(diff: str, signals: Signals) -> None:
    """Scan the added lines of a `git diff --unified=0` for risky code (not doc or test files)."""
    path: str | None = None
    number = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].split("\t")[0]
            path = target[2:] if target.startswith("b/") else None
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            number = int(m.group(1)) if m else 0
        elif raw.startswith("+") and path is not None:
            if not is_doc_or_test(path) and not is_dependency_file(path):
                scan_added(path, number, raw[1:], signals)
            number += 1


def collect(cfg: Config) -> Signals:
    """Read the change of the working tree against `origin/<default branch>`."""
    signals = Signals()
    try:
        base = f"origin/{solo_publish.default_branch(cfg.root)}"
        names = (
            solo_publish.git(
                cfg.root, "diff", "--name-only", "-z", "--no-renames", base
            )
            .stdout.decode("utf-8", errors="surrogateescape")
            .split("\0")
        )
        diff = solo_publish.git(
            cfg.root, "diff", "--unified=0", "--no-color", "--no-renames", base
        ).stdout.decode("utf-8", errors="replace")
        entries = solo_branch.dirty_entries(cfg)
    except SoloError as exc:
        signals.unknown = str(exc)
        return signals
    untracked = [p for s, p in entries if s == "?"]
    changed = sorted({n for n in names if n} | set(untracked))
    changed = [p for p in changed if not solo_branch._is_backlog_path(cfg, p)]
    signals.changed = len(changed)
    for path in changed:
        if any(matches_glob(path, g) for g in cfg.sensitive_paths):
            signals.paths.append(path)
        if is_dependency_file(path):
            signals.deps.append(path)
    parse_diff(diff, signals)
    signals.lines = [x for x in signals.lines if not _is_backlog_line(cfg, x)]
    for path in untracked:
        if solo_branch._is_backlog_path(cfg, path):
            continue
        if is_doc_or_test(path) or is_dependency_file(path):
            continue
        try:
            text = (cfg.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            signals.unknown = f"cannot read {path}"
            continue
        for number, line in enumerate(text.splitlines(), 1):
            scan_added(path, number, line, signals)
    return signals


def _is_backlog_line(cfg: Config, entry: str) -> bool:
    return solo_branch._is_backlog_path(cfg, entry.split(":", 1)[0])


def changed_line_count(cfg: Config) -> int:
    """Added plus deleted lines of the change against `origin/<default branch>` (backlog files left out)."""
    base = f"origin/{solo_publish.default_branch(cfg.root)}"
    out = solo_publish.git(
        cfg.root, "diff", "--numstat", "-z", "--no-renames", base
    ).stdout.decode("utf-8", errors="surrogateescape")
    total = 0
    for entry in out.split("\0"):
        parts = entry.split("\t", 2)
        if len(parts) != 3 or solo_branch._is_backlog_path(cfg, parts[2]):
            continue
        if parts[0].isdigit() and parts[1].isdigit():  # binary files show `-`
            total += int(parts[0]) + int(parts[1])
    return total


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
    """The diff of the working tree against `origin/<default branch>` (the input of the independent review)."""
    base = f"origin/{solo_publish.default_branch(cfg.root)}"
    return solo_publish.git(
        cfg.root, "diff", "--no-color", "--no-renames", base
    ).stdout.decode("utf-8", errors="replace")
