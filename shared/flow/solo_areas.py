"""solo_areas: the list of review areas of `full-review`, kept in `.solo/cache/full-review-areas.toml`.

`build` splits the tracked files into areas (a kind from a path-pattern table, never from the model's
judgement), and `next` / `done` / `skip` walk through them one at a time, so the flow cannot get past
the area reviews while an area is left. The AI never edits the file by hand.

`build` also resets the notes file, which the reviews append to and the cross-area check reads.
"""

from __future__ import annotations

import fnmatch
import os
import posixpath
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import solo_proc
from atomic import write_atomic
from solo_config import CACHE_DIR, Config, SoloError

AREAS_FILE = "full-review-areas.toml"
NOTES_FILE = "full-review-notes.md"
NOTES_HEADING = "# Notes for the cross-area check\n"
MAX_FILES = 10  # files in one area (one visit of the review step)
UNCLASSIFIED = "unclassified"
KINDS = ("code", "ci-build", "flow-skill", "docs", "config-data", UNCLASSIFIED)

# Ordered: the first matching pattern decides. `*` also matches `/` (fnmatch), so `docs/*` is a tree.
KIND_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "flow-skill",
        (
            "plugins/*/skills/*",
            "plugins/*/agents/*",
            "plugins/*/hooks/*",
            "plugins/*/commands/*",
            ".claude/skills/*",
            ".claude/agents/*",
        ),
    ),
    (
        "ci-build",
        (
            ".github/*",
            "Taskfile.yml",
            "Taskfile.yaml",
            "pyproject.toml",
            "Makefile",
            "Dockerfile*",
            ".claude-plugin/*",
            "plugins/*/.claude-plugin/*",
            "plugins/*/plugin.json",
        ),
    ),
    ("docs", ("README.md", "docs/*", "*.md", "*.rst")),
    (
        "config-data",
        (
            ".solo/*",
            ".gitignore",
            ".gitattributes",
            "*.toml",
            "*.json",
            "*.yml",
            "*.yaml",
            "*.lock",
            "*.cfg",
            "*.ini",
        ),
    ),
    (
        "code",
        ("*.py", "*.pyi", "*.sh", "*.bash", "*.zsh", "*.js", "*.ts", "*.go", "*.rs"),
    ),
)


def classify(path: str) -> str:
    """The kind of a tracked file, decided by `KIND_RULES` only."""
    for kind, patterns in KIND_RULES:
        if any(fnmatch.fnmatchcase(path, p) for p in patterns):
            return kind
    return UNCLASSIFIED


@dataclass
class Area:
    path: str  # the directory of the files ("." for the root)
    kind: str
    files: list[str]
    status: str = "pending"  # pending, active, done, skipped
    part: str = ""  # "2/3" when a directory is split over several areas
    reason: str = ""  # why it was skipped


@dataclass
class Areas:
    paths: list[str] = field(default_factory=list)  # the filter of `build` (empty: all)
    areas: list[Area] = field(default_factory=list)

    def remaining(self) -> int:
        return sum(1 for a in self.areas if a.status in ("pending", "active"))


def split_areas(files: list[str]) -> list[Area]:
    """Group files by (kind, directory) and cut a group into areas of at most `MAX_FILES`."""
    groups: dict[tuple[str, str], list[str]] = {}
    for f in sorted(files):
        groups.setdefault((classify(f), posixpath.dirname(f) or "."), []).append(f)
    out: list[Area] = []
    for (kind, directory), members in sorted(
        groups.items(), key=lambda kv: (KINDS.index(kv[0][0]), kv[0][1])
    ):
        chunks = [members[i : i + MAX_FILES] for i in range(0, len(members), MAX_FILES)]
        for n, chunk in enumerate(chunks, 1):
            part = f"{n}/{len(chunks)}" if len(chunks) > 1 else ""
            out.append(Area(directory, kind, chunk, part=part))
    return out


def _quote(text: str) -> str:
    """A TOML basic string."""
    out = ['"']
    for ch in text:
        if ch in '"\\':
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def render(data: Areas) -> str:
    lines = [f"paths = [{', '.join(_quote(p) for p in data.paths)}]", ""]
    for a in data.areas:
        lines.append("[[area]]")
        lines.append(f"path = {_quote(a.path)}")
        lines.append(f"kind = {_quote(a.kind)}")
        lines.append(f"status = {_quote(a.status)}")
        if a.part:
            lines.append(f"part = {_quote(a.part)}")
        if a.reason:
            lines.append(f"reason = {_quote(a.reason)}")
        lines.append(f"files = [{', '.join(_quote(f) for f in a.files)}]")
        lines.append("")
    return "\n".join(lines)


def areas_path(cfg: Config) -> Path:
    return cfg.root / CACHE_DIR / AREAS_FILE


def _check_cache_dir(cfg: Config) -> None:
    for part in (cfg.root / ".solo", cfg.root / CACHE_DIR):
        if part.is_symlink():
            raise SoloError(f"refusing to use a symlink: {part.relative_to(cfg.root)}")


