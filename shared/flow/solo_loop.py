"""solo_loop: the record of a loop run, and the commands that read and write it.

The record lives outside the working tree (a worktree started with `claude --worktree` can be
removed when it ends), by default in `<git common dir>/solo/loop/<id>.json`.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import solo_items
import solo_publish
from solo_config import CONFIG_PATH, Config, SoloError


@dataclass
class LoopRun:
    id: str
    started: str
    processed: int = 0
    tried: list[str] = field(default_factory=list)
    consecutive_failures: int = 0
    merged: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)  # {"id", "reason", "pr"}
    stop: str | None = None
    refusals: dict[str, str] = field(
        default_factory=dict
    )  # item -> why `merge` refused it


def _main_worktree(cfg: Config) -> Path:
    res = solo_publish.git(cfg.root, "rev-parse", "--git-common-dir", check=False)
    out = res.stdout.decode().strip()
    if res.returncode != 0 or not out:
        return cfg.root
    common = Path(out)
    common = (common if common.is_absolute() else cfg.root / common).resolve()
    return common.parent if common.name == ".git" else cfg.root


def state_dir(cfg: Config) -> Path:
    """Where run records live: $SOLO_STATE_DIR, then `[loop] state_dir`, then the git common dir."""
    env = os.environ.get("SOLO_STATE_DIR")
    if env:
        return Path(env).expanduser()
    configured = str(cfg.loop.get("state_dir") or "")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else (_main_worktree(cfg) / path).resolve()
    res = solo_publish.git(cfg.root, "rev-parse", "--git-common-dir", check=False)
    out = res.stdout.decode().strip()
    if res.returncode != 0 or not out:
        raise SoloError("cannot find the git directory for the loop record")
    common = Path(out)
    return (common if common.is_absolute() else cfg.root / common).resolve() / "solo"


def _runs_dir(cfg: Config) -> Path:
    return state_dir(cfg) / "loop"


def save_run(cfg: Config, run: LoopRun) -> None:
    d = _runs_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".run-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(run), f, ensure_ascii=False, indent=2)
        os.replace(tmp, d / f"{run.id}.json")
    except BaseException:
        os.unlink(tmp)
        raise


def load_run(cfg: Config, run_id: str | None) -> LoopRun:
    d = _runs_dir(cfg)
    if run_id is None:
        names = sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []
        if not names:
            raise SoloError("no loop run found (run `deskil solo loop start`)")
        run_id = names[-1]
    path = d / f"{run_id}.json"
    if not path.is_file():
        raise SoloError(f"unknown loop run: {run_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return LoopRun(**data)
    except (OSError, ValueError, TypeError) as exc:
        raise SoloError(f"corrupt loop record: {path} ({exc})") from exc


def _dirty_paths(cfg: Config) -> list[str]:
    out = solo_publish.git(
        cfg.root, "status", "--porcelain=v1", "-z", "--untracked-files=all"
    ).stdout.decode(errors="replace")
    paths: list[str] = []
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            i += 1  # the original path of a rename follows
    return paths


def start_run(cfg: Config, now: datetime.datetime) -> LoopRun:
    """Create a run record, or refuse to start when the working tree has uncommitted changes."""
    if _bad_max_items(cfg):
        raise SoloError(
            f"loop.max_items must be between 1 and 100 (it is {cfg.loop.get('max_items')})"
        )
    backlog = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    dirty = _dirty_paths(cfg)
    in_backlog = [
        p for p in dirty if p.startswith(backlog + "/") or p == CONFIG_PATH.as_posix()
    ]
    others = [p for p in dirty if p not in in_backlog]
    if in_backlog:
        raise SoloError(
            "the working tree has unpublished backlog changes "
            f"({', '.join(in_backlog[:3])}): run `deskil solo publish` first"
        )
    if others:
        raise SoloError(
            f"the working tree has uncommitted changes ({', '.join(others[:3])}): "
            "commit or stash them first, the loop starts from a clean tree"
        )
    run_id = now.strftime("%Y%m%d-%H%M%S")
    existing = (
        {p.stem for p in _runs_dir(cfg).glob("*.json")}
        if _runs_dir(cfg).is_dir()
        else set()
    )
    n = 1
    base = run_id
    while run_id in existing:
        n += 1
        run_id = f"{base}-{n}"
    run = LoopRun(id=run_id, started=now.isoformat(timespec="seconds"))
    save_run(cfg, run)
    return run


def _bad_max_items(cfg: Config) -> bool:
    value = cfg.loop.get("max_items")
    return not (type(value) is int and 1 <= value <= 100)


def origin_items(cfg: Config) -> list[solo_items.Item]:
    """The items on `origin/<default branch>`, as the loop must see them (not the working tree)."""
    default = solo_publish.default_branch(cfg.root)
    base = f"origin/{default}"
    rel = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    names = solo_publish.git(cfg.root, "ls-tree", "--name-only", base, f"{rel}/")
    items: list[solo_items.Item] = []
    prefix = cfg.id_prefix
    for line in names.stdout.decode().splitlines():
        name = line.rsplit("/", 1)[-1]
        if not (name.startswith(f"{prefix}-") and name.endswith(".md")):
            continue
        if not name[len(prefix) + 1 : -3].isdigit():
            continue
        blob = solo_publish.git(cfg.root, "show", f"{base}:{line}")
        items.append(solo_items.parse_item(Path(line), blob.stdout.decode("utf-8")))
    items.sort(key=lambda i: int(i.id.rsplit("-", 1)[1]))
    return items


def report(cfg: Config, run: LoopRun) -> str:
    """What the run did: merged and failed items, why it stopped, and the (manual) conditions left."""
    lines = [f"loop run {run.id}: {run.processed} item(s) processed"]
    lines.append("merged: " + (", ".join(run.merged) if run.merged else "none"))
    if run.failed:
        lines.append("failed:")
        lines += [
            f"  {f['id']}: {f.get('reason', '')}"
            + (f" ({f['pr']})" if f.get("pr") else "")
            for f in run.failed
        ]
    else:
        lines.append("failed: none")
    lines.append(f"stopped: {run.stop}" if run.stop else "stopped: not yet")
    try:
        items = origin_items(cfg)
    except SoloError:
        items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    pending = solo_items.pending_manual(items)
    if pending:
        lines.append("unchecked (manual) conditions:")
        lines += [f"  {i.id} #{c.index}: {c.text}" for i, c in pending]
    return "\n".join(lines)


# --- rate limits (from the status line input) ---

RATE_LIMIT_MAX_AGE = 1800  # seconds; an older reading is not trusted
WINDOWS = ("five_hour", "seven_day")


@dataclass
class Remaining:
    five_hour: float | None  # percent left
    seven_day: float | None
    warning: str | None = None


def rate_limits_path() -> Path:
    env = os.environ.get("SOLO_CACHE_DIR")
    if env:
        return Path(env) / "rate-limits.json"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "deskil" / "solo" / "rate-limits.json"


def save_rate_limits(stdin_text: str, now: float) -> bool:
    """Store the `rate_limits` of a status line input. False (and no file) when it has none."""
    try:
        data = json.loads(stdin_text)
    except ValueError:
        return False
    limits = data.get("rate_limits") if isinstance(data, dict) else None
    if not isinstance(limits, dict):
        return False
    path = rate_limits_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".rl-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"saved_at": now, "rate_limits": limits}, f)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def read_remaining(now: float) -> Remaining:
    """The percent left per window; None (with a warning) when unknown, missing or stale."""
    path = rate_limits_path()
    if not path.is_file():
        return Remaining(
            None, None, "no rate limit reading yet (see `deskil solo statusline`)"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_at = float(data["saved_at"])
        limits = data["rate_limits"]
        if not isinstance(limits, dict):
            raise TypeError("rate_limits")
    except (OSError, ValueError, KeyError, TypeError):
        return Remaining(None, None, f"rate limit reading is unreadable: {path}")
    if now - saved_at > RATE_LIMIT_MAX_AGE:
        return Remaining(
            None, None, "rate limit reading is stale (older than 30 minutes)"
        )
    left: dict[str, float | None] = {}
    missing = []
    for window in WINDOWS:
        used = (
            (limits.get(window) or {}).get("used_percentage")
            if isinstance(limits.get(window), dict)
            else None
        )
        if isinstance(used, (int, float)) and not isinstance(used, bool):
            left[window] = round(100.0 - float(used), 1)
        else:
            left[window] = None
            missing.append(window)
    warning = (
        f"rate limit reading has no value for {', '.join(missing)}" if missing else None
    )
    return Remaining(left["five_hour"], left["seven_day"], warning)


# --- loop next ---


class _GhError(SoloError):
    """A gh or git call failed: the loop must stop, not carry on blindly."""


def _gh_json(cfg: Config, *args: str) -> list[dict]:
    try:
        res = subprocess.run(
            ["gh", *args], cwd=cfg.root, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise _GhError(f"cannot run gh: {exc}") from exc
    if res.returncode != 0:
        first = (res.stderr or res.stdout).strip().splitlines()[:1]
        raise _GhError(
            f"gh {' '.join(args[:2])} failed: {first[0] if first else res.returncode}"
        )
    try:
        data = json.loads(res.stdout)
    except ValueError as exc:
        raise _GhError(
            f"gh {' '.join(args[:2])} printed something that is not JSON"
        ) from exc
    if not isinstance(data, list):
        raise _GhError(f"gh {' '.join(args[:2])} did not print a list")
    return data


def open_impl_prs(cfg: Config) -> list[dict]:
    """Open pull requests of implementations (`solo/<ID>` or `solo/<ID>-N`), as gh lists them.

    Each entry gets an `item` key with the item id. `solo/backlog-*` pull requests are not
    implementations and are left out.
    """
    pattern = re.compile(rf"^solo/({re.escape(cfg.id_prefix)}-\d{{3,}})(?:-\d+)?$")
    found = []
    for pr in _gh_json(
        cfg,
        "pr",
        "list",
        "--state",
        "open",
        "--json",
        "number,headRefName,isDraft,url",
        "--limit",
        "200",
    ):
        m = pattern.match(str(pr.get("headRefName", "")))
        if m:
            found.append({**pr, "item": m.group(1)})
    return found


def next_item(
    cfg: Config,
    run: LoopRun,
    now: float,
    warn: Callable[[str], object] = lambda m: sys.stderr.write(m + "\n"),
) -> tuple[str | None, str]:
    """`(ID, "")` for the next item, or `(None, "<code>: <message>")` when the loop must stop.

    A stop is written to the run record. Anything uncertain (gh or git fails) stops the loop.
    """

    def stop(code: str, message: str) -> tuple[None, str]:
        run.stop = f"{code}: {message}"
        save_run(cfg, run)
        return None, run.stop

    loop = cfg.loop
    if run.consecutive_failures >= int(loop["max_consecutive_failures"]):
        return stop("failures", f"{run.consecutive_failures} failures in a row")
    if run.processed >= int(loop["max_items"]):
        return stop("max-items", f"{run.processed} item(s) processed")
    remaining = read_remaining(now)
    if remaining.warning:
        warn(f"solo: warning: {remaining.warning}")
    for window, key in (
        ("five_hour", "min_remaining_5h"),
        ("seven_day", "min_remaining_weekly"),
    ):
        left = getattr(remaining, window)
        if left is not None and left < int(loop[key]):
            return stop(
                "rate-limit", f"{window} window has {left}% left (minimum {loop[key]}%)"
            )
    try:
        solo_publish.git(cfg.root, "fetch", "origin")
        prs = open_impl_prs(cfg)
        items = origin_items(cfg)
    except SoloError as exc:
        return stop("gh-error", str(exc))
    if len(prs) >= int(loop["max_open_prs"]):
        return stop(
            "open-prs", f"{len(prs)} implementation pull request(s) are still open"
        )
    with_pr = {p["item"] for p in prs}
    candidates = [
        i
        for i in items
        if i.status == "ready"
        and not solo_items.blocked_by(items, i)
        and i.id not in run.tried
        and i.id not in with_pr
    ]
    if not candidates:
        return stop("no-ready", "no ready item can be implemented now")
    candidates.sort(key=lambda i: (i.priority or "~", int(i.id.rsplit("-", 1)[1])))
    chosen = candidates[0].id
    run.tried.append(chosen)
    save_run(cfg, run)
    return chosen, ""


# --- loop fail ---

RECORD_HEADINGS = {"ja": "## 失敗の記録"}
RECORD_HEADING_DEFAULT = "## Failure record"


def _gh_plain(cfg: Config, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["gh", *args], cwd=cfg.root, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise SoloError(f"cannot run gh: {exc}") from exc


def _find_branch(cfg: Config, item_id: str, default: str) -> tuple[str, bool] | None:
    """The newest `solo/<ID>[-N]` branch with commits beyond the default branch, and whether
    it exists only locally."""
    res = solo_publish.git(
        cfg.root,
        "for-each-ref",
        "--format=%(refname:short)",
        "refs/heads/solo",
        "refs/remotes/origin/solo",
        check=False,
    )
    pattern = re.compile(rf"^solo/{re.escape(item_id)}(?:-(\d+))?$")
    found: dict[str, bool] = {}  # branch -> local only
    for ref in res.stdout.decode().split():
        remote = ref.startswith("origin/")
        name = ref.removeprefix("origin/")
        if pattern.match(name):
            found[name] = found.get(name, True) and not remote
    ranked = sorted(
        found,
        key=lambda n: int(pattern.match(n).group(1) or "1"),
        reverse=True,
    )
    for name in ranked:
        ref = name if found[name] else f"origin/{name}"
        count = solo_publish.git(
            cfg.root, "rev-list", "--count", f"origin/{default}..{ref}", check=False
        )
        if count.returncode == 0 and int(count.stdout.decode().strip() or 0) > 0:
            return name, found[name]
    return None


def _park_pr(
    cfg: Config, item_id: str, reason: str, default: str
) -> tuple[str | None, list[str]]:
    """Leave the work of a failed item as a draft pull request. Returns (url, notes)."""
    notes: list[str] = []
    try:
        mine = [p for p in open_impl_prs(cfg) if p["item"] == item_id]
    except SoloError as exc:
        return None, [f"could not list pull requests: {exc}"]
    if mine:
        pr = max(mine, key=lambda p: int(p["number"]))
        number = str(pr["number"])
        if not pr.get("isDraft"):
            res = _gh_plain(cfg, "pr", "ready", number, "--undo")
            if res.returncode != 0:
                notes.append(
                    f"could not make the pull request a draft: {(res.stderr or res.stdout).strip()[:120]}"
                )
        _gh_plain(
            cfg,
            "pr",
            "comment",
            number,
            "--body",
            f"The loop gave up on {item_id}: {reason}",
        )
        return str(pr["url"]), notes
    branch = _find_branch(cfg, item_id, default)
    if branch is None:
        return None, ["no pull request: there is no branch with changes"]
    name, local_only = branch
    if local_only:
        pushed = solo_publish.git(cfg.root, "push", "origin", name, check=False)
        if pushed.returncode != 0:
            return None, [f"could not push {name}"]
    created = _gh_plain(
        cfg,
        "pr",
        "create",
        "--draft",
        "--base",
        default,
        "--head",
        name,
        "--title",
        f"{item_id}: failed attempt",
        "--body",
        f"The loop gave up on {item_id}: {reason}",
    )
    if created.returncode != 0:
        return None, [
            f"could not create a draft pull request: {(created.stderr or created.stdout).strip()[:120]}"
        ]
    return created.stdout.strip().splitlines()[-1], notes


def _with_failure_record(
    item: solo_items.Item, heading: str, line: str, today: datetime.date
) -> bytes:
    text = solo_items.set_field(item, "status", "todo", today)
    lines = text.split(item.newline)
    for i, existing in enumerate(lines):
        if existing.rstrip() == heading:
            j = i + 1
            while j < len(lines) and lines[j].strip() == "":
                j += 1
            while j < len(lines) and lines[j].startswith("- "):
                j += 1
            lines.insert(j, line)
            break
    else:
        while lines and lines[-1] == "":
            lines.pop()
        lines += ["", heading, line, ""]
    return item.newline.join(lines).encode("utf-8")


REASON_MAX = 500


def clean_reason(text: str) -> str:
    """A failure reason as one short line of plain text. It is only ever data: never a command."""
    return " ".join(text.split())[:REASON_MAX]


def read_reason_file(path: Path) -> str:
    try:
        return clean_reason(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise SoloError(f"cannot read the reason file: {exc}") from exc


def fail_item(
    cfg: Config,
    item_id: str,
    reason: str | None,
    run_id: str | None,
    now: datetime.datetime,
) -> str:
    """Give up on an item: park its work as a draft PR, send it back to `todo` with a record
    of what went wrong (published from origin's version), and count the failure in the run.

    The run is updated whatever happens, so a failed item is not tried again in this run.
    """
    run = load_run(cfg, run_id)
    reason = clean_reason(reason) if reason else run.refusals.get(item_id, "")
    if not reason:
        raise SoloError(
            f"no reason given for {item_id} and `merge` recorded no refusal for it "
            "(use --reason-file)"
        )
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin", check=False)
    url, notes = _park_pr(cfg, item_id, reason, default)
    error: SoloError | None = None
    try:
        rel = f"{cfg.backlog_dir.relative_to(cfg.root).as_posix()}/{item_id}.md"
        blob = solo_publish.git(cfg.root, "show", f"origin/{default}:{rel}")
        item = solo_items.parse_item(Path(rel), blob.stdout.decode("utf-8"))
        heading = RECORD_HEADINGS.get(cfg.language, RECORD_HEADING_DEFAULT)
        line = f"- {now.date().isoformat()}: {reason}" + (
            f" (PR: {url})" if url else ""
        )
        data = _with_failure_record(item, heading, line, now.date())
        solo_publish.publish_contents(
            cfg, {rel: data}, f"solo: record the failure of {item_id}", now
        )
    except SoloError as exc:
        error = exc
    if item_id not in run.tried:
        run.tried.append(item_id)
    run.failed.append({"id": item_id, "reason": reason, "pr": url or ""})
    run.consecutive_failures += 1
    run.processed += 1
    save_run(cfg, run)
    if error is not None:
        raise SoloError(f"could not record the failure in the backlog: {error}")
    out = [f"failed: {item_id}: {reason}"]
    if url:
        out.append(f"draft pull request: {url}")
    out += notes
    return "\n".join(out)
