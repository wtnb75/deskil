"""Tests for reading the logs of every session a run was continued in (B-071)."""

import json
from datetime import datetime

import usage

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-01T00:10:00+00:00"
T2 = "2026-01-01T00:20:00+00:00"


def _turn(ts, mid, out):
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": ts,
            "message": {
                "id": mid,
                "content": [],
                "usage": {"input_tokens": 0, "output_tokens": out},
            },
        }
    )


def _log(tmp_path, session, lines):
    base = tmp_path / "projects" / "proj"
    base.mkdir(parents=True, exist_ok=True)
    (base / f"{session}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _kwargs(tmp_path, history, status="running", current="b"):
    return {
        "run_id": "r1",
        "definition": "/d/flow.toml",
        "definition_hash": "h",
        "session_id": "s1",
        "started_at": T0,
        "history": history,
        "visits": {"a": 1, "b": 1},
        "status": status,
        "current": current,
        "projects_dir": tmp_path / "projects",
    }


def _t(text):
    return datetime.fromisoformat(text)


def test_session_windows_attribute_each_interval_to_its_sessions():
    history = [
        {"state": "a", "at": T1, "session_id": "s2"},
        {"state": "b", "at": T2},  # no id: keeps s2
    ]
    got = usage.session_windows(history, T0, "running", "s1")
    assert got == {
        "s1": [(_t(T0), _t(T1))],
        "s2": [(_t(T0), _t(T1)), (_t(T1), _t(T2)), (_t(T2), None)],
    }


def test_session_windows_single_session_has_one_window_each():
    got = usage.session_windows([{"state": "a", "at": T1}], T0, "ended", "s1")
    assert got == {"s1": [(_t(T0), _t(T1))]}
    assert usage.session_windows([], T0, "running", "") == {}


def test_usage_reads_the_log_of_the_session_that_continued_the_run(tmp_path):
    # State a ran in s1; the user then continued in s2, where `next` ran and b worked.
    _log(tmp_path, "s1", [_turn("2026-01-01T00:05:00+00:00", "m1", 5)])
    _log(
        tmp_path,
        "s2",
        [
            _turn("2026-01-01T00:01:00+00:00", "n0", 99),  # unrelated, same time as a
            _turn("2026-01-01T00:15:00+00:00", "n1", 7),
        ],
    )
    history = [{"state": "a", "at": T1, "session_id": "s2"}]
    got = usage.compute_usage(**_kwargs(tmp_path, history))
    # the interval of a belongs to both s1 (entered) and s2 (left): s2's turn at
    # 00:01 is inside it, so it counts there; b's turn counts from s2 only.
    assert got["states"]["a"]["output"] == 5 + 99
    assert got["states"]["b"]["output"] == 7


def test_usage_ignores_a_session_outside_its_windows(tmp_path):
    _log(
        tmp_path,
        "s1",
        [
            _turn("2026-01-01T00:05:00+00:00", "m1", 5),
            _turn("2026-01-01T00:15:00+00:00", "m2", 50),  # s1 idle for the run now
        ],
    )
    _log(tmp_path, "s2", [_turn("2026-01-01T00:16:00+00:00", "n1", 7)])
    history = [{"state": "a", "at": T1, "session_id": "s2"}]
    got = usage.compute_usage(**_kwargs(tmp_path, history))
    assert got["states"]["a"]["output"] == 5
    assert got["states"]["b"]["output"] == 7  # not 57


def test_usage_survives_a_missing_session_log(tmp_path):
    _log(tmp_path, "s1", [_turn("2026-01-01T00:05:00+00:00", "m1", 5)])
    history = [{"state": "a", "at": T1, "session_id": "gone"}]
    got = usage.compute_usage(**_kwargs(tmp_path, history))
    assert got["states"]["a"]["output"] == 5
    other = {**_kwargs(tmp_path, history), "projects_dir": tmp_path / "x"}
    assert usage.compute_usage(**other) is None
