"""solo_publish: carry backlog changes from the working tree to the default branch.

The building blocks work in a temporary worktree under `.solo/cache/`, so the branch and the
uncommitted work of the main working tree are never touched. `cfg.root` must be the git toplevel.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from solo_config import CONFIG_PATH, Config, SoloError

CACHE_DIR = Path(".solo") / "cache"
WORKTREE_PREFIX = "publish-"


@dataclass
class Change:
    path: str  # relative to the root, with `/` separators
    kind: str  # "add" | "modify" | "delete"


def git(
    cwd: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """Run git. A failure becomes a SoloError carrying the first line of stderr."""
    try:
        res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    except OSError as exc:
        raise SoloError(f"cannot run git: {exc}") from exc
    if check and res.returncode != 0:
        first = res.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise SoloError(
            f"git {args[0]} failed: {first[0] if first else res.returncode}"
        )
    return res


def _text(res: subprocess.CompletedProcess[bytes]) -> str:
    return res.stdout.decode(errors="replace")


def _normalize_include(cfg: Config, raw: str) -> str:
    p = PurePosixPath(os.path.normpath(raw))
    if p.is_absolute() or ".." in p.parts:
        raise SoloError(f"--include path is outside the project: {raw}")
    parts = p.parts
    if parts[:1] == (".git",) or parts[:2] == (".solo", "cache"):
        raise SoloError(f"--include path is not allowed: {raw}")
    return p.as_posix()


def allowed_paths(cfg: Config, include: list[str]) -> list[str]:
    """The paths `publish` may carry: the backlog directory, the config, and `--include`."""
    paths = [
        cfg.backlog_dir.relative_to(cfg.root).as_posix(),
        CONFIG_PATH.as_posix(),
    ]
    for raw in include:
        norm = _normalize_include(cfg, raw)
        if norm not in paths:
            paths.append(norm)
    return paths


def collect_changes(cfg: Config, allowed: list[str]) -> list[Change]:
    """Files under `allowed` whose working tree content differs from HEAD (untracked too)."""
    out = _text(
        git(
            cfg.root,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--",
            *allowed,
        )
    )
    entries = out.split("\0")
    changes: list[Change] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:  # the next entry is the old path
            old = entries[i] if i < len(entries) else ""
            i += 1
            if "R" in xy and old:
                changes.append(Change(old, "delete"))
            changes.append(Change(path, "add"))
        elif xy == "??" or "A" in xy:
            changes.append(Change(path, "add"))
        elif "D" in xy:
            changes.append(Change(path, "delete"))
        else:
            changes.append(Change(path, "modify"))
    return changes


def default_branch(root: Path) -> str:
    res = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    name = _text(res).strip()
    if res.returncode != 0 or not name.startswith("origin/"):
        raise SoloError(
            "cannot find the default branch: origin/HEAD is not set "
            "(run `git remote set-head origin --auto`)"
        )
    return name.removeprefix("origin/")


def _blob(root: Path, rev: str, path: str) -> str | None:
    res = git(root, "rev-parse", "--verify", "-q", f"{rev}:{path}", check=False)
    return _text(res).strip() if res.returncode == 0 else None


def find_conflicts(cfg: Config, changes: list[Change], base: str) -> list[str]:
    """Paths whose content on `base` differs from the working tree's HEAD."""
    return [
        c.path
        for c in changes
        if _blob(cfg.root, "HEAD", c.path) != _blob(cfg.root, base, c.path)
    ]


def _remove_worktree(cfg: Config, wt: Path) -> None:
    git(cfg.root, "worktree", "remove", "--force", str(wt), check=False)
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)


def prepare_worktree(cfg: Config, base: str, stamp: str) -> Path:
    """A detached worktree of `base` at `.solo/cache/publish-<stamp>`; stale ones are removed."""
    cache = cfg.root / CACHE_DIR
    if cache.is_dir():
        for old in cache.glob(f"{WORKTREE_PREFIX}*"):
            _remove_worktree(cfg, old)
    git(cfg.root, "worktree", "prune", check=False)
    wt = cache / f"{WORKTREE_PREFIX}{stamp}"
    cache.mkdir(parents=True, exist_ok=True)
    git(cfg.root, "worktree", "add", "--detach", str(wt), base)
    return wt


def apply_changes(cfg: Config, wt: Path, changes: list[Change]) -> None:
    """Copy added and modified files byte for byte; delete the deleted ones."""
    for c in changes:
        dest = wt / c.path
        if c.kind == "delete":
            dest.unlink(missing_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = cfg.root / c.path
        shutil.copyfile(src, dest)
        shutil.copymode(src, dest)


def commit_and_push(wt: Path, branch: str, title: str) -> None:
    git(wt, "switch", "-c", branch)
    git(wt, "add", "-A")
    git(wt, "commit", "-m", title)
    git(wt, "push", "-u", "origin", branch)


def cleanup(cfg: Config, wt: Path) -> None:
    _remove_worktree(cfg, wt)
