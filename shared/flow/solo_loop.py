"""solo_loop: the record of a loop run, and the commands that read and write it.

The record lives outside the working tree (a worktree started with `claude --worktree` can be
removed when it ends), by default in `<git common dir>/solo/loop/<id>.json`.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PurePosixPath

import solo_branch
import solo_gh
import solo_items
import solo_proc
import solo_publish
from atomic import file_lock, write_atomic
from solo_config import (
    CONFIG_PATH,
    MERGE_VALUES,
    Config,
    SoloError,
    has_secret,
    parse_loop_overrides,
    read_cache_text,
    with_loop_overrides,
)
from solo_gh import GhError, open_impl_prs  # noqa: F401  (open_impl_prs is re-exported)
from usage import opencode_db_path

# `skip`: `review-signals` said that no independent review is needed; `reviewed`: it was done
REVIEW_STATES = ("skip", "reviewed")


@dataclass
class LoopRun:
    id: str
    started: str
    processed: int = 0
    tried: list[str] = field(default_factory=list)
    consecutive_failures: int = 0
    merged: list[str] = field(default_factory=list)
    handed_over: list[dict] = field(
        default_factory=list
    )  # {"id", "url"}: checked by `merge --check-only`, left for a person to merge
    failed: list[dict] = field(default_factory=list)  # {"id", "reason", "pr"}
    stop: str | None = None
    refusals: dict[str, str] = field(
        default_factory=dict
    )  # item -> why `merge` refused it
    overrides: dict[str, int] = field(
        default_factory=dict
    )  # numeric `[loop]` values given to `loop start`, valid for this run only
    merge_override: str | None = (
        None  # `loop start merge=auto|never`; "auto" also needs origin's permission
    )
    start_cost_usd: float | None = (
        None  # the session's estimated cost when the run started
    )
    category: str | None = None  # `loop start --category`: only items of it are picked
    notes: list[dict] = field(
        default_factory=list
    )  # {"id", "kind", "text"}: things noticed during the run (see NOTE_KINDS)
    merge_mode: str = (
        "merge"  # "merge" or "handoff": fixed by `loop start` from `[loop] merge`
    )
    deadline: str | None = (
        None  # no item is started from this time on (ISO, with its UTC offset)
    )
    flow_run: str | None = (
        None  # `loop start --flow-run`: `--run` takes this id of the flow run too
    )
    reviews: dict[str, str] = field(
        default_factory=dict
    )  # item -> one of REVIEW_STATES: `merge --run` merges no item without one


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
    write_atomic(
        d / f"{run.id}.json", json.dumps(asdict(run), ensure_ascii=False, indent=2)
    )


def _record_of_flow_run(d: Path, flow_run: str) -> str | None:
    """The id of the record that `loop start --flow-run` bound to `flow_run`, or None."""
    for path in d.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # a broken record of another run must not break this one
        if isinstance(data, dict) and data.get("flow_run") == flow_run:
            return path.stem
    return None


def load_run(cfg: Config, run_id: str | None) -> LoopRun:
    """The record with this id, or of this flow run; without an id, the latest record."""
    d = _runs_dir(cfg)
    if run_id is None:
        names = sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []
        if not names:
            raise SoloError("no loop run found (run `deskil solo loop start`)")
        run_id = names[-1]
    else:
        check_run_id(run_id)
    path = d / f"{run_id}.json"
    if not path.is_file():
        record = _record_of_flow_run(d, run_id)
        if record is None:
            raise SoloError(f"unknown loop run: {run_id}")
        path = d / f"{record}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return LoopRun(**data)
    except (OSError, ValueError, TypeError) as exc:
        raise SoloError(f"corrupt loop record: {path} ({exc})") from exc


RECORD_LOCK_TIMEOUT = 120


@contextlib.contextmanager
def record_lock(cfg: Config, run_id: str) -> Iterator[None]:
    """Only one process at a time reads, changes and writes the record of a run."""
    with file_lock(_runs_dir(cfg) / f"{run_id}.lock", RECORD_LOCK_TIMEOUT):
        yield


@contextlib.contextmanager
def updating(cfg: Config, run_id: str | None) -> Iterator[LoopRun]:
    """The record as it is now, saved after the block: hold it only for the change itself."""
    run_id = load_run(cfg, run_id).id
    with record_lock(cfg, run_id):
        run = load_run(cfg, run_id)
        yield run
        save_run(cfg, run)


def effective_config(cfg: Config, run: LoopRun) -> Config:
    """The config with the `[loop]` overrides of the run applied (the file is not changed)."""
    return with_loop_overrides(cfg, run.overrides)


# --- wall-clock limit of one run ---

DEADLINE_KEYS = ("max_minutes", "until")
MAX_MINUTES = 10080  # one week


def _split_deadline_words(words: list[str]) -> tuple[list[str], dict[str, str]]:
    """Take `max_minutes=` and `until=` out of the words of `loop start`: they are not `[loop]` keys."""
    rest: list[str] = []
    found: dict[str, str] = {}
    for word in words:
        key, sep, text = word.partition("=")
        key = key.strip()
        if not sep or key not in DEADLINE_KEYS:
            rest.append(word)
            continue
        if key in found:
            raise SoloError(f"{key} is given twice")
        found[key] = text.strip()
    return rest, found


def _split_merge_words(words: list[str]) -> tuple[list[str], str | None]:
    """Take `merge=` out of the words of `loop start`: its value is not a number."""
    rest: list[str] = []
    found: str | None = None
    for word in words:
        key, sep, text = word.partition("=")
        if not sep or key.strip() != "merge":
            rest.append(word)
            continue
        if found is not None:
            raise SoloError("loop.merge is given twice")
        found = text.strip()
        if found not in MERGE_VALUES:
            raise SoloError(
                f"loop.merge must be one of {', '.join(MERGE_VALUES)} (got {found!r})"
            )
    return rest, found


def _deadline(
    given: dict[str, str], now: datetime.datetime
) -> datetime.datetime | None:
    """The earliest time that `given` asks for (`now` is local time), or None without a limit."""
    times: list[float] = []
    if "max_minutes" in given:
        text = given["max_minutes"]
        if not re.fullmatch(r"[0-9]+", text):
            raise SoloError(f"max_minutes must be an integer (got {text!r})")
        # the length is checked first: int() refuses a very long string
        digits = text.lstrip("0")
        if not digits or len(digits) > 5 or int(digits) > MAX_MINUTES:
            raise SoloError(f"max_minutes must be between 1 and {MAX_MINUTES}")
        times.append(now.timestamp() + int(digits) * 60)
    if "until" in given:
        text = given["until"]
        match = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])", text)
        if not match:
            raise SoloError(f"until must be a local time as HH:MM (got {text!r})")
        target = now.replace(
            hour=int(match[1]), minute=int(match[2]), second=0, microsecond=0
        )
        if target <= now:  # already past (or now): that time tomorrow
            target += datetime.timedelta(days=1)
        times.append(target.timestamp())
    if not times:
        return None
    return datetime.datetime.fromtimestamp(min(times)).astimezone()


def format_deadline(deadline: str) -> str:
    """A stored deadline with its date, for people."""
    return datetime.datetime.fromisoformat(deadline).strftime("%Y-%m-%d %H:%M:%S %z")


def start_run(
    cfg: Config,
    now: datetime.datetime,
    overrides: list[str] | None = None,
    category: str | None = None,
    flow_run: str | None = None,
) -> LoopRun:
    """Create a run record, or refuse to start on unpublished backlog or config changes.

    Other uncommitted changes are allowed: the items are implemented in their own worktrees.

    `overrides` are `key=value` words that replace numeric `[loop]` values for this run only;
    `max_minutes=N` and `until=HH:MM` among them set the deadline of the run instead, and
    `merge=auto` / `merge=never` replaces `[loop] merge` for this run. `merge=auto` on a config
    that says "never" needs `[loop] allow_merge_override = true`.
    `flow_run` is the id of the flow run that drives the loop: `--run` accepts it for this record.
    """
    if flow_run is not None:
        check_run_id(flow_run)
    words, limits = _split_deadline_words(overrides or [])
    words, merge_override = _split_merge_words(words)
    given = parse_loop_overrides(words)
    deadline = _deadline(limits, now)
    if category is not None and category not in cfg.categories:
        raise SoloError(
            f"unknown category: {category} (declared: {', '.join(cfg.categories)})"
        )
    cfg = with_loop_overrides(cfg, given)
    if _bad_max_items(cfg):
        raise SoloError(
            f"loop.max_items must be between 1 and 100 (it is {cfg.loop.get('max_items')})"
        )
    in_backlog, _others = solo_branch.split_dirty(cfg)
    if in_backlog:
        hint = ""
        if solo_branch.CONFIG_PATH.as_posix() in in_backlog:
            hint = (
                " (publish refuses a change to .solo/config.toml beyond the tuning keys: "
                "that needs a pull request made by hand)"
            )
        raise SoloError(
            "the working tree has unpublished backlog changes "
            f"({', '.join(in_backlog[:3])}): run `deskil solo publish` first{hint}"
        )
    unpushed = solo_branch.unpublished_backlog_commits(cfg)
    if unpushed:
        default = solo_publish.default_branch(cfg.root)
        raise SoloError(
            f"local commits change the backlog or the config and are not on origin/{default} "
            f"({', '.join(solo_branch.shortened(unpushed))}): the loop reads origin and would ignore them. "
            "Get them onto origin (for example through a pull request) or drop them, "
            "then start again"
        )
    _check_config_matches_origin(cfg)
    # The config is now known to be the one of origin's default branch.
    merge = merge_override or cfg.loop.get("merge")
    if (
        merge == "auto"
        and cfg.loop.get("merge") == "never"
        and cfg.loop.get("allow_merge_override") is not True
    ):
        raise SoloError(
            'merge=auto is not allowed: the config says loop.merge = "never" and does not '
            "set loop.allow_merge_override = true (a person sets it on the default branch "
            "through a pull request)"
        )
    run_id = now.strftime("%Y%m%d-%H%M%S")
    existing = (
        {p.stem for p in _runs_dir(cfg).glob("*.json")}
        if _runs_dir(cfg).is_dir()
        else set()
    )
    # one record per flow run, and no flow run id that already names a record
    if flow_run is not None and (
        flow_run in existing or _record_of_flow_run(_runs_dir(cfg), flow_run)
    ):
        raise SoloError(f"the flow run already has a loop record: {flow_run}")
    n = 1
    base = run_id
    while run_id in existing:
        n += 1
        run_id = f"{base}-{n}"
    run = LoopRun(
        id=run_id,
        started=now.isoformat(timespec="seconds"),
        overrides=given,
        start_cost_usd=read_cost(now.timestamp())[0],
        category=category,
        merge_mode="handoff" if merge == "never" else "merge",
        merge_override=merge_override,
        deadline=deadline.isoformat(timespec="seconds") if deadline else None,
        flow_run=flow_run,
    )
    save_run(cfg, run)
    return run


def _check_config_matches_origin(cfg: Config) -> None:
    """Fetch, and refuse when the config file differs from the one on origin's default branch.

    The loop takes its limits from this checkout, but the items and the checks of a merge from
    origin: a run must not mix two versions of the config.
    """
    solo_publish.git(cfg.root, "fetch", "origin")
    default = solo_publish.default_branch(cfg.root)
    path = CONFIG_PATH.as_posix()
    # Same as the raw bytes, or as what `git add` would store: the first covers a config committed
    # with CRLF (the filters turn it into LF), the second a checkout that converted LF to CRLF
    ours = [
        solo_publish.git(cfg.root, "hash-object", *opts, "--", path)
        .stdout.decode()
        .strip()
        for opts in ([], ["--no-filters"])
    ]
    # None (not on origin at all) differs too
    if solo_publish.blob_id(cfg.root, f"origin/{default}", f"./{path}") not in ours:
        raise SoloError(
            f"{path} differs from the one on origin/{default}: run `deskil solo sync` "
            "to bring this checkout up to date, or get your version onto "
            f"{default} (for example through a pull request), then start again"
        )


def _bad_max_items(cfg: Config) -> bool:
    value = cfg.loop.get("max_items")
    return not (type(value) is int and 1 <= value <= 100)


def origin_items(cfg: Config) -> list[solo_items.Item]:
    """The items on `origin/<default branch>`, as the loop must see them (not the working tree)."""
    default = solo_publish.default_branch(cfg.root)
    base = f"origin/{default}"
    rel = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    lines: list[str] = []
    for sub in (rel, f"{rel}/{solo_items.ARCHIVE_DIR}"):
        # -z: without it git quotes a non-ASCII path
        res = solo_publish.git(
            cfg.root, "ls-tree", "--name-only", "-z", base, f"{sub}/"
        )
        lines += res.stdout.decode().split("\0")
    items: list[solo_items.Item] = []
    prefix = cfg.id_prefix
    for line in lines:
        name = line.rsplit("/", 1)[-1]
        if not (name.startswith(f"{prefix}-") and name.endswith(".md")):
            continue
        if not name[len(prefix) + 1 : -3].isdigit():
            continue
        blob = solo_publish.git(cfg.root, "show", f"{base}:{line}")
        try:
            text = blob.stdout.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SoloError(f"{line} is not valid UTF-8: {exc}") from exc
        items.append(solo_items.parse_item(Path(line), text))
    items.sort(key=lambda i: int(i.id.rsplit("-", 1)[1]))
    return items


def finish(cfg: Config) -> str:
    """Bring the checkout to `origin/<default branch>`, or change nothing and say why.

    An item branch is left by detaching (that works where `git switch <default>` does not, in a
    worktree while another checkout holds the default branch; the branch is kept). Any other
    checkout is only fast-forwarded. Uncommitted changes stay as they are: when git would have to
    overwrite one, nothing is changed. Returns what happened.
    """
    try:
        branch: str | None = solo_branch.current_branch(cfg)
    except SoloError:
        branch = None
    name = branch or "a detached HEAD"
    default = solo_publish.default_branch(cfg.root)
    # before anything can fail: the report reads origin, whatever happens to the checkout
    solo_publish.git(cfg.root, "fetch", "origin")
    base = f"origin/{default}"
    item_branch = bool(branch and solo_gh.item_branch_re(cfg).match(branch))
    if not item_branch:
        if solo_branch.is_ancestor(cfg, base, "HEAD"):
            return "up to date"
        if not solo_branch.is_ancestor(cfg, "HEAD", base):
            return f"stayed on {name}: HEAD and {base} have diverged"
    deleted = solo_branch.deleted_overlap(cfg, base)
    if deleted:
        return (
            f"stayed on {name}: moving to {base} would restore deleted files "
            f"({', '.join(deleted[:3])})"
        )
    if item_branch:
        try:
            solo_branch.switch(cfg, f"cannot detach at {base}", "--detach", base)
        except SoloError as exc:
            # a failing post-checkout hook fails `switch` after HEAD has moved
            head = solo_publish.git(
                cfg.root, "symbolic-ref", "--short", "-q", "HEAD", check=False
            )
            if head.stdout.decode().strip() != branch:
                raise
            return f"stayed on {name}: {exc}"
        return f"detached at {base} (was {branch})"
    try:
        return solo_branch.fast_forward(cfg, base)
    except SoloError as exc:
        return f"stayed on {name}: {exc}"


# --- item worktrees ---


def _shown(cfg: Config, text: object) -> str:
    """`text` with the checkout's own absolute path left out: it can reach a pull request."""
    return str(text).replace(f"{cfg.root}{os.sep}", "").replace(str(cfg.root), ".")


