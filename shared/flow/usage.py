"""Read Claude Code session logs and split token usage by flow state interval.

Standard library only; independent of flow.py.
"""

import json
import os
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from atomic import write_atomic

_SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")
_RUN_ID = re.compile(r"[A-Za-z0-9_-]+")

# (state id, entered at, left at); None means no upper bound.
Interval = tuple[str, datetime | None, datetime | None]


@dataclass
class Bucket:
    input: int = 0
    cache_create: int = 0
    cache_read: int = 0
    output: int = 0
    turns: int = 0
    tool_calls: int = 0
    sub_total: int = 0

    @property
    def total(self) -> int:
        return self.input + self.cache_create + self.cache_read + self.output

    @property
    def all_total(self) -> int:
        return self.total + self.sub_total

    def add(self, other: "Bucket") -> None:
        for name in (
            "input",
            "cache_create",
            "cache_read",
            "output",
            "turns",
            "tool_calls",
            "sub_total",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))


@dataclass
class Turn:
    ts: datetime
    usage: dict
    tool_calls: int
    sub: bool
    # Calls per tool name (names only: never a command, a path or any input).
    tools: dict[str, int] = field(default_factory=dict)


def _parse_time(text: object) -> datetime | None:
    """Parse an ISO timestamp into an aware datetime; None if unreadable."""
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.fromisoformat(text)  # Python 3.11+ accepts a trailing Z
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()  # naive timestamps are treated as local time
    return parsed


def _count(usage: dict, key: str) -> int:
    value = usage.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass
class LogScan:
    """What one pass over a session log found (see scan_log)."""

    turns: list[Turn] = field(default_factory=list)
    span: tuple[datetime, datetime] | None = None
    mentions: list[datetime] = field(default_factory=list)
    waits: list[tuple[datetime, datetime]] = field(default_factory=list)
    pending: dict[str, datetime] = field(default_factory=dict)
    named: set[str] = field(default_factory=set)


def scan_log(
    path: Path,
    run_id: str | None = None,
    agent_ids: Iterable[str] = (),
    *,
    want_turns: bool = True,
    want_span: bool = True,
    want_waits: bool = True,
) -> LogScan:
    """Read one session log once, line by line, and collect everything usage needs.

    - turns: one per assistant message id (see _add_line; `sub` is False);
    - span: earliest and latest record timestamp (all line types);
    - mentions: timestamps of tool_use / tool_result blocks containing `run_id`;
    - waits / pending: closed question or plan waits and calls still open;
    - named: the `agent_ids` that appear anywhere in the log.

    A line is parsed as JSON only when one of the wanted parts can use it. A
    file that cannot be opened gives an empty scan; a read error part-way keeps
    only the mentions found so far.
    """
    scan = LogScan()
    missing = set(agent_ids)
    # One alternation scanned in C, so a line costs one pass, not one per id.
    finder = (
        re.compile("|".join(map(re.escape, sorted(missing, key=len, reverse=True))))
        if missing
        else None
    )
    try:
        f = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return scan
    turns: dict[str, Turn] = {}
    with f:
        try:
            for line in f:
                if finder is not None and missing:
                    hit = set(finder.findall(line)) & missing
                    scan.named |= hit
                    missing -= hit
                use_turn = want_turns and '"assistant"' in line
                use_span = want_span and '"timestamp"' in line
                use_mention = bool(run_id) and run_id in line and "tool_" in line
                # A result matters only while a question or plan call is open.
                use_wait = want_waits and (
                    _has_human_tool(line)
                    or (bool(scan.pending) and '"tool_result"' in line)
                )
                if not (use_turn or use_span or use_mention or use_wait):
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if use_turn:
                    _add_line(turns, entry)
                if use_span:
                    _add_span(scan, entry)
                if use_mention:
                    _add_mention(scan.mentions, entry, run_id or "")
                if use_wait:
                    _add_wait_line(entry, scan.pending, scan.waits)
        except OSError:
            return LogScan(mentions=scan.mentions)
    scan.turns = list(turns.values())
    return scan


def read_turns(path: Path, sub: bool = False) -> list[Turn]:
    """Read one session log into turns, one per assistant message id.

    Same per-id rule as bench/tokens.py: one API response can span several
    lines (one per content block) with the same id, so usage is counted once.
    The first line's timestamp is kept and the last line's usage is used
    (it holds the final output count); tool_use blocks are summed over lines.
    """
    scan = scan_log(path, want_span=False, want_waits=False)
    for turn in scan.turns:
        turn.sub = sub
    return scan.turns


