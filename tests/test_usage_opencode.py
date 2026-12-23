"""Tests for reading flow usage and timeline from opencode's database (B-198)."""

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import usage

T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _ms(minutes: float) -> int:
    return int(_at(minutes).timestamp() * 1000)


def _iso(minutes: float) -> str:
    return _at(minutes).isoformat()


def _db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE session_v2 (
            id TEXT PRIMARY KEY,
            parent_id TEXT,
            agent TEXT,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL
        );
        CREATE TABLE session_message (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            type TEXT NOT NULL,
            seq INTEGER NOT NULL,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL,
            data TEXT NOT NULL
        );
        CREATE TABLE session_part (
            message_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            type TEXT NOT NULL,
            time_created INTEGER NOT NULL,
            time_updated INTEGER NOT NULL,
            data TEXT NOT NULL,
            PRIMARY KEY (message_id, ordinal)
        );
        """
    )
    return con


def _session(con, sid, parent=None, agent="build", start=0, end=30):
    con.execute(
        "INSERT INTO session_v2 (id, parent_id, agent, time_created, time_updated)"
        " VALUES (?, ?, ?, ?, ?)",
        (sid, parent, agent, _ms(start), _ms(end)),
    )


def _assistant(
    con,
    sid,
    mid,
    minute,
    *,
    input=0,
    output=0,
    reasoning=0,
    cache_read=0,
    cache_write=0,
    seq=1,
):
    created = _ms(minute)
    data = {
        "time": {"created": created, "completed": created + 1000},
        "tokens": {
            "input": input,
            "output": output,
            "reasoning": reasoning,
            "cache": {"read": cache_read, "write": cache_write},
        },
    }
    con.execute(
        "INSERT INTO session_message"
        " (id, session_id, type, seq, time_created, time_updated, data)"
        " VALUES (?, ?, 'assistant', ?, ?, ?, ?)",
        (mid, sid, seq, created, created + 1000, json.dumps(data)),
    )


def _tool(
    con,
    sid,
    mid,
    ordinal,
    name,
    minute,
    *,
    end=None,
    command=None,
):
    created = _ms(minute)
    timing = {"created": created}
    if end is not None:
        timing["completed"] = _ms(end)
    state = {"status": "completed" if end is not None else "running", "input": {}}
    if command is not None:
        state["input"] = {"command": command}
    data = {
        "type": "tool",
        "id": f"call-{mid}-{ordinal}",
        "name": name,
        "state": state,
        "time": timing,
    }
    updated = _ms(end) if end is not None else created
    con.execute(
        "INSERT INTO session_part"
        " (message_id, session_id, ordinal, type, time_created, time_updated, data)"
        " VALUES (?, ?, ?, 'tool', ?, ?, ?)",
        (mid, sid, ordinal, created, updated, json.dumps(data)),
    )


def _kwargs(db: Path, **over):
    base = {
        "run_id": "r1",
        "definition": "/d/flow.toml",
        "definition_hash": "h",
        "session_id": "ses-main",
        "session_kind": "opencode",
        "started_at": _iso(0),
        "history": [
            {"state": "a", "at": _iso(10)},
            {"state": "b", "at": _iso(20)},
        ],
        "visits": {"a": 1, "b": 1},
        "status": "ended",
        "current": "b",
        "opencode_db": db,
        "now": _at(60),
    }
    base.update(over)
    return base


def test_compute_usage_reads_opencode_sessions_and_subagents(tmp_path):
    db = tmp_path / "opencode.db"
    con = _db(db)
    _session(con, "ses-main", None, "build", 0, 20)
    _session(con, "ses-child", "ses-main", "general", 6, 12)
    _assistant(
        con,
        "ses-main",
        "m1",
        5,
        input=10,
        output=20,
        reasoning=5,
        cache_read=3,
        cache_write=2,
    )
    _assistant(con, "ses-main", "m2", 15, input=1, output=2, seq=2)
    _assistant(
        con,
        "ses-child",
        "c1",
        7,
        input=5,
        output=6,
        reasoning=1,
        cache_read=4,
        cache_write=2,
    )
    _tool(con, "ses-main", "m2", 0, "question", 16, end=19)
    _tool(
        con,
        "ses-main",
        "m2",
        1,
        "shell",
        14,
        end=14.5,
        command="deskil flow next r1",
    )
    _tool(con, "ses-child", "c1", 0, "read", 7.5, end=8)
    con.commit()
    con.close()

    got = usage.compute_usage(**_kwargs(db))
    assert got is not None
    assert got["session_id"] == "ses-main"
    assert got["states"]["a"] == {
        "visits": 1,
        "input": 10,
        "cache_create": 2,
        "cache_read": 3,
        "output": 25,
        "turns": 1,
        "tool_calls": 0,
        "sub_total": 18,
    }
    assert got["states"]["b"] == {
        "visits": 1,
        "input": 1,
        "cache_create": 0,
        "cache_read": 0,
        "output": 2,
        "turns": 1,
        "tool_calls": 2,
        "sub_total": 0,
    }
    timeline = got["timeline"]
    assert [(v["state"], v["visit"]) for v in timeline] == [("a", 1), ("b", 1)]
    first, second = timeline
    assert first["sub_total"] == 18
    assert [a["name"] for a in first["agents"]] == ["general"]
    agent = first["agents"][0]
    assert agent["input"] == 5 and agent["output"] == 7 and agent["turns"] == 1
    assert agent["tools"] == {"read": 1}
    assert second["wait_sec"] == 180.0
    assert second["tools"] == {"question": 1, "shell": 1}


def test_opencode_driver_is_the_session_mentioning_run_id_most(tmp_path):
    db = tmp_path / "opencode.db"
    con = _db(db)
    _session(con, "ses-main", None, "build", 0, 30)
    _session(con, "ses-worker", "ses-main", "solo:impl-worker", 2, 25)
    _session(con, "ses-grandchild", "ses-worker", "general", 12, 20)
    _assistant(con, "ses-main", "m1", 5, output=100)
    _tool(con, "ses-main", "m1", 0, "shell", 5.5, command="deskil flow next r1")
    _assistant(con, "ses-worker", "w1", 10, output=7)
    _tool(con, "ses-worker", "w1", 0, "shell", 10.5, command="deskil flow next r1")
    _tool(con, "ses-worker", "w1", 1, "shell", 11.5, command="deskil flow next r1")
    _assistant(con, "ses-grandchild", "g1", 15, output=3)
    con.commit()
    con.close()

    kwargs = _kwargs(
        db,
        history=[{"state": "a", "at": _iso(30)}],
        visits={"a": 1},
        current="a",
    )
    got = usage.compute_usage(**kwargs)
    assert got is not None
    assert got["states"]["a"]["output"] == 7
    assert got["states"]["a"]["turns"] == 1
    assert got["states"]["a"]["tool_calls"] == 2
    assert got["states"]["a"]["sub_total"] == 3
    names = [a["name"] for a in got["timeline"][0]["agents"]]
    assert names == ["general"]


def test_opencode_open_question_counts_a_wait_up_to_now(tmp_path):
    db = tmp_path / "opencode.db"
    con = _db(db)
    _session(con, "ses-main", None, "build", 0, 30)
    _assistant(con, "ses-main", "m1", 15, output=1)
    _tool(con, "ses-main", "m1", 0, "question", 16)
    con.commit()
    con.close()

    got = usage.compute_usage(
        **_kwargs(
            db,
            history=[{"state": "a", "at": _iso(10)}],
            visits={"a": 1, "b": 1},
            status="running",
            current="b",
            now=_at(20),
        )
    )
    assert got is not None
    assert got["timeline"][-1]["open"]
    assert got["timeline"][-1]["wait_sec"] == 240.0  # 16 to 20 minutes


def test_opencode_usage_without_a_database_or_session_is_none(tmp_path):
    assert usage.compute_usage(**_kwargs(tmp_path / "missing.db")) is None
    db = tmp_path / "opencode.db"
    con = _db(db)
    _session(con, "ses-other", None, "build", 0, 30)
    con.commit()
    con.close()
    assert usage.compute_usage(**_kwargs(db)) is None


DEF = """\
schema = 1
start = "a"