def check_run_id(run_id: str) -> None:
    """A run id becomes part of a path: accept a plain name only."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run_id) or ".." in run_id:
        raise SoloError(f"not a valid run id: {run_id}")


def _worktree_path(cfg: Config, item_id: str, run_id: str) -> Path:
    """`.solo/cache/loop/<run>/<ID>`, after checking both ids and that no part is a link."""
    solo_branch.check_item_id(cfg, item_id)
    run_id = load_run(cfg, run_id).id  # the directory is named after the record
    check_run_id(run_id)  # the id is read from the record file, not from the caller
    path = cfg.root
    for part in (".solo", "cache", "loop", run_id, item_id):
        path = path / part
        if path.is_symlink():
            raise SoloError(f"refusing to work through a symlink: {_shown(cfg, path)}")
    return path


def add_worktree(cfg: Config, item_id: str, run_id: str) -> Path:
    """A detached worktree of origin's default branch for one item of a run."""
    path = _worktree_path(cfg, item_id, run_id)
    if path.exists():
        raise SoloError(f"already exists: {_shown(cfg, path)}")
    default = solo_publish.default_branch(cfg.root)
    solo_publish.git(cfg.root, "fetch", "origin")
    path.parent.mkdir(parents=True, exist_ok=True)
    solo_publish.git(
        cfg.root, "worktree", "add", "--detach", str(path), f"origin/{default}"
    )
    # Without its own config, `solo -C` would walk up and work on this checkout.
    config = path / CONFIG_PATH
    if config.is_symlink() or not config.is_file():
        solo_publish.git(cfg.root, "worktree", "remove", "--force", str(path))
        raise SoloError(
            f"origin/{default} has no {CONFIG_PATH.as_posix()}: no worktree was made"
        )
    try:
        solo_branch.copy_included(cfg, path)
    except SoloError as exc:
        solo_publish.git(cfg.root, "worktree", "remove", "--force", str(path))
        raise SoloError(_shown(cfg, exc)) from exc
    return path


