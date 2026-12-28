"""solo_gh: reading pull requests through `gh`."""

from __future__ import annotations

import json
import re

import solo_proc
from solo_config import Config, SoloError


class GhError(SoloError):
    """A gh call failed: callers that must not carry on blindly stop on this."""


def item_branch_re(cfg: Config, item_id: str | None = None) -> re.Pattern[str]:
    """`solo/<ID>` or `solo/<ID>-N` (not `solo/backlog-*`): of one item, or of any item of
    this project's id prefix. Groups: `id`, and `n` (None without a suffix)."""
    if item_id is None:
        ident = rf"{re.escape(cfg.id_prefix)}-\d{{3,}}"
    else:
        ident = re.escape(item_id)
    return re.compile(rf"^solo/(?P<id>{ident})(?:-(?P<n>\d+))?$")


def gh_json(cfg: Config, *args: str) -> list[dict]:
    try:
        res = solo_proc.run_gh(cfg.root, *args)
    except solo_proc.ProcError as exc:
        raise GhError(str(exc)) from exc
    if res.returncode != 0:
        first = (res.stderr or res.stdout).strip().splitlines()[:1]
        raise GhError(
            f"gh {' '.join(args[:2])} failed: {first[0] if first else res.returncode}"
        )
    try:
        data = json.loads(res.stdout)
    except ValueError as exc:
        raise GhError(
            f"gh {' '.join(args[:2])} printed something that is not JSON"
        ) from exc
    if not isinstance(data, list):
        raise GhError(f"gh {' '.join(args[:2])} did not print a list")
    return data


def open_impl_prs(cfg: Config) -> list[dict]:
    """Open pull requests of implementations (`solo/<ID>` or `solo/<ID>-N`), as gh lists them.

    Each entry gets an `item` key with the item id. `solo/backlog-*` pull requests are not
    implementations and are left out. So are pull requests from forks: solo pushes its branches
    to origin, and anyone can name a fork's branch like one of them. Pull requests to any base
    branch are listed (the work on their branch is taken); `merge` looks at the base itself.
    """
    pattern = item_branch_re(cfg)
    found = []
    for pr in gh_json(
        cfg,
        "pr",
        "list",
        "--state",
        "open",
        "--json",
        "number,headRefName,baseRefName,headRefOid,isCrossRepository,isDraft,url,title",
        "--limit",
        "200",
    ):
        m = pattern.match(str(pr.get("headRefName", "")))
        if m and not pr.get("isCrossRepository"):
            found.append({**pr, "item": m.group(1)})
    return found