def save(cfg: Config, data: Areas) -> None:
    _check_cache_dir(cfg)
    target = areas_path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise SoloError(f"refusing to write through a symlink: {target.name}")
    write_atomic(target, render(data))


def notes_path(cfg: Config) -> Path:
    return cfg.root / CACHE_DIR / NOTES_FILE


def load(cfg: Config) -> Areas:
    _check_cache_dir(cfg)
    target = areas_path(cfg)
    try:
        raw = tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SoloError(
            "no area list: run `deskil solo areas build` first (the scope step)"
        ) from None
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SoloError(f"cannot read {target.name}: {exc}") from exc
    areas = []
    for t in raw.get("area", []):
        areas.append(
            Area(
                path=t["path"],
                kind=t["kind"],
                files=list(t["files"]),
                status=t["status"],
                part=t.get("part", ""),
                reason=t.get("reason", ""),
            )
        )
    return Areas(paths=list(raw.get("paths", [])), areas=areas)


def tracked_files(cfg: Config) -> list[str]:
    res = solo_proc.run_git(cfg.root, "ls-files", "-z", text=True)
    if res.returncode != 0:
        raise SoloError(f"git ls-files failed: {res.stderr.strip()}")
    return [f for f in res.stdout.split("\0") if f]


def _selected(files: list[str], paths: list[str]) -> list[str]:
    if not paths:
        return files
    prefixes = [posixpath.normpath(p) for p in paths]
    if "." in prefixes:
        return files
    return [
        f
        for f in files
        if any(f == p or f.startswith(p.rstrip("/") + "/") for p in prefixes)
    ]


def build(cfg: Config, paths: list[str]) -> Areas:
    """Make the area list of the tracked files (under `paths`, when given), save it and empty
    the notes file."""
    for p in paths:
        if os.path.isabs(p) or ".." in Path(p).parts:
            raise SoloError(f"a path must be relative and inside the project: {p}")
    files = _selected(tracked_files(cfg), paths)
    if not files:
        raise SoloError("no tracked file under the given paths")
    data = Areas(paths=list(paths), areas=split_areas(files))
    _check_cache_dir(cfg)
    notes = notes_path(cfg)
    if notes.is_symlink():  # checked before anything is written
        raise SoloError(f"refusing to write through a symlink: {notes.name}")
    save(cfg, data)
    write_atomic(notes, NOTES_HEADING, follow_symlinks=False)
    return data


def label(a: Area, index: int, total: int) -> str:
    part = f" part {a.part}" if a.part else ""
    return f"area {index}/{total}: {a.path}{part} ({a.kind})"


def _active(data: Areas) -> int | None:
    for i, a in enumerate(data.areas):
        if a.status == "active":
            return i
    return None


def next_area(cfg: Config) -> str:
    """Open the next area (or show the open one again) and describe it."""
    data = load(cfg)
    i = _active(data)
    if i is None:
        for j, a in enumerate(data.areas):
            if a.status == "pending":
                a.status = "active"
                i = j
                save(cfg, data)
                break
    if i is None:
        return "remaining: 0\nno area is left: go on to the next step"
    a = data.areas[i]
    lines = [label(a, i + 1, len(data.areas)), "files:"]
    lines += [f"  {f}" for f in a.files]
    lines.append(f"remaining after this one: {data.remaining() - 1}")
    return "\n".join(lines)


def finish(cfg: Config, status: str, reason: str = "") -> str:
    """Close the open area as `done` or `skipped`."""
    data = load(cfg)
    i = _active(data)
    if i is None:
        raise SoloError("no area is open: run `deskil solo areas next` first")
    a = data.areas[i]
    if status == "skipped" and not reason.strip():
        raise SoloError("a skipped area needs a reason (--reason-file)")
    a.status = status
    a.reason = reason.strip()
    save(cfg, data)
    return f"{status}: {a.path}{' ' + a.part if a.part else ''}\nremaining: {data.remaining()}"


def check(cfg: Config) -> tuple[bool, str]:
    data = load(cfg)
    left = data.remaining()
    if left:
        return False, f"remaining: {left}: review them before the next step"
    return True, "remaining: 0: every area is consumed"


def report(cfg: Config) -> str:
    """What `confirm` must report: areas read, areas not read (with reasons), unclassified files."""
    data = load(cfg)
    read = [a for a in data.areas if a.status == "done"]
    unread = [a for a in data.areas if a.status != "done"]
    unclassified = [f for a in data.areas if a.kind == UNCLASSIFIED for f in a.files]
    lines = [
        f"scope: {', '.join(data.paths) if data.paths else 'the whole repository'}",
        f"read: {len(read)} of {len(data.areas)} areas",
    ]
    lines += [f"  {a.path}{' ' + a.part if a.part else ''} ({a.kind})" for a in read]
    lines.append(f"not read: {len(unread)}")
    for a in unread:
        why = a.reason or ("not reached" if a.status != "skipped" else "no reason")
        lines.append(
            f"  {a.path}{' ' + a.part if a.part else ''} ({a.kind}): {a.status}: {why}"
        )
    lines.append(f"unclassified files: {len(unclassified)}")
    lines += [f"  {f}" for f in unclassified]
    return "\n".join(lines)