def remove_worktree(cfg: Config, item_id: str, run_id: str) -> str:
    """Remove the item's worktree (the branch stays), keeping uncommitted work as a WIP commit.

    Raises, and keeps the worktree, when that commit cannot be made.
    """
    path = _worktree_path(cfg, item_id, run_id)
    if not path.exists():
        solo_publish.git(cfg.root, "worktree", "prune", check=False)
        return f"no worktree: {_shown(cfg, path)}"
    # A broken worktree makes git walk up: it must never commit in another checkout.
    res = solo_publish.git(path, "rev-parse", "--show-toplevel", check=False)
    top = res.stdout.decode().strip()
    if res.returncode != 0 or Path(top).resolve() != path.resolve():
        raise SoloError(
            f"kept {_shown(cfg, path)}: git does not see it as a worktree of its own"
        )
    inside = replace(
        cfg, root=path, backlog_dir=path / cfg.backlog_dir.relative_to(cfg.root)
    )
    on_branch = solo_publish.git(path, "symbolic-ref", "-q", "HEAD", check=False)
    if on_branch.returncode != 0:
        default = solo_publish.default_branch(cfg.root)
        if not solo_branch.is_ancestor(inside, "HEAD", f"origin/{default}"):
            raise SoloError(
                f"kept {_shown(cfg, path)}: its detached HEAD has commits on no branch"
            )
    saved = None
    try:
        if solo_branch.dirty_entries(inside):
            saved = solo_branch.wip_commit(inside, item_id)
    except SoloError as exc:
        raise SoloError(
            _shown(cfg, f"kept {path} (uncommitted changes): {exc}")
        ) from exc
    solo_publish.git(cfg.root, "worktree", "remove", "--force", str(path))
    if saved:
        return f"removed with a WIP commit on {saved}: {_shown(cfg, path)}"
    return f"removed: {_shown(cfg, path)}"