def _as_sub(turns: list[Turn]) -> list[Turn]:
    """Copies of `turns` marked as subagent turns (the originals stay as they are)."""
    return [replace(t, sub=True, tools=dict(t.tools)) for t in turns]


def _add_line(turns: dict[str, Turn], entry: dict) -> None:
    """Fold one parsed log line into `turns` (see read_turns)."""
    if entry.get("type") != "assistant":
        return
    message = entry.get("message")
    if not isinstance(message, dict):
        return
    mid, usage = message.get("id"), message.get("usage")
    if not mid or not isinstance(usage, dict):
        return
    ts = _parse_time(entry.get("timestamp"))
    if ts is None:
        return
    content = message.get("content")
    blocks = content if isinstance(content, list) else []
    uses = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
    names: dict[str, int] = {}
    for b in uses:
        name = b.get("name")
        if isinstance(name, str) and name:
            name = _clip(name)
            names[name] = names.get(name, 0) + 1
    turn = turns.get(mid)
    if turn is None:
        turns[mid] = Turn(
            ts=ts, usage=usage, tool_calls=len(uses), sub=False, tools=names
        )
    else:
        turn.usage = usage
        turn.tool_calls += len(uses)
        for name, n in names.items():
            turn.tools[name] = turn.tools.get(name, 0) + n


# Tools that end only when a person answers. A permission prompt for another
# tool leaves no mark in the log, so it cannot be told from a slow command.
_HUMAN_TOOLS = frozenset({"AskUserQuestion", "ExitPlanMode"})
_HUMAN_NAMES = tuple(sorted(_HUMAN_TOOLS))


def _has_human_tool(line: str) -> bool:
    """Cheap pre-filter: does the raw line name a tool that waits for a person?"""
    for name in _HUMAN_NAMES:
        if name in line:
            return True
    return False


def read_waits(
    path: Path, until: datetime | None = None
) -> list[tuple[datetime, datetime]]:
    """Time spans a session spent waiting for a person: from a question or plan
    call to its result. A result that is not after its call is left out. A call
    that has no result yet is left out too, unless `until` is given: a run that
    is still waiting then counts the call as open until that time.
    """
    return waits_of(scan_log(path, want_turns=False, want_span=False), until)


def waits_of(
    scan: LogScan, until: datetime | None = None
) -> list[tuple[datetime, datetime]]:
    """The waits of a scan, plus the open calls closed at `until` when it is given."""
    waits = list(scan.waits)
    if until is not None:
        waits += [(start, until) for start in scan.pending.values() if until > start]
    return waits


def _add_wait_line(
    entry: dict, pending: dict[str, datetime], waits: list[tuple[datetime, datetime]]
) -> None:
    """Fold one parsed log line into `pending` calls and finished `waits`."""
    ts = _parse_time(entry.get("timestamp"))
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if ts is None or not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict):
            continue
        kind, tool_id = block.get("type"), block.get("id") or block.get("tool_use_id")
        if not isinstance(tool_id, str):
            continue
        if kind == "tool_use" and block.get("name") in _HUMAN_TOOLS:
            pending[tool_id] = ts
        elif kind == "tool_result" and tool_id in pending:
            start = pending.pop(tool_id)
            if ts > start:
                waits.append((start, ts))


def find_session_log(session_id: str, projects_dir: Path | None = None) -> Path | None:
    """Find <projects_dir>/*/<session_id>.jsonl; None if absent or id is unsafe."""
    if not _SESSION_ID.fullmatch(session_id or ""):
        return None
    if projects_dir is None:
        config = os.environ.get("CLAUDE_CONFIG_DIR")
        base = Path(config) if config else Path.home() / ".claude"
        projects_dir = base / "projects"
    return next(iter(projects_dir.glob(f"*/{session_id}.jsonl")), None)


def agent_logs(main_log: Path) -> list[Path]:
    """Subagent logs next to a main log: <id>/subagents/agent-*.jsonl, sorted."""
    return sorted((main_log.with_suffix("") / "subagents").glob("agent-*.jsonl"))


def agent_span(path: Path) -> tuple[datetime, datetime] | None:
    """Earliest and latest record timestamp of an agent log (all line types).

    Unlike the turns, this includes user lines (the prompt, tool results), so
    a one-turn agent still has a real duration. None if no line has a readable
    timestamp.
    """
    return scan_log(path, want_turns=False, want_waits=False).span