[states.a]
prompt = "Do A"
goto = "e"

[states.e]
prompt = "Done"
end = true
"""


def test_flow_records_opencode_session_and_reads_its_usage_and_timeline(
    flow, tmp_path, monkeypatch
):
    xdg = tmp_path / "xdg"
    db = xdg / "opencode" / "opencode.db"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    monkeypatch.setenv("OPENCODE_SESSION_ID", "ses-main")
    definition = tmp_path / "flow.toml"
    definition.write_text(DEF, encoding="utf-8")
    state_dir = tmp_path / "runs"
    out = flow.start_run(definition, state_dir, cmd="flow")
    rid = re.search(r"\(run: ([^)]+)\)", out).group(1)
    run = flow.load_run(state_dir, rid)
    assert run.session_id == "ses-main" and run.session_kind == "opencode"

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    con = _db(db)
    con.execute(
        "INSERT INTO session_v2 (id, parent_id, agent, time_created, time_updated)"
        " VALUES ('ses-main', NULL, 'build', ?, ?)",
        (now_ms, now_ms),
    )
    data = {
        "time": {"created": now_ms, "completed": now_ms + 100},
        "tokens": {
            "input": 4,
            "output": 6,
            "reasoning": 1,
            "cache": {"read": 3, "write": 2},
        },
    }
    con.execute(
        "INSERT INTO session_message"
        " (id, session_id, type, seq, time_created, time_updated, data)"
        " VALUES ('m1', 'ses-main', 'assistant', 1, ?, ?, ?)",
        (now_ms, now_ms + 100, json.dumps(data)),
    )
    con.commit()
    con.close()

    flow.next_step(rid, None, state_dir, cmd="flow")
    history = flow.load_run(state_dir, rid).history
    assert history[0]["session_id"] == "ses-main"
    assert history[0]["session_kind"] == "opencode"

    got = flow.load_run_usage(rid, state_dir)
    assert got["states"]["a"]["input"] == 4
    assert got["states"]["a"]["cache_create"] == 2
    assert got["states"]["a"]["cache_read"] == 3
    assert got["states"]["a"]["output"] == 7  # output + reasoning
    view = flow.load_run_timeline(rid, state_dir)
    assert [v["state"] for v in view["visits"]] == ["a"]
    assert view["visits"][0]["tok"] == 16
