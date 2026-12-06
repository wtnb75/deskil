"""`deskil flow progress`: the read-only JSON view of a session's runs."""

import json
import os
import re
from datetime import datetime

import pytest

ROOT_DEF = """\
schema = 1
start = "a"

[states.a]
prompt = "A"

[[states.a.choices]]
label = "again"
when = "not yet"
goto = "my__w"

[[states.a.choices]]
label = "go"
when = "ready"
goto = "sub"

[states.my__w]
prompt = "W"
goto = "a"
max_visits = 2
on_exceed = "e"

[states.sub]
include = "part.toml"
exits = { done = "g" }

[states.g]
prompt = "Gate"
gate = true
goto = "e"

[states.e]
prompt = "End"
end = true
"""

PART = """\
schema = 1
start = "p"

[states.p]
prompt = "P"
goto = "inner"

[states.inner]
include = "leaf.toml"
exits = { ok = "done" }

[states.done]
prompt = "Done"
end = true
"""

LEAF = """\
schema = 1
start = "q"

[states.q]
prompt = "Q"
goto = "ok"

[states.ok]
prompt = "Ok"
end = true
"""


@pytest.fixture
def env(write_def, tmp_path):
    """(definition path, state dir)"""
    write_def(tmp_path, PART, "part.toml")
    write_def(tmp_path, LEAF, "leaf.toml")
    return write_def(tmp_path, ROOT_DEF), tmp_path / "runs"


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")


def start(flow, env):
    out = flow.start_run(env[0], env[1], cmd="flow")
    return re.search(r"\(run: ([^)]+)\)", out).group(1)


def runs(flow, env, session_id="s1"):
    return flow.progress_data(session_id, env[1])["runs"]


def saved(env, rid):
    return json.loads((env[1] / f"{rid}.json").read_text(encoding="utf-8"))


def rewrite(env, rid, **changes):
    data = saved(env, rid) | changes
    (env[1] / f"{rid}.json").write_text(json.dumps(data), encoding="utf-8")


def test_states_follow_definition_order_with_groups(flow, env, session):
    rid = start(flow, env)
    [run] = runs(flow, env)
    assert [(s["id"], s["group"]) for s in run["states"]] == [
        ("a", None),
        ("my__w", None),
        ("sub__p", "sub"),
        ("sub__inner__q", "sub"),
        ("g", None),
        ("e", None),
    ]
    assert (run["run_id"], run["name"], run["status"], run["current"]) == (
        rid,
        env[0].parent.name,
        "running",
        "a",
    )
    assert run["definition_state"] == "ok"
    assert run["definition"] == str(env[0].resolve())


def test_state_fields(flow, env, session):
    start(flow, env)
    [run] = runs(flow, env)
    states = {s["id"]: s for s in run["states"]}
    assert states["a"]["next"] == [
        {"label": "again", "goto": "my__w"},
        {"label": "go", "goto": "sub__p"},
    ]
    assert states["a"]["visits"] == 1
    assert states["my__w"]["next"] == [{"label": None, "goto": "a"}]
    assert (states["my__w"]["max_visits"], states["my__w"]["visits"]) == (2, 0)
    assert states["g"]["gate"] is True and states["a"]["gate"] is False
    assert states["e"]["end"] is True and states["e"]["next"] == []


def test_spent_sums_finished_visits_per_state(flow, env, session):
    rid = start(flow, env)
    flow.next_step(rid, "again", env[1], cmd="flow")  # a -> my__w
    flow.next_step(rid, None, env[1], cmd="flow")  # my__w -> a
    data = saved(env, rid)
    stamps = [
        "2026-12-06T10:00:00.000+00:00",
        "2026-12-06T10:02:00.000+00:00",
        "2026-12-06T10:03:30.000+00:00",
    ]
    data["started_at"] = stamps[0]
    for h, ts in zip(data["history"], stamps[1:]):
        h["at"] = ts
    rewrite(env, rid, **data)
    [run] = runs(flow, env)
    spent = {s["id"]: s["spent"] for s in run["states"]}
    # a: 0-2 min; my__w: 2-3.5 min; the current visit of a is not counted
    assert spent["a"] == 120.0 and spent["my__w"] == 90.0
    assert spent["g"] is None