def _add_span(scan: LogScan, entry: dict) -> None:
    """Widen the span of `scan` by the timestamp of one parsed log line."""
    ts = _parse_time(entry.get("timestamp"))
    if ts is None:
        return
    first, last = scan.span or (ts, ts)
    scan.span = (min(first, ts), max(last, ts))


def mentions_run(path: Path, run_id: str) -> list[datetime]:
    """Timestamps of the tool_use / tool_result blocks in a log that contain run_id.

    Only tool blocks count (not plain text), since the driver of a run is the
    agent that calls `deskil flow ... <run_id>` and reads its output.
    """
    scan = scan_log(path, run_id, want_turns=False, want_span=False, want_waits=False)
    return scan.mentions


def _add_mention(found: list[datetime], entry: dict, run_id: str) -> None:
    """Add the timestamp of one parsed log line if a tool block of it holds run_id."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    ts = _parse_time(entry.get("timestamp"))
    if ts is None or not isinstance(content, list):
        return
    if any(
        isinstance(b, dict)
        and b.get("type") in ("tool_use", "tool_result")
        and run_id in json.dumps(b)
        for b in content
    ):
        found.append(ts)


def select_logs(main_log: Path, run_id: str) -> tuple[Path, list[Path]]:
    """Pick the driver log of a run and the subagent logs that belong to it.

    The driver is the log with the most tool blocks containing run_id, among the
    session log and its subagent logs. When the driver is a subagent, the
    session log is not counted. Subagents of the driver are those whose id
    appears in the driver log (the launch result names it); if no candidate is
    named there, those that started while the driver was handling the run.
    Without any mention of run_id, the session log is the driver and every
    subagent log counts (the older behaviour).
    """
    driver, subs, _ = scan_logs(main_log, run_id)
    return driver, subs


def scan_logs(
    main_log: Path, run_id: str
) -> tuple[Path, list[Path], dict[Path, LogScan]]:
    """select_logs, plus the scan of every log (each file is read once)."""
    candidates = agent_logs(main_log)
    ids = {p: p.stem.removeprefix("agent-") for p in candidates}
    # The span of the session log is never used: only subagent spans are compared.
    scans = {main_log: scan_log(main_log, run_id, ids.values(), want_span=False)}
    for p in candidates:
        scans[p] = scan_log(p, run_id, ids.values())
    driver = main_log
    best = len(scans[main_log].mentions)
    for p in candidates:
        if len(scans[p].mentions) > best:
            driver, best = p, len(scans[p].mentions)
    if best == 0:
        return main_log, candidates, scans
    others = [p for p in candidates if p != driver]
    named = [p for p in others if ids[p] in scans[driver].named]
    if named:
        return driver, named, scans
    mentions = scans[driver].mentions
    window = (min(mentions), max(mentions))
    inside = []
    for p in others:
        span = scans[p].span
        if span is not None and window[0] <= span[0] <= window[1]:
            inside.append(p)
    return driver, inside, scans


_NAME_MAX = 60


def _clip(name: str) -> str:
    """Cut a display name to _NAME_MAX characters, ending with an ellipsis."""
    return name if len(name) <= _NAME_MAX else name[: _NAME_MAX - 1] + "…"


def agent_name(log: Path) -> str:
    """Display name of a subagent: meta description, else agentType, else file stem.

    Reads agent-<id>.meta.json next to the log; a missing or invalid file just
    falls back to the stem. Long names are cut to 60 characters with an ellipsis.
    """
    meta: object = None
    try:
        meta = json.loads(
            log.with_name(f"{log.stem}.meta.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        meta = None
    name = ""
    if isinstance(meta, dict):
        for key in ("description", "agentType"):
            value = meta.get(key)
            if isinstance(value, str) and value.split():
                name = " ".join(value.split())
                break
    name = name or log.stem
    return _clip(name)


def intervals_of(
    history: list[dict], started_at: str, status: str, current: str
) -> list[Interval]:
    """Turn a run's history into per-state time intervals.

    Each history entry records a state and the time `at` it was left; it was
    entered when the previous entry was left (or at started_at). While the run
    is running, the current state is open-ended.
    """
    result: list[Interval] = []
    prev = _parse_time(started_at)
    for h in history:
        at = _parse_time(h.get("at"))
        # An interval with an unreadable start or end is dropped, not guessed.
        if prev is not None and at is not None:
            result.append((h["state"], prev, at))
        prev = at
    if status == "running" and prev is not None:
        result.append((current, prev, None))
    return result


def session_windows(
    history: list[dict], started_at: str, status: str, run_session: str
) -> dict[str, list[tuple[datetime, datetime | None]]]:
    """Time windows in which each session's log holds the run's work.

    A history entry records the session that ran `next`, so the interval
    before it is work of the session that entered the state (the previous
    entry's session, or the run's own at the start) and of the one that left
    it. An entry without a session id keeps the previous one. A running run's
    current state is open-ended in the session that entered it.
    """
    windows: dict[str, list[tuple[datetime, datetime | None]]] = {}
    prev = _parse_time(started_at)
    session = run_session
    for h in history:
        at = _parse_time(h.get("at"))
        left = h.get("session_id") or session
        if prev is not None and at is not None:
            for s in dict.fromkeys((session, left)):
                if s:
                    windows.setdefault(s, []).append((prev, at))
        prev, session = at, left
    if status == "running" and prev is not None and session:
        windows.setdefault(session, []).append((prev, None))
    return windows


def _in_windows(
    turns: list[Turn], windows: list[tuple[datetime, datetime | None]]
) -> list[Turn]:
    """The turns whose time falls in one of the windows (start <= ts < end)."""
    return [
        t
        for t in turns
        if any(start <= t.ts and (end is None or t.ts < end) for start, end in windows)
    ]


def split_by_state(turns: list[Turn], intervals: list[Interval]) -> dict[str, Bucket]:
    """Sum turns into per-state buckets; entered <= ts < left."""
    buckets: dict[str, Bucket] = {}
    for turn in turns:
        for state, start, end in intervals:
            if (
                start is not None
                and start <= turn.ts
                and (end is None or turn.ts < end)
            ):
                break
        else:
            continue
        bucket = buckets.setdefault(state, Bucket())
        used = Bucket(
            input=_count(turn.usage, "input_tokens"),
            cache_create=_count(turn.usage, "cache_creation_input_tokens"),
            cache_read=_count(turn.usage, "cache_read_input_tokens"),
            output=_count(turn.usage, "output_tokens"),
        )
        if turn.sub:
            bucket.sub_total += used.total
        else:
            used.turns = 1
            used.tool_calls = turn.tool_calls
            bucket.add(used)
    return buckets


def timeline_intervals(
    history: list[dict], started_at: str, status: str, current: str, now: datetime
) -> list[dict]:
    """Per-visit intervals of a run, in visit order.

    Each item has state, visit (1-based count per state), start, end, gate
    (the history entry has an approval) and open. A running run's current
    state is open: end is `now`. Visits with an unreadable time are dropped
    but still count toward the visit number.
    """
    result: list[dict] = []
    seen: dict[str, int] = {}
    prev = _parse_time(started_at)
    for h in history:
        state = h["state"]
        seen[state] = seen.get(state, 0) + 1
        at = _parse_time(h.get("at"))
        if prev is not None and at is not None:
            result.append(
                {
                    "state": state,
                    "visit": seen[state],
                    "start": prev,
                    "end": at,
                    "gate": bool(h.get("approval")),
                    "open": False,
                }
            )
        prev = at
    if status == "running" and prev is not None:
        result.append(
            {
                "state": current,
                "visit": seen.get(current, 0) + 1,
                "start": prev,
                "end": now,
                "gate": False,
                "open": True,
            }
        )
    return result


def sum_turns(turns: list[Turn]) -> Bucket:
    """Sum turns into one bucket, counting turns and tool calls too."""
    bucket = Bucket()
    for turn in turns:
        bucket.add(
            Bucket(
                input=_count(turn.usage, "input_tokens"),
                cache_create=_count(turn.usage, "cache_creation_input_tokens"),
                cache_read=_count(turn.usage, "cache_read_input_tokens"),
                output=_count(turn.usage, "output_tokens"),
                turns=1,
                tool_calls=turn.tool_calls,
            )
        )
    return bucket


def sum_tools(turns: list[Turn]) -> dict[str, int]:
    """Calls per tool name over some turns, most used first (ties by name)."""
    total: dict[str, int] = {}
    for turn in turns:
        for name, n in turn.tools.items():
            total[name] = total.get(name, 0) + n
    return dict(sorted(total.items(), key=lambda kv: (-kv[1], kv[0])))


def _ms(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _merge_spans(
    spans: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Sort spans and join the ones that overlap, so no moment is counted twice."""
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _wait_in_visit(waits: list[tuple[datetime, datetime]], iv: dict) -> float:
    """Seconds of (merged) `waits` that fall inside one visit (an open visit ends at its `end`)."""
    return sum(
        max(0.0, (min(e, iv["end"]) - max(s, iv["start"])).total_seconds())
        for s, e in waits
    )


