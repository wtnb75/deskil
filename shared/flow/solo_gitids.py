"""solo_gitids: item numbers that exist on origin branches but not in this working tree."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path


def _git(root: Path, *args: str) -> list[str] | None:
    """The output lines of a git command, or None when it fails (no git, no origin, ...)."""
    try:
        res = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    if res.returncode != 0:
        return None
    return [ln for ln in res.stdout.splitlines() if ln]


def _refs(root: Path) -> list[str]:
    refs: list[str] = []
    head = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head:
        refs.append(head[0])
    found = _git(
        root,
        "for-each-ref",
        "--format=%(refname:short)",
        "refs/remotes/origin/solo",
        "refs/remotes/origin/docs",
    )
    refs.extend(found or [])
    return refs


def remote_numbers(root: Path, backlog_dir: Path, id_prefix: str) -> set[int]:
    """Numbers in the file names under the backlog directory (and `rejected/`, `archive/`) on origin.

    Looks at origin's default branch and `origin/solo/*`, `origin/docs/*`. Any git failure
    yields fewer numbers, never an exception.
    """
    try:
        rel = backlog_dir.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return set()
    name_re = re.compile(rf"^{re.escape(id_prefix)}-(\d+)\.md$")
    numbers: set[int] = set()
    for ref in _refs(root):
        for sub in (rel, f"{rel}/rejected", f"{rel}/archive"):
            names = _git(root, "ls-tree", "--name-only", ref, f"{sub}/")
            for name in names or []:
                m = name_re.match(name.rsplit("/", 1)[-1])
                if m:
                    numbers.add(int(m.group(1)))
    return numbers
