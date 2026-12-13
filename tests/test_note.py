"""`flow note` and `flow stalls`: marks in a run, and runs that stopped after a mark."""

import json
import re
import time

import pytest

TWO = """schema = 1
start = "review"
[states.review]
prompt = "R"
goto = "done"
[states.done]
prompt = "D"
end = true
"""


def new_run(flow, path, state_dir):
    out = flow.start_run(path, state_dir, cmd="flow")
    return re.search(r"\(run: ([^)]+)\)", out).group(1)


def test_note_is_recorded_and_shown(flow, write_def, tmp_path):
    sd = tmp_path / "runs"
    rid = new_run(flow, write_def(tmp_path, TWO), sd)
    assert "noted" in flow.add_note(rid, "calling code-review", sd)
    note = flow.load_run(sd, rid).notes[0]
    assert note["state"] == "review"
    assert note["text"] == "calling code-review"
    assert note["at"]
    assert "[review] calling code-review" in flow.status_text(rid, sd)


def test_note_errors(flow, write_def, tmp_path):
    sd = tmp_path / "runs"
    rid = new_run(flow, write_def(tmp_path, TWO), sd)
    with pytest.raises(flow.FlowError, match="run not found"):
        flow.add_note("nope", "x", sd)
    with pytest.raises(flow.FlowError, match="empty"):
        flow.add_note(rid, "  ", sd)
    flow.next_step(rid, None, sd, cmd="flow")
    with pytest.raises(flow.FlowError, match="already ended"):
        flow.add_note(rid, "x", sd)


def test_stalls_counts_runs_without_next_after_note(flow, write_def, tmp_path):
    sd = tmp_path / "runs"
    path = write_def(tmp_path, TWO)
    stalled = [new_run(flow, path, sd) for _ in range(2)]
    moved = new_run(flow, path, sd)
    for rid in stalled:
        time.sleep(0.01)
        flow.add_note(rid, "calling code-review", sd)
    time.sleep(0.01)
    flow.add_note(moved, "calling code-review", sd)
    time.sleep(0.01)
    flow.next_step(moved, None, sd, cmd="flow")
    data = json.loads(flow.stalls_text([], sd, True))
    assert data["stalls"] == [
        {
            "state": "review",
            "skill": "code-review",
            "count": 2,
            "runs": sorted(stalled),
        }
    ]
    assert flow.stalls_text([], sd).startswith("2  review  code-review")
    assert flow.stalls_text([moved], sd) == "no stalled runs\n"