def _in_visit(turns: list[Turn], iv: dict) -> list[Turn]:
    """Turns of one visit: start <= ts < end (no upper bound while open)."""
    return [
        t for t in turns if iv["start"] <= t.ts and (iv["open"] or t.ts < iv["end"])
    ]


def build_timeline(
    *,
    history: list[dict],
    started_at: str,
    status: str,
    current: str,
    turns: list[Turn],
    agents: dict[str, list[Turn]],
    now: datetime,
    spans: dict[str, tuple[datetime, datetime]] | None = None,
    names: dict[str, str] | None = None,
    waits: list[tuple[datetime, datetime]] | None = None,
) -> list[dict]:
    """Per-visit timeline with the main session and each subagent's usage.

    `waits` (see read_waits) are the spans spent waiting for a person; each
    visit reports the part inside it as `wait_sec`.

    `agents` is keyed by agent id (log file stem). `spans` (id -> first and last
    record time of the log) gives each agent a real duration, clamped to the
    visit; without it the first and last turn in the visit are used. `names`
    maps an id to its display name (default: the id).
    """
    result = []
    merged_waits = _merge_spans(waits or [])
    for iv in timeline_intervals(history, started_at, status, current, now):
        in_visit = _in_visit(turns, iv)
        main = sum_turns(in_visit)
        agent_items = []
        for agent_id, agent_turns in agents.items():
            inside = _in_visit(agent_turns, iv)
            if not inside:
                continue
            b = sum_turns(inside)
            start = min(t.ts for t in inside)
            end = max(t.ts for t in inside)
            span = (spans or {}).get(agent_id)
            if span is not None:
                s, e = max(span[0], iv["start"]), min(span[1], iv["end"])
                if s <= e:
                    start, end = s, e
            agent_items.append(
                {
                    "name": (names or {}).get(agent_id, agent_id),
                    "id": agent_id,
                    "start": _ms(start),
                    "end": _ms(end),
                    "input": b.input,
                    "cache_create": b.cache_create,
                    "cache_read": b.cache_read,
                    "output": b.output,
                    "turns": b.turns,
                    "tool_calls": b.tool_calls,
                    "tools": sum_tools(inside),
                }
            )
        result.append(
            {
                "state": iv["state"],
                "visit": iv["visit"],
                "start": _ms(iv["start"]),
                "end": _ms(iv["end"]),
                "gate": iv["gate"],
                "open": iv["open"],
                "input": main.input,
                "cache_create": main.cache_create,
                "cache_read": main.cache_read,
                "output": main.output,
                "turns": main.turns,
                "tool_calls": main.tool_calls,
                "tools": sum_tools(in_visit),
                "wait_sec": _wait_in_visit(merged_waits, iv),
                "sub_total": sum(
                    a["input"] + a["cache_create"] + a["cache_read"] + a["output"]
                    for a in agent_items
                ),
                "agents": agent_items,
            }
        )
    return result