def _rejected_count(cfg: Config) -> int:
    """The `rejected/*.md` files on origin's default branch (the local ones if it cannot be read)."""
    rejected = cfg.backlog_dir / "rejected"
    try:
        default = solo_publish.default_branch(cfg.root)
        res = solo_publish.git(
            cfg.root,
            "ls-tree",
            "--name-only",
            "-z",
            f"origin/{default}",
            f"{rejected.relative_to(cfg.root).as_posix()}/",
        )
    except SoloError:
        return len(list(rejected.glob("*.md"))) if rejected.is_dir() else 0
    return sum(name.endswith(b".md") for name in res.stdout.split(b"\0"))


def report(cfg: Config, run: LoopRun) -> str:
    """What the run did: merged and failed items, why it stopped, and the (manual) conditions left."""
    lines = [f"loop run {run.id}: {run.processed} item(s) processed"]
    if run.category:
        lines.append(f"category: {run.category}")
    overrides = [f"{k}={v}" for k, v in run.overrides.items()]
    if run.merge_override:
        overrides.append(f"merge={run.merge_override}")
    if overrides:
        lines.append("overrides: " + ", ".join(overrides))
    if run.deadline:
        lines.append(f"deadline: {format_deadline(run.deadline)}")
    lines.append("merged: " + (", ".join(run.merged) if run.merged else "none"))
    if run.merge_mode == "handoff" or run.handed_over:
        lines.append("handed over (pull requests left open for a person to merge):")
        lines += [f"  {h['id']}: {h['url']}" for h in run.handed_over] or ["  none"]
    recorded = {*run.merged, *(h["id"] for h in run.handed_over)}
    recorded |= {f["id"] for f in run.failed}
    lost = [i for i in run.tried if i not in recorded]
    if lost:
        lines.append("no result recorded (or still running): " + ", ".join(lost))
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
    lines += _notes_lines(run)
    rejected = cfg.backlog_dir / "rejected"
    count = _rejected_count(cfg)
    if count:
        lines.append(
            f"rejected findings: {count} "
            f"({rejected.relative_to(cfg.root).as_posix()}/; see the triage skill)"
        )
    try:
        items = origin_items(cfg)
    except SoloError:
        items = solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    pending = solo_items.pending_manual(items)
    if pending:
        lines.append(
            "unchecked (manual) conditions "
            "(after trying one: deskil solo check <ID> <n>):"
        )
        lines += [f"  {i.id} #{c.index}: {c.text}" for i, c in pending]
    return "\n".join(lines)


