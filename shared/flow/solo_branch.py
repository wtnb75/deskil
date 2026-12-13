"""solo_branch: git operations of the implementation flow that the CLI does, not the AI.

The AI decides *that* a branch is pushed; the CLI checks the branch and builds the git
command itself, so no argument can be chosen by (or smuggled in through) the model.
"""

from __future__ import annotations

import re

import solo_publish
from solo_config import Config, SoloError


def item_branch_re(cfg: Config) -> re.Pattern[str]:
    """`solo/<ID>` or `solo/<ID>-N` for this project's id prefix (not `solo/backlog-*`)."""
    return re.compile(rf"^solo/{re.escape(cfg.id_prefix)}-\d{{3,}}(?:-\d+)?$")


def current_branch(cfg: Config) -> str:
    res = solo_publish.git(
        cfg.root, "symbolic-ref", "--short", "-q", "HEAD", check=False
    )
    name = res.stdout.decode().strip()
    if res.returncode != 0 or not name:
        raise SoloError("no branch is checked out (detached HEAD)")
    return name


def push_current_branch(cfg: Config) -> str:
    """Push the checked-out item branch to origin (never forced). Returns the branch name."""
    branch = current_branch(cfg)
    default = solo_publish.default_branch(cfg.root)
    if branch == default:
        raise SoloError(f"refusing to push the default branch ({default})")
    if not item_branch_re(cfg).match(branch):
        raise SoloError(
            f"{branch} is not an item branch (solo/{cfg.id_prefix}-NNN or solo/{cfg.id_prefix}-NNN-N)"
        )
    ref = f"refs/heads/{branch}"
    solo_publish.git(cfg.root, "push", "--set-upstream", "origin", f"{ref}:{ref}")
    return branch
