"""timeline.py: view model and the self-contained HTML page."""

import json
import re

import timeline
import usage


def visit(state, start, end, *, gate=False, tok=100, agents=(), n=1):
    base = {
        "state": state,
        "visit": n,
        "start": f"2026-11-24T10:00:{start:02d}.000+00:00",
        "end": f"2026-11-24T10:00:{end:02d}.000+00:00",
        "gate": gate,
        "open": False,
        "turns": 1,
        "tool_calls": 0,
        "sub_total": 0,
        "agents": list(agents),
    }
    if tok is None:
        base.update(input=None, cache_create=None, cache_read=None, output=None)
    else:
        base.update(input=tok, cache_create=0, cache_read=0, output=0)
    return base


def agent(name, start, end, tok):
    return {
        "name": name,
        "start": f"2026-11-24T10:00:{start:02d}.000+00:00",
        "end": f"2026-11-24T10:00:{end:02d}.000+00:00",
        "input": tok,
        "cache_create": 0,
        "cache_read": 0,
        "output": 0,
        "turns": 1,
        "tool_calls": 0,
    }


def build(tl, definition="a/b/c/flow.toml"):
    return timeline.build_view(run_id="r1", definition=definition, timeline=tl)


def test_build_view_labels_repeated_states_with_visit_number():
    view = build(
        [
            visit("write", 0, 10, n=1),
            visit("test", 10, 20),
            visit("write", 20, 30, n=2),
        ]
    )
    assert [v["label"] for v in view["visits"]] == ["write #1", "test", "write #2"]
    assert view["note"] == "c/flow.toml"
    assert view["total_sec"] == 30


def test_build_view_totals_include_subagents():
    view = build(
        [
            visit("review", 0, 30, tok=10, agents=[agent("a", 0, 10, 5)]),
            visit("gate", 30, 50, gate=True, tok=0),
        ]
    )
    assert view["tokens"] == 15
    assert view["wait_sec"] == 20
    assert view["visits"][0]["tok"] == 10
    assert view["visits"][0]["subs"] == [["a", 0.0, 10.0, 5]]


def test_build_view_passes_tools_of_visits_and_subagents():
    ag = agent("a", 0, 10, 5)
    ag["tools"] = {"Grep": 2}
    v = visit("review", 0, 30, agents=[ag])
    v["tools"] = {"Bash": 3, "Read": "bad", "Edit": 0, 5: 1}
    view = build([v])
    out = view["visits"][0]
    # only positive integer counts under a string name are kept
    assert out["tools"] == {"Bash": 3}
    assert out["sub_tools"] == [{"Grep": 2}]
    # entries from an older usage.json have no tools at all
    old = build([visit("x", 0, 10, agents=[agent("a", 0, 5, 1)])])["visits"][0]
    assert old["tools"] == {} and old["sub_tools"] == [{}]


def test_build_view_splits_waits_inside_a_step_from_the_work():
    work = visit("write", 0, 50)
    work["wait_sec"] = 40.0
    over = visit("long", 10, 20)
    over["wait_sec"] = 99.0  # more than the visit lasted: clamped
    view = build([work, over])
    assert [v["wait"] for v in view["visits"]] == [40.0, 10.0]
    assert view["wait_sec"] == 40 + 10
    assert view["total_sec"] == 50 + 10


def test_build_view_splits_a_gate_into_work_and_wait():
    gate = visit("gate", 50, 59, gate=True)
    gate["wait_sec"] = 5.0  # the part of the visit spent waiting for a person
    view = build([gate])
    v = view["visits"][0]
    # work comes before the approval, so a gate with a measured wait is drawn like any step
    assert (v["gate"], v["wait"], v["sec"]) == (False, 5.0, 9.0)
    assert view["wait_sec"] == 5.0
    assert view["tokens_state"] == "known"


def test_build_view_gate_without_a_usable_wait_is_a_wait_as_a_whole():
    for wait in (None, 0.0, 9.0, 99.0):  # none measured, or it covers the whole visit
        gate = visit("gate", 50, 59, gate=True)
        gate["wait_sec"] = wait
        view = build([gate])
        assert view["visits"][0]["gate"] is True
        assert view["visits"][0]["wait"] == 0.0
        assert view["wait_sec"] == 9.0


def _gate_with_wait(state, start, end, wait, **kw):
    v = visit(state, start, end, gate=True, **kw)
    v["wait_sec"] = wait
    return v


def test_build_view_split_gate_with_unknown_tokens_makes_the_state_partial():
    view = build([visit("a", 0, 5), _gate_with_wait("g", 5, 9, 2.0, tok=None)])
    assert view["tokens_state"] == "partial"


def test_build_view_ignores_unreadable_wait_values():
    for bad in (None, "x", -5, float("nan"), True):
        v = visit("x", 0, 10)
        v["wait_sec"] = bad
        assert build([v])["visits"][0]["wait"] == 0.0
    assert build([visit("x", 0, 10)])["visits"][0]["wait"] == 0.0  # key missing


def test_page_draws_the_wait_inside_a_step_apart_from_the_work():
    html = timeline.render_html([build([visit("x", 0, 10)])])
    assert "waiting for a person inside this step" in html


def test_page_shows_tool_names_escaped():
    v = visit("x", 0, 10)
    v["tools"] = {"<img src=x onerror=alert(1)>": 1}
    html = timeline.render_html([build([v])])
    assert "<img src=x" not in html
    assert "tools" in html and "esc(" in html