# --- rate limits (from the status line input) ---

RATE_LIMIT_MAX_AGE = 1800  # seconds; an older reading is not trusted
COST_KEYS = ("cost_usd", "cost_saved_at", "session_id")
WINDOWS = ("five_hour", "seven_day")
OPENCODE_API_TIMEOUT = 30  # seconds for `opencode api get`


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
    record: dict = {"saved_at": now, "rate_limits": limits}
    try:  # keep the cost the mod saved: the status line input does not carry it
        old = json.loads(path.read_text(encoding="utf-8"))
        for key in COST_KEYS:
            if key in old:
                record[key] = old[key]
    except (OSError, ValueError, TypeError):
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, json.dumps(record), follow_symlinks=False)
    except OSError:
        return False
    return True


def _opencode_remaining(root: Path) -> Remaining:
    """The percent left per window from opencode's usage API (`opencode api get`)."""
    argv = [
        "opencode",
        "api",
        "get",
        "/api/experimental/usage/limits",
        "--param",
        f"location={root}",
    ]
    try:
        res = solo_proc.run(argv, cwd=root, timeout=OPENCODE_API_TIMEOUT, text=True)
    except solo_proc.ProcError as exc:
        return Remaining(None, None, f"opencode usage limits are unavailable: {exc}")
    if res.returncode != 0:
        detail = res.stderr.strip() or f"exit code {res.returncode}"
        return Remaining(None, None, f"opencode usage limits are unavailable: {detail}")
    try:
        payload = json.loads(res.stdout)
    except ValueError:
        return Remaining(None, None, "opencode usage limits returned unreadable JSON")
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return Remaining(
            None,
            None,
            "opencode usage limits returned no data (not signed in?)",
        )
    go = data.get("go")
    if not isinstance(go, dict):
        return Remaining(
            None,
            None,
            "opencode usage limits have no Go plan (the usage limits are ignored)",
        )
    limited_all = data.get("limited") is True or go.get("limited") is True
    left: dict[str, float | None] = {}
    missing: list[str] = []
    for window, key in (("five_hour", "rolling"), ("seven_day", "weekly")):
        entry = go.get(key)
        if not isinstance(entry, dict):
            left[window] = None
            missing.append(window)
            continue
        percent = entry.get("percent")
        if limited_all or entry.get("limited") is True:
            left[window] = 0.0
        elif isinstance(percent, (int, float)) and not isinstance(percent, bool):
            left[window] = round(100.0 - float(percent), 1)
        else:
            left[window] = None
            missing.append(window)
    warning = (
        f"opencode usage limits have no value for {', '.join(missing)}"
        if missing
        else None
    )
    return Remaining(left["five_hour"], left["seven_day"], warning)


def read_remaining(now: float, root: Path | None = None) -> Remaining:
    """The percent left per window; None (with a warning) when unknown, missing or stale.

    With `OPENCODE_SESSION_ID` (and no `CLAUDE_CODE_SESSION_ID`) the limits come from opencode's
    usage API for the project at `root` instead of the status line reading.
    """
    if not os.environ.get("CLAUDE_CODE_SESSION_ID") and os.environ.get(
        "OPENCODE_SESSION_ID"
    ):
        return _opencode_remaining(root or Path.cwd())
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


def _opencode_cost(session: str) -> tuple[float | None, str | None]:
    """The session's cost in USD from opencode's database, with its descendant sessions."""
    path = opencode_db_path()
    if not path.is_file():
        return None, f"opencode: no database at {path}: the cost limit is ignored"
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return (
            None,
            f"opencode: cannot read {path}: {exc}: the cost limit is ignored",
        )
    try:
        row = con.execute(
            """
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM session_v2 WHERE id = ?
                UNION
                SELECT s.id FROM session_v2 s JOIN tree t ON s.parent_id = t.id
            )
            SELECT COUNT(*), COALESCE(SUM(s.cost), 0)
            FROM tree t JOIN session_v2 s ON s.id = t.id
            """,
            (session,),
        ).fetchone()
    except sqlite3.Error as exc:
        return (
            None,
            f"opencode: cannot read {path}: {exc}: the cost limit is ignored",
        )
    finally:
        con.close()
    count, total = row if row is not None else (0, 0)
    if not count:
        return (
            None,
            f"opencode: session {session} is not in {path}: the cost limit is ignored",
        )
    usd = float(total)
    if not math.isfinite(usd) or usd <= 0:
        return (
            None,
            (
                f"opencode: the cost of session {session} is {usd:g} USD (a free model"
                " or no pricing): the cost limit is ignored"
            ),
        )
    return usd, None


