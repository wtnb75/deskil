"""A subagent that reported a delegated step must not drive the run any further."""

import json
import re

import pytest

DEF = """\
schema = 1
start = "work"

[states.work]
prompt = "Work"
delegate = "worker"
goto = "check"

[states.check]
prompt = "Check"
goto = "more"

[states.more]
prompt = "More"
delegate = "worker"
goto = "merge"

[states.merge]
prompt = "Merge"
goto = "done"

[states.done]
prompt = "Done"
end = true
"""


@pytest.fixture
def run(flow, write_def, tmp_path, monkeypatch):
    """A run started by the session `parent`; `step(session)` runs `next` as `session`."""
    path = write_def(tmp_path, DEF)
    state_dir = tmp_path / "runs"
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.setenv("OPENCODE_SESSION_ID", "parent")
    out = flow.start_run(path, state_dir, cmd="flow")
    rid = re.search(r"\(run: ([^)]+)\)", out).group(1)

    def step(session, **kw):
        monkeypatch.setenv("OPENCODE_SESSION_ID", session)
        return flow.next_step(rid, None, state_dir, cmd="flow", **kw)

    def current():
        data = json.loads((state_dir / f"{rid}.json").read_text(encoding="utf-8"))
        return data["current"]

    step.current = current
    return step


def test_subagent_cannot_advance_after_its_delegated_step(flow, run):
    run("child")
    with pytest.raises(flow.FlowError, match="already reported a delegated step"):
        run("child")
    assert run.current() == "check"


def test_caller_continues_and_a_new_subagent_takes_the_next_delegated_step(run):
    run("child-1")
    run("parent")
    run("child-2")
    run("parent")
    assert run.current() == "done"


def test_caller_that_ran_a_delegated_step_itself_is_not_refused(run):
    run("parent")
    run("parent")
    assert run.current() == "more"


def test_new_session_that_ran_no_delegated_step_can_continue(run):
    run("child")
    run("resumed")
    assert run.current() == "more"


def test_force_overrides_the_refusal(run):
    run("child")
    run("child", force=True)
    assert run.current() == "more"


def test_claude_code_sessions_are_not_restricted(run, monkeypatch):
    # Claude Code subagents share the caller's session id, so it cannot tell them apart.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "other")
    run("unused")
    run("unused")
    assert run.current() == "more"