def test_spent_skips_a_visit_without_times(flow, env, session):
    rid = start(flow, env)
    flow.next_step(rid, "again", env[1], cmd="flow")
    rewrite(env, rid, started_at="")
    [run] = runs(flow, env)
    assert {s["id"]: s["spent"] for s in run["states"]}["a"] is None


def test_matches_a_session_that_only_ran_next(flow, env, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    rid = start(flow, env)
    [before] = runs(flow, env)
    assert before["current_since"] == before["started_at"]
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")
    flow.next_step(rid, "again", env[1], cmd="flow")
    for sid in ("s1", "s2"):
        [run] = runs(flow, env, sid)
        assert run["run_id"] == rid
        assert run["current_since"] == saved(env, rid)["history"][-1]["at"]
    assert runs(flow, env, "s3") == []


def test_empty_session_matches_nothing(flow, env):
    start(flow, env)  # no CLAUDE_CODE_SESSION_ID: session_id == ""
    assert flow.progress_data("", env[1]) == {"schema": 1, "runs": []}


def test_missing_timestamps_are_null(flow, env, session):
    rid = start(flow, env)
    rewrite(env, rid, started_at="")
    [run] = runs(flow, env)
    assert run["started_at"] is None and run["current_since"] is None


@pytest.mark.parametrize(
    "edit,expected",
    [("prompt", "changed"), ("lint_error", "missing"), ("delete", "missing")],
)
def test_definition_state(flow, env, session, edit, expected):
    start(flow, env)
    path = env[0]
    if edit == "prompt":
        path.write_text(ROOT_DEF.replace('"Gate"', '"Gate!"'), encoding="utf-8")
    elif edit == "lint_error":
        path.write_text(ROOT_DEF.replace('goto = "e"', 'goto = "nope"'), "utf-8")
    else:
        path.unlink()
    [run] = runs(flow, env)
    assert run["definition_state"] == expected
    assert bool(run["states"]) == (expected == "changed")
    assert run["current"] == "a"


def test_runs_are_newest_first(flow, env, session):
    first, second = start(flow, env), start(flow, env)
    os.utime(env[1] / f"{first}.json", (2_000_000_000, 2_000_000_000))
    os.utime(env[1] / f"{second}.json", (1_000_000_000, 1_000_000_000))
    found = runs(flow, env)
    assert [r["run_id"] for r in found] == [first, second]
    assert datetime.fromisoformat(found[0]["updated_at"]).timestamp() == 2_000_000_000


def test_corrupt_run_files_are_skipped(flow, env, session):
    good = start(flow, env)
    bad_history = start(flow, env)
    rewrite(env, bad_history, history=[1])
    (env[1] / "broken.json").write_bytes(b"{")
    (env[1] / "binary.json").write_bytes(b"\xff\xfe")
    assert [r["run_id"] for r in runs(flow, env)] == [good]


def test_missing_state_dir_is_empty_and_not_created(flow, tmp_path):
    state_dir = tmp_path / "nothing"
    assert flow.progress_data("s1", state_dir) == {"schema": 1, "runs": []}
    assert not state_dir.exists()


def snapshot(root):
    return {
        str(p.relative_to(root)): (
            p.read_bytes() if p.is_file() else None,
            p.stat().st_mtime_ns,
        )
        for p in root.rglob("*")
    }


def test_progress_writes_nothing(flow, env, session, capsys, tmp_path):
    start(flow, env)
    before = snapshot(tmp_path)
    argv = ["progress", "--session", "s1", "--json", "--state-dir", str(env[1])]
    assert flow.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["schema"] == 1 and len(out["runs"]) == 1
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "argv", [["progress", "--json"], ["progress", "--session", "s1"]]
)
def test_cli_requires_session_and_json(flow, argv):
    with pytest.raises(SystemExit) as e:
        flow.main(argv)
    assert e.value.code == 2