def timeline_from_history(
    *,
    history: list[dict],
    started_at: str,
    status: str,
    current: str,
    now: datetime,
) -> list[dict]:
    """Timeline without token data, for runs that have no session log."""
    return [
        {
            "state": iv["state"],
            "visit": iv["visit"],
            "start": _ms(iv["start"]),
            "end": _ms(iv["end"]),
            "gate": iv["gate"],
            "open": iv["open"],
            "input": None,
            "cache_create": None,
            "cache_read": None,
            "output": None,
            "turns": None,
            "tool_calls": None,
            "tools": {},
            "wait_sec": None,
            "sub_total": None,
            "agents": [],
        }
        for iv in timeline_intervals(history, started_at, status, current, now)
    ]


def opencode_db_path() -> Path:
    """Where opencode keeps its sessions (`$XDG_DATA_HOME`, else `~/.local/share`)."""
    data = os.environ.get("XDG_DATA_HOME")
    base = Path(data) if data else Path.home() / ".local" / "share"
    return base / "opencode" / "opencode.db"


@dataclass
class _OpencodeScan:
    """What one pass over an opencode session found."""

    sid: str
    parent_id: str | None
    agent: str
    turns: list[Turn] = field(default_factory=list)
    waits: list[tuple[datetime, datetime]] = field(default_factory=list)
    pending: list[datetime] = field(default_factory=list)
    mentions: int = 0
    stamps: list[datetime] = field(default_factory=list)