def read_cost(now: float) -> tuple[float | None, str | None]:
    """`(estimated cost in USD, None)`, or `(None, warning)` when unknown, stale or of another session.

    With `OPENCODE_SESSION_ID` (and no `CLAUDE_CODE_SESSION_ID`) the cost is read from
    `opencode.db` instead of the file the solo mod saves.
    """
    mine = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not mine:
        opencode_session = os.environ.get("OPENCODE_SESSION_ID")
        if opencode_session:
            return _opencode_cost(opencode_session)
        return None, "CLAUDE_CODE_SESSION_ID is not set: the cost limit is ignored"
    path = rate_limits_path()
    if not path.is_file():
        return None, "no cost reading yet (the solo mod saves it)"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if "cost_usd" not in data:
            return (
                None,
                "the saved reading has no cost (the session has no cost ledger)",
            )
        if data.get("session_id") != mine:  # a concurrent session wrote the reading
            return (
                None,
                (
                    "the cost reading is of another session (the file is shared, so"
                    " the last writer owns it; this may be intermittent):"
                    " the cost limit is ignored"
                ),
            )
        usd = data["cost_usd"]
        saved_at = float(data["cost_saved_at"])
        if type(usd) not in (int, float) or not math.isfinite(usd):
            raise TypeError("cost_usd")
    except (OSError, ValueError, KeyError, TypeError):
        return None, f"cost reading is unreadable: {path}"
    if now - saved_at > RATE_LIMIT_MAX_AGE:
        return None, "cost reading is stale (older than 30 minutes)"
    return float(usd), None


# --- loop next ---


def next_item(
    cfg: Config,
    run: LoopRun,
    now: float,
    warn: Callable[[str], object] = lambda m: sys.stderr.write(m + "\n"),
    module: str | None = None,
) -> tuple[str | None, str]:
    """A wave of one item: `(ID, "")`, or `(None, "<code>: <message>")`."""
    ids, message = next_wave(cfg, run, now, warn, module, limit=1)
    return (ids[0] if ids else None), message