def test_build_view_none_tokens_are_unknown_not_zero():
    view = build([visit("x", 0, 10, tok=None)])
    v = view["visits"][0]
    assert (v["known"], v["tok"]) == (False, 0)


def test_build_view_tokens_state_known_partial_unknown():
    assert build([visit("a", 0, 5), visit("g", 5, 9, gate=True)])["tokens_state"] == (
        "known"
    )
    partial = build([visit("a", 0, 5), visit("b", 5, 9, tok=None)])
    assert partial["tokens_state"] == "partial"
    assert partial["tokens"] == 100
    unknown = build([visit("a", 0, 5, tok=None), visit("g", 5, 9, gate=True, tok=None)])
    assert unknown["tokens_state"] == "unknown"
    assert unknown["tokens"] == 0


def test_build_view_gate_only_and_empty_timelines_are_known():
    assert build([visit("g", 0, 5, gate=True)])["tokens_state"] == "known"
    assert build([])["tokens_state"] == "known"


def test_build_view_history_fallback_timeline_is_unknown():
    from test_timeline_data import _kw

    tl = usage.timeline_from_history(**_kw())
    assert build(tl)["tokens_state"] == "unknown"
    views = [build(tl)]
    assert _extract(timeline.render_html(views))["runs"][0]["tokens_state"] == (
        "unknown"
    )


def test_build_view_clamps_subagent_offsets_into_the_visit():
    view = build(
        [visit("r", 10, 20, agents=[agent("a", 5, 8, 1), agent("b", 18, 40, 1)])]
    )
    subs = view["visits"][0]["subs"]
    assert subs[0][1] == 0
    for _, off, dur, _ in subs:
        assert off >= 0 and off + dur <= 10


def test_build_view_zero_length_visit_has_no_subs():
    view = build([visit("r", 10, 10, agents=[agent("a", 10, 11, 1)])])
    assert view["visits"][0]["sec"] == 0
    assert view["visits"][0]["subs"] == []


def test_build_view_empty_timeline():
    view = build([])
    assert view["total_sec"] == 0
    assert view["visits"] == []
    assert view["tokens"] == 0


def _extract(html):
    m = re.search(
        r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL
    )
    assert m
    return json.loads(m.group(1))


def test_render_html_embeds_data_that_roundtrips():
    views = [
        build([visit('a</script><!--"&日本語', 0, 5)]),
        build([]),
    ]
    views[0]["id"] = "x</script> "
    html = timeline.render_html(views)
    assert _extract(html)["runs"] == views
    assert html.count("</script>") == 2


def test_render_html_has_no_external_references():
    html = timeline.render_html([build([visit("a", 0, 5)])])
    assert "http://" not in html and "https://" not in html


def test_render_html_is_a_complete_document():
    html = timeline.render_html([])
    assert html.startswith("<!doctype html>")
    assert "<title>Flow Timeline</title>" in html
    assert "prefers-color-scheme" in html
    assert "__DATA__" not in html


def test_render_html_handles_no_runs():
    html = timeline.render_html([])
    assert _extract(html) == {"runs": []}


def test_build_view_carries_open_flag():
    running = visit("a", 5, 9)
    running["open"] = True
    view = build([visit("a", 0, 5), running])
    assert [v["open"] for v in view["visits"]] == [False, True]
    legacy = visit("a", 0, 5)
    del legacy["open"]
    assert build([legacy])["visits"][0]["open"] is False


def test_build_view_gate_visit_keeps_its_tokens_and_subs():
    view = build([visit("g", 0, 20, gate=True, tok=30, agents=[agent("a", 0, 10, 5)])])
    v = view["visits"][0]
    assert (v["gate"], v["tok"], v["subs"]) == (True, 30, [["a", 0.0, 10.0, 5]])
    assert view["tokens"] == 35
    assert view["wait_sec"] == 20


def test_build_view_uses_agent_names_for_subs():
    view = build([visit("r", 0, 20, agents=[agent("Review", 0, 5, 1)] * 2)])
    assert [s[0] for s in view["visits"][0]["subs"]] == ["Review", "Review"]


def test_build_view_never_emits_non_finite_numbers():
    nan, inf = float("nan"), float("inf")
    bad = visit("a", 0, 10, tok=0)
    bad["input"] = nan
    worse = visit("b", 10, 20, agents=[agent("x", 10, 15, 1)])
    worse["agents"][0]["output"] = inf
    view = build([bad, worse])
    assert view["visits"][0]["known"] is False and view["visits"][0]["tok"] == 0
    assert view["visits"][1]["known"] is False
    assert view["tokens"] == view["tokens"]  # not NaN
    text = json.dumps(view, allow_nan=False)
    assert "NaN" not in text and "Infinity" not in text
    timeline.render_html([view])


def test_render_html_refuses_non_finite_numbers():
    import pytest

    view = build([visit("a", 0, 5)])
    view["total_sec"] = float("nan")
    with pytest.raises(ValueError):
        timeline.render_html([view])


def test_page_script_has_the_testable_helpers_and_new_text():
    html = timeline.render_html([])
    for name in ("function clipRate(", "function fmtDur(", "function tickStep("):
        assert name in html
    assert "tokens in this step" in html  # gate tooltip shows its own tokens
    assert "running" in html


def test_page_script_shows_the_tooltip_for_tap_and_keyboard_and_keeps_it_on_screen():
    html = timeline.render_html([])
    assert 'addEventListener("click"' in html  # tap
    assert '"Escape"' in html  # keyboard dismiss
    assert "innerHeight" in html  # vertical clamp
    assert "aria-describedby" in html