@dataclass
class _OpencodeUsage:
    driver_turns: list[Turn]
    agents: dict[str, list[Turn]]
    spans: dict[str, tuple[datetime, datetime]]
    names: dict[str, str]
    waits: list[tuple[datetime, datetime]]
    pending: list[datetime]


def _opencode_time(value: object) -> datetime | None:
    """Milliseconds since the epoch to an aware datetime; None if unreadable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1000.0).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


def _opencode_json(text: object) -> dict | None:
    if not isinstance(text, str):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _read_opencode_session(
    con: sqlite3.Connection, sid: str, run_id: str
) -> _OpencodeScan | None:
    """Read one opencode session into turns, tool calls, waits and run_id mentions."""
    row = con.execute(
        "SELECT id, parent_id, agent, time_created, time_updated"
        " FROM session_v2 WHERE id = ?",
        (sid,),
    ).fetchone()
    if row is None:
        return None
    scan = _OpencodeScan(sid=row[0], parent_id=row[1], agent=row[2] or "")
    for value in (row[3], row[4]):
        if (ts := _opencode_time(value)) is not None:
            scan.stamps.append(ts)
    turns: dict[str, Turn] = {}
    messages = con.execute(
        "SELECT id, time_created, data FROM session_message"
        " WHERE session_id = ? AND type = 'assistant' ORDER BY seq, time_created",
        (sid,),
    )
    for mid, row_created, text in messages:
        data = _opencode_json(text)
        if data is None:
            continue
        tokens = data.get("tokens")
        if not isinstance(tokens, dict):
            continue
        timing = data.get("time") if isinstance(data.get("time"), dict) else {}
        ts = _opencode_time(timing.get("created")) or _opencode_time(row_created)
        if ts is None:
            continue
        cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
        usage_dict = {
            "input_tokens": _count(tokens, "input"),
            "cache_creation_input_tokens": _count(cache, "write"),
            "cache_read_input_tokens": _count(cache, "read"),
            "output_tokens": _count(tokens, "output") + _count(tokens, "reasoning"),
        }
        turn = Turn(ts=ts, usage=usage_dict, tool_calls=0, sub=False)
        turns[mid] = turn
        scan.turns.append(turn)
        scan.stamps.append(ts)
    parts = con.execute(
        "SELECT message_id, time_created, data FROM session_part"
        " WHERE session_id = ? AND type = 'tool' ORDER BY time_created, ordinal",
        (sid,),
    )
    for message_id, row_created, text in parts:
        data = _opencode_json(text)
        if data is None:
            continue
        name = data.get("name")
        turn = turns.get(message_id)
        if turn is not None:
            turn.tool_calls += 1
            if isinstance(name, str) and name:
                clipped = _clip(name)
                turn.tools[clipped] = turn.tools.get(clipped, 0) + 1
        if run_id and run_id in (text or ""):
            scan.mentions += 1
        timing = data.get("time") if isinstance(data.get("time"), dict) else {}
        start = _opencode_time(timing.get("created")) or _opencode_time(row_created)
        end = _opencode_time(timing.get("completed"))
        for ts in (start, end):
            if ts is not None:
                scan.stamps.append(ts)
        if name == "question" and start is not None:
            if end is not None and end > start:
                scan.waits.append((start, end))
            elif end is None:
                scan.pending.append(start)
    return scan


def _descendant_ids(root: str, parents: dict[str, str | None]) -> set[str]:
    children: dict[str, list[str]] = {}
    for sid, parent in parents.items():
        if parent:
            children.setdefault(parent, []).append(sid)
    out: set[str] = set()
    stack = list(children.get(root, []))
    while stack:
        sid = stack.pop()
        if sid in out:
            continue
        out.add(sid)
        stack.extend(children.get(sid, []))
    return out


def _read_opencode_usage(
    root_sid: str, run_id: str, db: Path | None
) -> _OpencodeUsage | None:
    """Read an opencode session and its descendants (`parent_id`) from `opencode.db`."""
    path = db if db is not None else opencode_db_path()
    if not path.is_file():
        return None
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        rows = con.execute(
            """
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM session_v2 WHERE id = ?
                UNION
                SELECT s.id FROM session_v2 s JOIN tree t ON s.parent_id = t.id
            )
            SELECT s.id, s.parent_id, s.agent FROM tree t
            JOIN session_v2 s ON s.id = t.id
            """,
            (root_sid,),
        ).fetchall()
        if not rows:
            return None
        parents = {sid: parent for sid, parent, _agent in rows}
        scans: dict[str, _OpencodeScan] = {}
        for sid, _parent, _agent in rows:
            scan = _read_opencode_session(con, sid, run_id)
            if scan is not None:
                scans[sid] = scan
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if root_sid not in scans:
        return None
    driver = root_sid
    best = scans[driver].mentions
    for sid in sorted(scans):
        scan = scans[sid]
        if scan.mentions > best:
            driver, best = sid, scan.mentions
    agents: dict[str, list[Turn]] = {}
    spans: dict[str, tuple[datetime, datetime]] = {}
    names: dict[str, str] = {}
    for sid in sorted(_descendant_ids(driver, parents)):
        scan = scans.get(sid)
        if scan is None or not scan.turns:
            continue
        agents[sid] = scan.turns
        names[sid] = _clip(scan.agent) if scan.agent else sid
        if scan.stamps:
            spans[sid] = (min(scan.stamps), max(scan.stamps))
    driver_scan = scans[driver]
    return _OpencodeUsage(
        driver_turns=driver_scan.turns,
        agents=agents,
        spans=spans,
        names=names,
        waits=driver_scan.waits,
        pending=driver_scan.pending,
    )


def compute_usage(
    *,
    run_id: str,
    definition: str,
    definition_hash: str,
    session_id: str,
    started_at: str,
    history: list[dict],
    visits: dict[str, int],
    status: str,
    current: str,
    session_kind: str = "",
    projects_dir: Path | None = None,
    opencode_db: Path | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Per-state token usage of a run in the shape of usage.json.

    Also holds a per-visit `timeline`. A run continued in other sessions reads
    the log of each session for the windows it worked in (history entries
    record their session). A session recorded by opencode (`session_kind` or
    the history entry's `session_kind` is "opencode") is read from `opencode.db`
    (`opencode_db` or `$XDG_DATA_HOME/opencode/opencode.db`). None when no
    session log or database row can be found.
    """
    windows = session_windows(history, started_at, status, session_id)
    if not windows and session_id:  # unreadable times: still read the run's own log
        windows = {session_id: []}
    kinds: dict[str, str] = {}
    if session_id:
        kinds[session_id] = session_kind or "claude"
    for h in history:
        sid = h.get("session_id")
        if isinstance(sid, str) and sid and sid not in kinds:
            kinds[sid] = h.get("session_kind") or session_kind or "claude"
    multi = len(windows) > 1
    now = now or datetime.now().astimezone()
    main_turns: list[Turn] = []
    turns: list[Turn] = []
    agents: dict[str, list[Turn]] = {}
    spans: dict[str, tuple[datetime, datetime]] = {}
    names: dict[str, str] = {}
    waits: list[tuple[datetime, datetime]] = []
    found = False
    for sid, session_win in windows.items():
        if kinds.get(sid, "claude") == "opencode":
            oc = _read_opencode_usage(sid, run_id, opencode_db)
            if oc is None:
                continue
            found = True
            mine = oc.driver_turns
            subs = {p: _as_sub(t) for p, t in oc.agents.items()}
            if multi:  # count each session only for the time the run was in it
                mine = _in_windows(mine, session_win)
                subs = {p: _in_windows(t, session_win) for p, t in subs.items()}
            main_turns += mine
            turns += mine
            for p, t in subs.items():
                turns += t
                agents[p] = oc.agents[p]
                if p in oc.spans:
                    spans[p] = oc.spans[p]
                names[p] = oc.names[p]
            waits += oc.waits
            if status == "running":
                waits += [(start, now) for start in oc.pending if now > start]
            continue
        log = find_session_log(sid, projects_dir)
        if log is None:
            continue
        found = True
        driver_log, sub_logs, scans = scan_logs(log, run_id)
        mine = scans[driver_log].turns
        subs = {p: _as_sub(scans[p].turns) for p in sub_logs}
        if multi:  # count each session only for the time the run was in it
            mine = _in_windows(mine, session_win)
            subs = {p: _in_windows(t, session_win) for p, t in subs.items()}
        main_turns += mine
        turns += mine
        for p, t in subs.items():
            turns += t
            agents[p.stem] = scans[p].turns
            if (span := scans[p].span) is not None:
                spans[p.stem] = span
            names[p.stem] = agent_name(p)
        # A running run may be waiting on a question right now: count it up to `now`.
        waits += waits_of(scans[driver_log], until=now if status == "running" else None)
    if not found:
        return None
    timeline = build_timeline(
        history=history,
        started_at=started_at,
        status=status,
        current=current,
        turns=main_turns,
        agents=agents,
        spans=spans,
        names=names,
        waits=waits,
        now=now,
    )
    buckets = split_by_state(turns, intervals_of(history, started_at, status, current))
    states = {}
    for state in sorted(set(visits) | set(buckets)):
        b = buckets.get(state, Bucket())
        states[state] = {
            "visits": visits.get(state, 0),
            "input": b.input,
            "cache_create": b.cache_create,
            "cache_read": b.cache_read,
            "output": b.output,
            "turns": b.turns,
            "tool_calls": b.tool_calls,
            "sub_total": b.sub_total,
        }
    return {
        "run_id": run_id,
        "session_id": session_id,
        "definition": definition,
        "definition_hash": definition_hash,
        "states": states,
        "timeline": timeline,
    }