def next_wave(
    cfg: Config,
    run: LoopRun,
    now: float,
    warn: Callable[[str], object] = lambda m: sys.stderr.write(m + "\n"),
    module: str | None = None,
    limit: int | None = None,
) -> tuple[list[str], str]:
    """`(IDs, "")` for the items to work on together, or `([], "<code>: <message>")` to stop.

    A stop is written to the run record. Anything uncertain (gh or git fails) stops the loop.
    """

    def stop(code: str, message: str) -> tuple[list[str], str]:
        run.stop = f"{code}: {message}"
        save_run(cfg, run)
        return [], run.stop

    loop = effective_config(cfg, run).loop
    if run.consecutive_failures >= int(loop["max_consecutive_failures"]):
        return stop("failures", f"{run.consecutive_failures} failures in a row")
    if run.processed >= int(loop["max_items"]):
        return stop("max-items", f"{run.processed} item(s) processed")
    if (
        run.deadline
        and now >= datetime.datetime.fromisoformat(run.deadline).timestamp()
    ):
        return stop("deadline", f"{format_deadline(run.deadline)} has passed")
    remaining = read_remaining(now, cfg.root)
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
    max_cost = loop.get("max_cost_usd")
    if max_cost is not None:  # an estimate (not a bill); unset means no cost limit
        cost, cost_warning = read_cost(now)
        if cost_warning is None and run.start_cost_usd is None:
            cost_warning = (
                "no cost reading when the loop started: the cost limit is ignored"
            )
        if cost_warning:
            warn(f"solo: warning: {cost_warning}")
        elif cost is not None and run.start_cost_usd is not None:
            spent = cost - run.start_cost_usd
            if spent >= float(max_cost):  # type: ignore[arg-type]
                return stop(
                    "cost",
                    f"estimated cost since the loop started is {spent:.2f} USD "
                    f"(maximum {max_cost} USD)",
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
    avoided = solo_items.open_pr_modules(items, prs)
    candidates = [
        i
        for i in items
        if i.status == "ready"
        and not solo_items.blocked_by(items, i)
        and i.id not in run.tried
        and i.id not in with_pr
        and not solo_items.clashes_with(i, avoided)
        and solo_items.in_module(i, module)
        and solo_items.in_category(i, run.category)
    ]
    if int(loop["parallel"]) > 1:
        # nested paths count as overlapping an open pull request, the first item included
        candidates = [i for i in candidates if not _overlaps(cfg, i.modules, avoided)]
    if not candidates:
        return stop("no-ready", "no ready item can be implemented now")
    candidates.sort(key=lambda i: (i.priority or "~", int(i.id.rsplit("-", 1)[1])))
    size = min(
        int(loop["parallel"]),
        int(loop["max_open_prs"]) - len(prs),
        int(loop["max_items"]) - run.processed,
        *([] if limit is None else [limit]),
    )
    chosen = _wave(cfg, candidates, avoided, size)
    run.tried += chosen
    save_run(cfg, run)
    return chosen, ""


def _runs_beside(cfg: Config, item: solo_items.Item) -> bool:
    """Marked `parallel` and inside declared modules; any other item is worked on alone."""
    return (
        item.parallel
        and bool(item.modules)
        and all(m in cfg.modules for m in item.modules)
    )


def _overlaps(cfg: Config, names: list[str], used: set[str]) -> bool:
    """Whether a module of `names` is in `used`, or holds or is held by the path of one."""

    def parts(name: str) -> tuple[str, ...]:
        return PurePosixPath(cfg.modules[name].path).parts  # "." is (): it holds all

    for a in names:
        for b in used:
            if a == b:
                return True
            if a in cfg.modules and b in cfg.modules:
                x, y = parts(a), parts(b)
                if x[: len(y)] == y[: len(x)]:
                    return True
    return False


def _wave(
    cfg: Config, candidates: list[solo_items.Item], avoided: set[str], size: int
) -> list[str]:
    """The first candidate (by priority), plus later ones that can run beside it."""
    head = candidates[0]
    chosen = [head.id]
    if not _runs_beside(cfg, head):
        return chosen
    used = avoided | set(head.modules)
    for item in candidates[1:]:
        if len(chosen) >= size:
            break
        if _runs_beside(cfg, item) and not _overlaps(cfg, item.modules, used):
            chosen.append(item.id)
            used |= set(item.modules)
    return chosen


# --- loop fail ---


def _gh_plain(cfg: Config, *args: str) -> subprocess.CompletedProcess[str]:
    return solo_proc.run_gh(cfg.root, *args)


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
    pattern = solo_gh.item_branch_re(cfg, item_id)
    found: dict[str, bool] = {}  # branch -> local only
    for ref in res.stdout.decode().split():
        remote = ref.startswith("origin/")
        name = ref.removeprefix("origin/")
        if pattern.match(name):
            found[name] = found.get(name, True) and not remote
    ranked = sorted(
        found,
        key=lambda n: int(pattern.match(n).group("n") or "1"),
        reverse=True,
    )
    for name in ranked:
        ref = name if found[name] else f"origin/{name}"
        try:
            if solo_publish.unmerged_commits(cfg, f"origin/{default}", ref):
                return name, found[name]
        except SoloError:
            continue
    return None


def _problem(cfg: Config, action: str, exc: Exception) -> str:
    """A one-line note about a step of `loop fail` that raised."""
    return f"could not {action}: {' '.join(_shown(cfg, exc).split())[:120]}"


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
        # a timeout must not leave here: the URL of the pull request is already known
        if not pr.get("isDraft"):
            try:
                res = _gh_plain(cfg, "pr", "ready", number, "--undo")
                if res.returncode != 0:
                    notes.append(
                        f"could not make the pull request a draft: {(res.stderr or res.stdout).strip()[:120]}"
                    )
            except SoloError as exc:
                notes.append(_problem(cfg, "make the pull request a draft", exc))
        try:
            _gh_plain(
                cfg,
                "pr",
                "comment",
                number,
                "--body",
                f"The loop gave up on {item_id}: {reason}",
            )
        except SoloError as exc:
            notes.append(_problem(cfg, "comment on the pull request", exc))
        return str(pr["url"]), notes
    branch = _find_branch(cfg, item_id, default)
    if branch is None:
        return None, ["no pull request: there is no branch with changes"]
    name, local_only = branch
    if local_only:
        try:
            solo_branch.check_no_copy_in_branch(cfg, name)
        except (SoloError, OSError) as exc:
            return None, [f"did not push {name}: {_shown(cfg, str(exc))}"]
        ref = f"refs/heads/{name}"
        try:
            pushed = solo_publish.git(
                cfg.root, "push", "origin", f"{ref}:{ref}", check=False
            )
        except SoloError as exc:
            return None, [_problem(cfg, f"push {name}", exc)]
        if pushed.returncode != 0:
            return None, [f"could not push {name}"]
    try:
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
    except SoloError as exc:  # the request may have reached GitHub before the timeout
        action = f"create a draft pull request for {name} (it may exist anyway)"
        return None, [_problem(cfg, action, exc)]
    if created.returncode != 0:
        return None, [
            f"could not create a draft pull request: {(created.stderr or created.stdout).strip()[:120]}"
        ]
    return created.stdout.strip().splitlines()[-1], notes


REASON_MAX = 500


def clean_reason(text: str) -> str:
    """A failure reason as one short line of plain text. It is only ever data: never a command."""
    return " ".join(text.split())[:REASON_MAX]


WITHHELD = "(details withheld: they look like they hold a secret)"


def safe_reason(cfg: Config, text: str) -> str:
    """`text` as a failure reason that may be recorded and put on a pull request.

    A text that looks like it holds a secret is replaced; of a refusal of `merge` only the
    name of the check that failed is kept. The whole text is looked at, before it is cut to
    length: a cut secret no longer matches but still leaks its beginning.
    """
    shown = _shown(cfg, text)
    joined = " ".join(shown.split())
    if not (has_secret(shown) or has_secret(joined)):
        return clean_reason(shown)
    if joined.startswith("refused: "):
        # `refused: <check>: <detail>` or `refused: <check> (<detail>)`
        check = re.split(r": | \(", joined.removeprefix("refused: "), maxsplit=1)[0]
        if not has_secret(check):
            return clean_reason(f"refused: {check} {WITHHELD}")
    return f"the reason {WITHHELD}"


def read_reason_file(cfg: Config, path: Path) -> str:
    return clean_reason(read_cache_text(cfg, path, "reason", 20000))


def read_fail_reason_file(cfg: Config, path: Path) -> str:
    """The reason file of `loop fail`: a secret in it must not stop the failure being counted.

    The text is returned unchecked and uncut: pass it to `fail_item`, whose `safe_reason`
    looks at the whole of it before anything is recorded or published.
    """
    return read_cache_text(cfg, path, "reason", 20000, refuse_secret=False)


# --- loop note ---

NOTE_KINDS = ("skipped", "limit", "candidate")


def read_note_file(cfg: Config, path: Path) -> str:
    return read_cache_text(cfg, path, "note", 20000)


def add_note(
    cfg: Config, item_id: str, kind: str, text: str, run_id: str | None
) -> None:
    """Record something noticed while working on an item. The text is data (it came from a
    sub-agent): it is cut to one short line and only ever printed by `report`."""
    if kind not in NOTE_KINDS:
        raise SoloError(
            f"unknown note kind: {kind} (use one of {', '.join(NOTE_KINDS)})"
        )
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", item_id):
        raise SoloError(f"not an item id: {item_id!r}")
    cleaned = clean_reason(text)
    if not cleaned:
        raise SoloError("the note is empty")
    with updating(cfg, run_id) as run:
        run.notes.append({"id": item_id, "kind": kind, "text": cleaned})


# --- review record ---


def record_review(cfg: Config, item_id: str, state: str, run_id: str) -> None:
    with updating(cfg, run_id) as run:
        run.reviews[item_id] = state


def clear_review(cfg: Config, item_id: str, run_id: str) -> None:
    with updating(cfg, run_id) as run:
        run.reviews.pop(item_id, None)


def _notes_lines(run: LoopRun) -> list[str]:
    if not run.notes:
        return []
    lines = ["notes:"]
    for item_id in dict.fromkeys(n["id"] for n in run.notes):
        lines.append(f"  {item_id}:")
        lines += [
            f"    {n['kind']}: {n['text']}" for n in run.notes if n["id"] == item_id
        ]
    candidates = [n for n in run.notes if n["kind"] == "candidate"]
    if candidates:
        lines.append("candidates for the backlog (not added automatically):")
        lines += [f"  {n['id']}: {n['text']}" for n in candidates]
    return lines


def fail_item(
    cfg: Config,
    item_id: str,
    reason: str | None,
    run_id: str | None,
    now: datetime.datetime,
) -> str:
    """Give up on an item: count the failure in the run and park its work as a draft PR.

    The item file is not touched: it stays `ready` on the default branch, so it cannot
    conflict with the `done` version in the parked PR. `next_item` skips an item with an
    open PR, and the reason is on the PR (comment) and in the run record.
    The run is updated before anything is parked, so that the failure is counted (and the
    item is not tried again in this run) even when parking fails or is interrupted. An
    error while parking becomes a note; the URL of the PR is added to the record afterwards.
    """
    run = load_run(cfg, run_id)
    # A recorded refusal is checked again: an older version may have written it unchecked.
    reason = safe_reason(cfg, reason or run.refusals.get(item_id, ""))
    if not reason:
        raise SoloError(
            f"no reason given for {item_id} and `merge` recorded no refusal for it "
            "(use --reason-file)"
        )
    with updating(cfg, run.id) as fresh:
        if item_id not in fresh.tried:
            fresh.tried.append(item_id)
        fresh.failed.append({"id": item_id, "reason": reason, "pr": ""})
        fresh.consecutive_failures += 1
        fresh.processed += 1
    url, notes = None, []
    try:
        default = solo_publish.default_branch(cfg.root)
        try:
            solo_publish.git(cfg.root, "fetch", "origin", check=False)
        except SoloError as exc:  # like a failed fetch: park with the refs at hand
            notes.append(_problem(cfg, "fetch origin", exc))
        url, parked = _park_pr(cfg, item_id, reason, default)
        notes += parked
    except Exception as exc:  # noqa: BLE001 - the failure is recorded: always report it
        notes.append(_problem(cfg, "park the work", exc))
    if url:
        try:
            with updating(cfg, run.id) as fresh:
                # other items of the wave may have failed meanwhile: find this one
                entry = next(f for f in reversed(fresh.failed) if f["id"] == item_id)
                entry["pr"] = url
        except (SoloError, OSError) as exc:
            notes.append(_problem(cfg, "add the pull request to the record", exc))
    out = [f"failed: {item_id}: {reason}"]
    if url:
        out.append(f"draft pull request: {url}")
    out += notes
    return "\n".join(out)
