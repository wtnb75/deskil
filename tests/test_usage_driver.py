"""Tests for picking the driver log of a run by its run id (B-070)."""

import io
import json
from pathlib import Path

import usage

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-01T00:10:00+00:00"
T2 = "2026-01-01T00:20:00+00:00"


def _turn(ts, mid, run_id=None, out=1, user_text=None):
    """An assistant line, optionally calling `deskil flow next <run_id>`."""
    blocks = []
    if run_id:
        blocks.append(
            {
                "type": "tool_use",
                "name": "Bash",
                "input": {"command": f"deskil flow next {run_id}"},
            }
        )
    entry = {
        "type": "assistant",
        "timestamp": ts,
        "message": {
            "id": mid,
            "content": blocks,
            "usage": {"input_tokens": 0, "output_tokens": out},
        },
    }
    return json.dumps(entry)


def _result(ts, text):
    """A user line holding a tool_result with `text`."""
    entry = {
        "type": "user",
        "timestamp": ts,
        "message": {
            "content": [
                {"type": "tool_result", "content": [{"type": "text", "text": text}]}
            ]
        },
    }
    return json.dumps(entry)


def _project(tmp_path: Path, main: list[str], subs: dict[str, list[str]]):
    base = tmp_path / "projects" / "proj"
    base.mkdir(parents=True)
    (base / "s1.jsonl").write_text("\n".join(main) + "\n", encoding="utf-8")
    d = base / "s1" / "subagents"
    d.mkdir(parents=True)
    for agent_id, lines in subs.items():
        (d / f"agent-{agent_id}.jsonl").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )


def test_mentions_run_needs_a_tool_block(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_text(
        "\n".join(
            [
                _turn("2026-01-01T00:01:00+00:00", "m1"),
                # the id in plain assistant text does not count
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": "2026-01-01T00:02:00+00:00",
                        "message": {
                            "id": "m2",
                            "content": [{"type": "text", "text": "run r1"}],
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert usage.scan_log(path, "r1").mentions == []
    path.write_text(
        _turn("2026-01-01T00:03:00+00:00", "m3", run_id="r1") + "\n",
        encoding="utf-8",
    )
    assert len(usage.scan_log(path, "r1").mentions) == 1


def test_run_driven_inside_a_subagent_counts_as_main(tmp_path):
    _project(
        tmp_path,
        [_turn("2026-01-01T00:01:00+00:00", "m1", out=100)],  # unrelated main turn
        {
            "aaa": [
                _turn("2026-01-01T00:02:00+00:00", "x1", run_id="r1", out=7),
                _turn("2026-01-01T00:12:00+00:00", "x2", run_id="r1", out=9),
            ]
        },
    )
    got = usage.compute_usage(**_kwargs(tmp_path))
    assert got["states"]["a"]["turns"] == 1
    assert got["states"]["a"]["tool_calls"] == 1
    assert got["states"]["a"]["output"] == 7
    assert got["states"]["a"]["sub_total"] == 0
    assert got["states"]["b"]["turns"] == 1
    assert got["states"]["b"]["output"] == 9


def _kwargs(tmp_path, run_id="r1"):
    return {
        "run_id": run_id,
        "definition": "/d/flow.toml",
        "definition_hash": "h",
        "session_id": "s1",
        "started_at": T0,
        "history": [{"state": "a", "at": T1}],
        "visits": {"a": 1, "b": 1},
        "status": "running",
        "current": "b",
        "projects_dir": tmp_path / "projects",
    }


def test_unrelated_subagent_is_not_counted(tmp_path):
    _project(
        tmp_path,
        [
            _turn("2026-01-01T00:01:00+00:00", "m1", run_id="r1", out=5),
            # the main session launched agent aaa only
            _result("2026-01-01T00:05:00+00:00", "agentId: aaa (done)"),
        ],
        {
            "aaa": [_turn("2026-01-01T00:02:00+00:00", "x1", out=3)],
            "bbb": [_turn("2026-01-01T00:03:00+00:00", "y1", out=50)],
        },
    )
    got = usage.compute_usage(**_kwargs(tmp_path))
    assert got["states"]["a"]["output"] == 5
    assert got["states"]["a"]["sub_total"] == 3  # not 53


def test_falls_back_to_the_session_log_without_a_run_id_mention(tmp_path):
    _project(
        tmp_path,
        [_turn("2026-01-01T00:01:00+00:00", "m1", out=5)],
        {"aaa": [_turn("2026-01-01T00:02:00+00:00", "x1", out=3)]},
    )
    got = usage.compute_usage(**_kwargs(tmp_path))
    assert got["states"]["a"]["turns"] == 1
    assert got["states"]["a"]["sub_total"] == 3


def _count_log_reads(monkeypatch) -> dict[str, int]:
    """Count how often each .jsonl file is opened or read as a whole."""
    reads: dict[str, int] = {}
    real_open, real_read_text = Path.open, Path.read_text

    def fake_open(self, *args, **kwargs):
        if self.suffix == ".jsonl":
            reads[self.name] = reads.get(self.name, 0) + 1
        return real_open(self, *args, **kwargs)

    def fake_read_text(self, *args, **kwargs):
        if self.suffix == ".jsonl":
            reads[self.name] = reads.get(self.name, 0) + 1
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fake_open)
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    return reads


def test_compute_usage_reads_each_session_log_once(tmp_path, monkeypatch):
    _project(
        tmp_path,
        [
            _turn("2026-01-01T00:01:00+00:00", "m1", run_id="r1", out=5),
            _result("2026-01-01T00:05:00+00:00", "agentId: aaa (done)"),
        ],
        {
            "aaa": [_turn("2026-01-01T00:02:00+00:00", "x1", out=3)],
            "bbb": [_turn("2026-01-01T00:03:00+00:00", "y1", out=50)],
        },
    )
    reads = _count_log_reads(monkeypatch)
    got = usage.compute_usage(**_kwargs(tmp_path))
    assert got["states"]["a"]["sub_total"] == 3
    assert reads == {"s1.jsonl": 1, "agent-aaa.jsonl": 1, "agent-bbb.jsonl": 1}


def test_compute_usage_reads_each_log_once_when_a_subagent_drives(
    tmp_path, monkeypatch
):
    _project(
        tmp_path,
        [_turn("2026-01-01T00:01:00+00:00", "m1", out=100)],
        {
            "aaa": [
                _turn("2026-01-01T00:02:00+00:00", "x1", run_id="r1", out=7),
                _turn("2026-01-01T00:12:00+00:00", "x2", run_id="r1", out=9),
            ],
            "bbb": [_turn("2026-01-01T00:03:00+00:00", "y1", out=4)],
        },
    )
    reads = _count_log_reads(monkeypatch)
    usage.compute_usage(**_kwargs(tmp_path))
    assert set(reads.values()) == {1}


def test_select_logs_does_not_read_the_driver_log_as_a_whole(tmp_path, monkeypatch):
    _project(
        tmp_path,
        [
            _turn("2026-01-01T00:01:00+00:00", "m1", run_id="r1"),
            _result("2026-01-01T00:05:00+00:00", "agentId: aaa (done)"),
        ],
        {"aaa": [_turn("2026-01-01T00:02:00+00:00", "x1")]},
    )

    def no_whole_read(self, *args, **kwargs):
        if self.suffix == ".jsonl":
            raise AssertionError(f"whole-file read of {self.name}")
        return real_read_text(self, *args, **kwargs)

    real_read_text = Path.read_text
    monkeypatch.setattr(Path, "read_text", no_whole_read)
    real_path_open = Path.open

    class _NoRead(io.TextIOWrapper):
        def read(self, size=-1):
            raise AssertionError("whole-file read() of a log")

    def line_open(self, *args, **kwargs):
        f = real_path_open(self, *args, **kwargs)
        if self.suffix == ".jsonl":
            return _NoRead(f.detach(), encoding="utf-8", errors="replace")
        return f

    monkeypatch.setattr(Path, "open", line_open)
    log = tmp_path / "projects" / "proj" / "s1.jsonl"
    driver, subs, _ = usage.scan_logs(log, "r1")
    assert driver == log
    assert [p.stem for p in subs] == ["agent-aaa"]