def save_usage(state_dir: Path, run_id: str, data: dict) -> Path:
    """Write <state_dir>/<run_id>/usage.json (dir 0700, file 0600)."""
    if not _RUN_ID.fullmatch(run_id):
        raise ValueError(f"invalid run id: {run_id!r}")
    run_dir = state_dir / run_id
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = run_dir / "usage.json"
    write_atomic(path, json.dumps(data, indent=2) + "\n")
    return path


def _state_total(s: dict) -> int:
    """A run's total tokens in one state, including subagents."""
    return sum(
        _count(s, k)
        for k in ("input", "cache_create", "cache_read", "output", "sub_total")
    )


def aggregate(usages: list[dict]) -> dict:
    """Aggregate per-state usage over runs.

    A run that never visited a state is left out of that state's statistics.
    """
    per_state: dict[str, list[dict]] = {}
    for u in usages:
        for state, s in (u.get("states") or {}).items():
            per_state.setdefault(state, []).append(s)
    states = {}
    for state, items in per_state.items():
        totals = [_state_total(s) for s in items]
        n = len(items)
        states[state] = {
            "runs": n,
            "visits_mean": sum(_count(s, "visits") for s in items) / n,
            "total_mean": sum(totals) / n,
            "total_min": min(totals),
            "total_max": max(totals),
            "output_mean": sum(_count(s, "output") for s in items) / n,
        }
    return {"runs": len(usages), "states": states}


def format_table(agg: dict) -> str:
    """Render an aggregate as a text table, largest mean total first."""
    header = [
        "state",
        "runs",
        "visits",
        "total(mean)",
        "min",
        "max",
        "output(mean)",
        "share",
    ]
    states = agg["states"]
    grand = sum(s["total_mean"] for s in states.values())
    rows = []
    for state, s in sorted(states.items(), key=lambda kv: -kv[1]["total_mean"]):
        share = s["total_mean"] / grand * 100 if grand else 0.0
        rows.append(
            [
                state,
                str(s["runs"]),
                f"{s['visits_mean']:.1f}",
                f"{s['total_mean']:,.0f}",
                f"{s['total_min']:,}",
                f"{s['total_max']:,}",
                f"{s['output_mean']:,.0f}",
                f"{share:.1f}%",
            ]
        )
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    lines = []
    for r in [header, *rows]:
        cells = [r[0].ljust(widths[0])]
        cells += [c.rjust(w) for c, w in zip(r[1:], widths[1:], strict=True)]
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines) + "\n"


def load_usage(state_dir: Path, run_id: str) -> dict | None:
    """Read a saved usage.json; None if absent or corrupt."""
    if not _RUN_ID.fullmatch(run_id):
        return None
    try:
        data = json.loads((state_dir / run_id / "usage.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
