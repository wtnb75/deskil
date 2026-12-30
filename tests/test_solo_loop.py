"""`solo loop`: the run record, start and report."""

import dataclasses
import datetime
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import solo
import solo_config as sc
import solo_loop as sl
import solo_proc
from solo_helpers import git, item_text, make_repo, push_exact_path, push_to_main

NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture(autouse=True)
def _state_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")


def settle(root: Path, config_on_main: bool = True) -> None:
    """Commit whatever is changed and push it (nothing to do when the tree is clean).

    Pushed, because `loop start` refuses backlog and config commits that are not on origin.
    To a side branch: the local history stays as it is. The config also goes to origin's
    main (nothing else does), because `loop start` wants the same config there.
    """
    if git(root, "status", "--porcelain").strip():
        git(root, "add", "-A")
        git(root, "commit", "-qm", "settle")
        head = git(root, "rev-parse", "HEAD").strip()
        git(root, "push", "-q", "origin", f"HEAD:refs/heads/settle/{head}")
    path = ".solo/config.toml"
    text = (root / path).read_text(encoding="utf-8")
    if config_on_main and git(root, "show", f"origin/main:{path}") != text:
        push_exact_path(
            SimpleNamespace(work=root), "main", path, text, root.parent / "settle-index"
        )


def cfg_with(root: Path, loop_toml: str = "") -> sc.Config:
    (root / ".solo/config.toml").write_text(loop_toml, encoding="utf-8")
    return sc.load_config(root)


# --- state dir ---


def test_state_dir_precedence(repo, monkeypatch, tmp_path):
    cfg = cfg_with(repo.work, '[loop]\nstate_dir = "~/solo-state"\n')
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert sl.state_dir(cfg) == tmp_path / "home" / "solo-state"
    monkeypatch.setenv("SOLO_STATE_DIR", str(tmp_path / "env-state"))
    assert sl.state_dir(cfg) == tmp_path / "env-state"


def test_state_dir_default_is_the_git_common_dir(repo):
    cfg = cfg_with(repo.work)
    assert sl.state_dir(cfg) == (repo.work / ".git" / "solo").resolve()


def test_state_dir_relative_setting_starts_at_the_main_worktree(repo):
    cfg = cfg_with(repo.work, '[loop]\nstate_dir = "rel/state"\n')
    assert sl.state_dir(cfg) == (repo.work / "rel" / "state").resolve()


def test_state_survives_removing_the_worktree(repo, tmp_path):
    wt = tmp_path / "wt"
    git(repo.work, "worktree", "add", "-q", "--detach", str(wt))
    cfg = sc.load_config(wt) if (wt / ".solo/config.toml").exists() else None
    assert cfg is not None
    run = sl.start_run(cfg, NOW)
    git(repo.work, "worktree", "remove", "--force", str(wt))
    again = sl.load_run(sc.load_config(repo.work), run.id)
    assert again.id == run.id


# --- start ---


def test_start_creates_a_record(repo):
    cfg = cfg_with(repo.work)
    run = sl.start_run(cfg, NOW)
    assert run.id == "20261213-090000"
    data = json.loads((sl.state_dir(cfg) / "loop" / f"{run.id}.json").read_text())
    assert data["processed"] == 0 and data["tried"] == [] and data["failed"] == []


def test_start_saves_the_merge_mode_and_a_later_config_change_does_not_alter_it(repo):
    cfg = cfg_with(repo.work, '[loop]\nmerge = "never"\n')
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    assert run.merge_mode == "handoff"
    cfg2 = cfg_with(repo.work, '[loop]\nmerge = "auto"\n')
    assert sl.load_run(cfg2, run.id).merge_mode == "handoff"
    settle(repo.work)
    assert sl.start_run(cfg2, NOW + datetime.timedelta(seconds=5)).merge_mode == "merge"


def test_cli_loop_mode_prints_the_mode_of_the_run(repo, monkeypatch, capsys):
    cfg = cfg_with(repo.work, '[loop]\nmerge = "never"\n')
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "mode", "--run", run.id]) == 0
    assert capsys.readouterr().out.strip() == "handoff"


def test_a_run_record_without_merge_mode_is_a_merge_run(repo):
    cfg = cfg_with(repo.work)
    run = sl.start_run(cfg, NOW)
    path = sl.state_dir(cfg) / "loop" / f"{run.id}.json"
    data = json.loads(path.read_text())
    data.pop("merge_mode")
    path.write_text(json.dumps(data))
    assert sl.load_run(cfg, run.id).merge_mode == "merge"


def test_report_lists_the_handed_over_items_with_their_urls(repo):
    cfg = cfg_with(repo.work, '[loop]\nmerge = "never"\n')
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    run.handed_over = [{"id": "B-012", "url": "https://example.test/pr/1"}]
    run.processed = 1
    text = sl.report(cfg, run)
    assert "B-012: https://example.test/pr/1" in text
    assert "1 item(s) processed" in text


def test_start_refuses_dirty_backlog_with_publish_guidance(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    (repo.work / "docs/backlog/B-009.md").write_text(item_text(), encoding="utf-8")
    with pytest.raises(sc.SoloError, match="deskil solo publish") as error:
        sl.start_run(cfg, NOW)
    assert "pull request made by hand" not in str(error.value)


def test_start_allows_other_uncommitted_changes(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    (repo.work / "notes.txt").write_text("wip\n", encoding="utf-8")
    assert sl.start_run(cfg, NOW).id


def test_start_refuses_a_changed_config(repo):
    settle(repo.work)
    cfg = cfg_with(repo.work, "[loop]\nmax_items = 2\n")
    with pytest.raises(sc.SoloError, match="deskil solo publish") as error:
        sl.start_run(cfg, NOW)
    assert "pull request made by hand" in str(error.value)


def _assert_refused(repo, monkeypatch, capsys, *texts: str) -> None:
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 1
    err = capsys.readouterr().err
    for text in texts:
        assert text in err
    assert not list((sl.state_dir(sc.load_config(repo.work)) / "loop").glob("*.json"))


def test_start_refuses_a_config_that_is_not_on_the_default_branch(
    repo, monkeypatch, capsys
):
    cfg_with(repo.work, "[loop]\nmax_items = 2\n")
    settle(repo.work, config_on_main=False)  # on a side branch of origin only
    _assert_refused(
        repo, monkeypatch, capsys, ".solo/config.toml", "origin/main", "solo sync"
    )


def test_start_fetches_and_refuses_a_stale_config(repo, monkeypatch, capsys):
    (repo.seed / ".solo/config.toml").write_text(
        '[loop]\nmerge = "never"\n', encoding="utf-8"
    )
    git(repo.seed, "commit", "-qam", "config")
    git(repo.seed, "push", "-q", "origin", "main")  # `work` has not fetched
    _assert_refused(repo, monkeypatch, capsys, "solo sync")

    assert solo.main(["sync"]) == 0
    assert sl.start_run(sc.load_config(repo.work), NOW).merge_mode == "handoff"


def test_start_refuses_a_config_that_origin_does_not_have(repo, monkeypatch, capsys):
    git(repo.seed, "rm", "-q", ".solo/config.toml")
    git(repo.seed, "commit", "-qm", "drop config")
    git(repo.seed, "push", "-q", "origin", "main")
    _assert_refused(repo, monkeypatch, capsys, ".solo/config.toml differs")


@pytest.mark.parametrize("setting", ["autocrlf", "text=auto"])
def test_start_allows_a_config_committed_with_crlf(repo, tmp_path, setting):
    push_exact_path(
        repo,
        "main",
        ".solo/config.toml",
        "[loop]\r\nmax_items = 2\r\n",
        tmp_path / "crlf-index",
    )
    if setting == "autocrlf":
        git(repo.work, "config", "core.autocrlf", "true")
    else:
        (repo.work / ".git/info/attributes").write_text("* text=auto\n")
    git(repo.work, "merge", "-q", "--ff-only", "origin/main")

    assert sl.start_run(sc.load_config(repo.work), NOW).id


def test_start_allows_other_files_that_differ_from_origin(repo):
    push_to_main(repo, {"src/x.py": "x = 3\n"})
    assert sl.start_run(sc.load_config(repo.work), NOW).id


def test_start_refuses_when_the_fetch_fails(repo, tmp_path, monkeypatch, capsys):
    git(repo.work, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    _assert_refused(repo, monkeypatch, capsys, "git fetch failed", "gone.git")


def test_start_refuses_a_backlog_file_moved_out_of_the_backlog(repo):
    cfg = cfg_with(repo.work)
    (repo.work / "docs/backlog/B-009.md").write_text(item_text(), encoding="utf-8")
    settle(repo.work)
    git(repo.work, "mv", "docs/backlog/B-009.md", "moved.md")
    with pytest.raises(sc.SoloError, match="docs/backlog/B-009.md"):
        sl.start_run(cfg, NOW)


def test_start_ignores_solo_cache(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    (repo.work / ".solo/cache").mkdir()
    (repo.work / ".solo/cache/x").write_text("x", encoding="utf-8")
    assert sl.start_run(cfg, NOW).id


@pytest.mark.parametrize("value", [0, 101, -1])
def test_max_items_must_be_between_1_and_100(repo, value):
    (repo.work / ".solo/config.toml").write_text(
        f"[loop]\nmax_items = {value}\n", encoding="utf-8"
    )
    assert any("max_items" in p for p in sc.config_problems(repo.work))
    with pytest.raises(sc.SoloError, match="max_items"):
        sc.load_config(repo.work)


def test_start_checks_max_items_itself(repo):
    cfg = cfg_with(repo.work)
    bad = dataclasses.replace(cfg, loop={**cfg.loop, "max_items": 0})
    with pytest.raises(sc.SoloError, match="max_items"):
        sl.start_run(bad, NOW)


def test_ci_timeouts_are_known_loop_keys(repo):
    cfg = cfg_with(repo.work, "[loop]\nci_appear_timeout = 5\nci_timeout = 60\n")
    assert cfg.loop["ci_appear_timeout"] == 5 and cfg.loop["ci_timeout"] == 60
    assert cfg_with(repo.work).loop["ci_appear_timeout"] == 120


def test_timeouts_of_local_checks_and_git_are_loop_keys(repo):
    cfg = cfg_with(repo.work, "[loop]\nlocal_check_timeout = 7\ngit_timeout = 9\n")
    assert cfg.loop["local_check_timeout"] == 7 and cfg.loop["git_timeout"] == 9
    assert sc.current_git_timeout() == 9
    cfg = cfg_with(repo.work)
    assert cfg.loop["local_check_timeout"] == 1800 and cfg.loop["git_timeout"] == 120
    assert sc.current_git_timeout() == 120
    with pytest.raises(sc.SoloError, match="git_timeout"):
        cfg_with(repo.work, "[loop]\ngit_timeout = 0\n")
    assert sc.current_git_timeout() == 120  # an invalid value is never remembered


# --- load / save ---


def test_load_latest_run_and_by_id(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    a = sl.start_run(cfg, NOW)
    b = sl.start_run(cfg, NOW + datetime.timedelta(seconds=5))
    assert sl.load_run(cfg, None).id == b.id
    assert sl.load_run(cfg, a.id).id == a.id


def test_load_missing_and_corrupt_run_fail_cleanly(repo):
    cfg = cfg_with(repo.work)
    with pytest.raises(sc.SoloError, match="no loop run"):
        sl.load_run(cfg, None)
    path = sl.state_dir(cfg) / "loop"
    path.mkdir(parents=True)
    (path / "20261213-000000.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(sc.SoloError, match="corrupt"):
        sl.load_run(cfg, "20261213-000000")
    with pytest.raises(sc.SoloError, match="unknown loop run"):
        sl.load_run(cfg, "nope")


# --- report ---


def test_report_lists_merged_failed_stop_and_pending_manual(repo):
    cfg = cfg_with(repo.work)
    done = item_text(
        status="done", closed="2026-12-13", body="## Acceptance\n- [ ] (manual) look\n"
    )
    push_to_main(repo, {"docs/backlog/B-007.md": done})
    run = sl.LoopRun(
        id="r1",
        started="2026-12-13T09:00:00",
        processed=2,
        tried=["B-007", "B-008"],
        consecutive_failures=1,
        merged=["B-007"],
        failed=[
            {"id": "B-008", "reason": "tests did not pass", "pr": "https://x/pull/9"}
        ],
        stop="max-items: 2 items processed",
    )
    out = sl.report(cfg, run)
    assert "merged: B-007" in out
    assert "B-008: tests did not pass (https://x/pull/9)" in out
    assert "max-items" in out
    assert "B-007 #1: (manual) look" in out
    assert "deskil solo check <ID> <n>" in out


# --- CLI ---


def test_cli_start_and_report(repo, monkeypatch, capsys):
    cfg_with(repo.work)
    settle(repo.work)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("run: ")
    run_id = out.split()[1]
    assert solo.main(["loop", "report", "--run", run_id]) == 0
    assert run_id in capsys.readouterr().out


def test_cli_start_refusal_exits_1(repo, monkeypatch, capsys):
    cfg_with(repo.work, "# changed\n")  # left uncommitted
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 1
    assert "solo:" in capsys.readouterr().err


# --- loop next ---

READY_BODY = "## Acceptance\n- [ ] it works\n"


def ready(title="r", priority="P2", depends=None):
    return item_text(
        title=title, status="ready", priority=priority, depends=depends, body=READY_BODY
    )


def next_setup(
    repo, fake_gh, files, loop_toml="", prs="[]"
):  # prs=None: register nothing
    if files:
        push_to_main(repo, files)
    cfg = cfg_with(repo.work, loop_toml)
    settle(repo.work)
    if prs is not None:
        fake_gh.on("pr list", stdout=prs)
    return cfg, sl.start_run(cfg, NOW)


def run_next(cfg, run, now=1000.0):
    warnings: list[str] = []
    out = sl.next_item(cfg, run, now, warn=warnings.append)
    return out, warnings


def test_next_picks_the_highest_priority_unblocked_ready_item(repo, fake_gh):
    cfg, run = next_setup(
        repo,
        fake_gh,
        {
            "docs/backlog/B-010.md": ready(priority="P2"),
            "docs/backlog/B-011.md": ready(priority="P1"),
            "docs/backlog/B-012.md": ready(priority="P1", depends=["B-013"]),
            "docs/backlog/B-013.md": item_text(status="todo"),
            "docs/backlog/B-014.md": item_text(status="done", closed="2026-12-01"),
        },
    )
    (item, msg), _ = run_next(cfg, run)
    assert (item, msg) == ("B-011", "")
    assert sl.load_run(cfg, run.id).tried == ["B-011"]


def test_next_reads_origin_not_the_working_tree(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {})
    (repo.work / "docs/backlog/B-020.md").write_text(ready(), encoding="utf-8")
    (item, msg), _ = run_next(cfg, run)
    assert item is None and msg.startswith("no-ready")


def test_tried_item_is_not_picked_again_in_the_same_run(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    assert run_next(cfg, run)[0][0] == "B-010"
    assert run_next(cfg, sl.load_run(cfg, run.id))[0][0] is None


def test_item_with_an_open_pr_is_skipped_even_if_ready(repo, fake_gh):
    prs = json.dumps(
        [{"number": 5, "headRefName": "solo/B-010-2", "isDraft": True, "url": "u"}]
    )
    cfg, run = next_setup(
        repo,
        fake_gh,
        {"docs/backlog/B-010.md": ready(), "docs/backlog/B-011.md": ready()},
        prs=prs,
    )
    assert run_next(cfg, run)[0][0] == "B-011"


def test_stop_at_max_items(repo, fake_gh):
    cfg, run = next_setup(
        repo, fake_gh, {"docs/backlog/B-010.md": ready()}, "[loop]\nmax_items = 2\n"
    )
    run.processed = 2
    sl.save_run(cfg, run)
    (item, msg), _ = run_next(cfg, run)
    assert item is None and msg.startswith("max-items:")
    assert sl.load_run(cfg, run.id).stop == msg


def test_stop_after_consecutive_failures(repo, fake_gh):
    cfg, run = next_setup(
        repo,
        fake_gh,
        {"docs/backlog/B-010.md": ready()},
        "[loop]\nmax_consecutive_failures = 2\n",
    )
    run.consecutive_failures = 2
    assert run_next(cfg, run)[0][1].startswith("failures:")


def test_stop_when_open_impl_prs_reach_the_limit(repo, fake_gh):
    def pr(n, head):
        return {"number": n, "headRefName": head, "isDraft": False, "url": "u"}

    prs = json.dumps(
        [pr(1, "solo/B-001"), pr(2, "solo/B-002-2"), pr(3, "solo/backlog-20261213-1")]
    )
    files = {"docs/backlog/B-010.md": ready()}
    cfg, run = next_setup(repo, fake_gh, files, "[loop]\nmax_open_prs = 3\n", prs)
    assert run_next(cfg, run)[0][0] == "B-010"  # backlog PRs do not count: only 2
    prs3 = json.dumps([pr(1, "solo/B-001"), pr(2, "solo/B-002-2"), pr(4, "solo/B-004")])
    fake_gh.on("pr list", stdout=prs3)
    assert run_next(cfg, run)[0][1].startswith("open-prs:")


def test_open_impl_prs_leaves_out_pull_requests_from_forks(repo, fake_gh):
    def pr(n, fork):
        return {"number": n, "headRefName": "solo/B-010", "isCrossRepository": fork}

    fake_gh.on("pr list", stdout=json.dumps([pr(5, False), pr(9, True)]))
    assert [p["number"] for p in sl.open_impl_prs(sc.load_config(repo.work))] == [5]
    fields = fake_gh.calls()[-1][fake_gh.calls()[-1].index("--json") + 1].split(",")
    assert {"isCrossRepository", "headRefOid"} <= set(fields)


@pytest.mark.parametrize("window", ["five_hour", "seven_day"])
def test_stop_when_rate_limit_is_low(repo, fake_gh, window):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    other = "seven_day" if window == "five_hour" else "five_hour"
    status = {
        "rate_limits": {window: {"used_percentage": 85}, other: {"used_percentage": 1}}
    }
    sl.save_rate_limits(json.dumps(status), now=1000.0)
    (item, msg), _ = run_next(cfg, run, now=1010.0)
    assert item is None and msg.startswith("rate-limit:") and window in msg


def test_rate_limit_unknown_warns_and_continues(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    (item, _), warnings = run_next(cfg, run)
    assert item == "B-010" and any("rate limit" in w for w in warnings)


# --- cost limit (max_cost_usd) ---


def write_cost(usd, saved_at, limits=None, session="S1"):
    path = sl.rate_limits_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"saved_at": saved_at, "rate_limits": limits or {}}
    if usd is not None:
        data.update({"cost_usd": usd, "cost_saved_at": saved_at})
        if session is not None:
            data["session_id"] = session
    path.write_text(json.dumps(data), encoding="utf-8")


def test_limits_kept_by_a_cost_only_reading_are_still_used(monkeypatch):
    # the file the solo mod writes for a measurement with a cost and no limits
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    path = sl.rate_limits_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "saved_at": 1000.0,
        "rate_limits": {"five_hour": {"used_percentage": 85}},
        "cost_usd": 3,
        "cost_saved_at": 1600.0,
        "session_id": "S1",
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert sl.read_remaining(1700.0).five_hour == 15
    assert sl.read_cost(1700.0) == (3.0, None)


def cost_setup(repo, fake_gh, start_usd, loop_toml="[loop]\nmax_cost_usd = 5\n"):
    push_to_main(repo, {"docs/backlog/B-010.md": ready()})
    cfg = cfg_with(repo.work, loop_toml)
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    t = NOW.timestamp()
    if start_usd is not None:
        write_cost(start_usd, t)
    return cfg, sl.start_run(cfg, NOW), t


def test_start_records_the_cost_at_the_start(repo, fake_gh):
    cfg, run, _ = cost_setup(repo, fake_gh, 12.5)
    assert run.start_cost_usd == 12.5
    assert sl.load_run(cfg, run.id).start_cost_usd == 12.5


def test_start_without_a_cost_reading_records_none(repo, fake_gh):
    _cfg, run, _ = cost_setup(repo, fake_gh, None)
    assert run.start_cost_usd is None


def test_stop_when_the_cost_since_the_start_reaches_the_limit(repo, fake_gh):
    cfg, run, t = cost_setup(repo, fake_gh, 12.5)
    write_cost(16.0, t + 60)
    (item, _), _w = run_next(cfg, run, now=t + 65)
    assert item == "B-010"  # 3.5 spent: below 5
    write_cost(17.5, t + 120)  # exactly 5.0 since the start
    (item, msg), _w = run_next(cfg, run, now=t + 125)
    assert item is None and msg.startswith("cost:")
    assert sl.load_run(cfg, run.id).stop == msg


def test_cost_limit_unset_changes_nothing(repo, fake_gh):
    cfg, run, t = cost_setup(repo, fake_gh, 1.0, loop_toml="")
    write_cost(999.0, t + 60)
    (item, _), warnings = run_next(cfg, run, now=t + 65)
    assert item == "B-010" and not any("cost" in w for w in warnings)


def test_cost_reading_missing_or_stale_warns_and_continues(repo, fake_gh):
    cfg, run, t = cost_setup(repo, fake_gh, 1.0)
    write_cost(None, t + 60)  # no cost in the file
    (item, _), warnings = run_next(cfg, run, now=t + 65)
    assert item == "B-010" and any("cost" in w for w in warnings)
    write_cost(100.0, t + 60)
    run.tried.clear()
    (item, _), warnings = run_next(cfg, run, now=t + 60 + sl.RATE_LIMIT_MAX_AGE + 1)
    assert item == "B-010" and any("cost" in w and "stale" in w for w in warnings)


def test_cost_without_a_start_reading_warns_and_continues(repo, fake_gh):
    cfg, run, t = cost_setup(repo, fake_gh, None)
    write_cost(100.0, t + 60)
    (item, _), warnings = run_next(cfg, run, now=t + 65)
    assert item == "B-010" and any("loop started" in w for w in warnings)


def test_read_cost_returns_the_cost_only_of_its_own_session(repo, fake_gh):
    _cfg, _run, t = cost_setup(repo, fake_gh, 3.0)
    assert sl.read_cost(t + 1) == (3.0, None)


@pytest.mark.parametrize("session", ["S2", None])
def test_read_cost_ignores_another_or_unmarked_session(repo, fake_gh, session):
    _cfg, _run, t = cost_setup(repo, fake_gh, None)
    write_cost(3.0, t, session=session)
    cost, warning = sl.read_cost(t + 1)
    assert cost is None and "session" in warning


def test_read_cost_without_the_session_env_ignores_the_cost(repo, fake_gh, monkeypatch):
    _cfg, _run, t = cost_setup(repo, fake_gh, 3.0)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    cost, warning = sl.read_cost(t + 1)
    assert cost is None and "CLAUDE_CODE_SESSION_ID" in warning


def test_start_does_not_record_the_cost_of_another_session(repo, fake_gh):
    push_to_main(repo, {"docs/backlog/B-010.md": ready()})
    cfg = cfg_with(repo.work, "[loop]\nmax_cost_usd = 5\n")
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    write_cost(12.5, NOW.timestamp(), session="S2")
    assert sl.start_run(cfg, NOW).start_cost_usd is None


def test_limit_is_ignored_when_another_session_overwrites_the_cost(repo, fake_gh):
    cfg, run, t = cost_setup(repo, fake_gh, 12.5)
    write_cost(99.0, t + 60, session="S2")
    (item, _), warnings = run_next(cfg, run, now=t + 65)
    assert item == "B-010" and any("another session" in w for w in warnings)


def test_statusline_save_keeps_the_saved_cost(repo, fake_gh):
    _cfg, _run, t = cost_setup(repo, fake_gh, 3.0)
    status = {"rate_limits": {"five_hour": {"used_percentage": 5}}}
    assert sl.save_rate_limits(json.dumps(status), now=t + 10)
    data = json.loads(sl.rate_limits_path().read_text())
    assert data["cost_usd"] == 3.0 and data["cost_saved_at"] == t
    assert data["session_id"] == "S1"
    assert data["rate_limits"]["five_hour"]["used_percentage"] == 5


@pytest.mark.parametrize("value", ["0", "-1", '"5"', "true"])
def test_config_rejects_a_bad_max_cost_usd(repo, value):
    (repo.work / ".solo/config.toml").write_text(f"[loop]\nmax_cost_usd = {value}\n")
    assert any("max_cost_usd" in p for p in sc.config_problems(repo.work))


def test_config_accepts_an_int_or_float_max_cost_usd(repo):
    for value in ("5", "2.5"):
        (repo.work / ".solo/config.toml").write_text(
            f"[loop]\nmax_cost_usd = {value}\n"
        )
        assert sc.config_problems(repo.work) == []


# --- opencode cost and usage limits ---


def write_opencode_db(data_home, rows):
    db = data_home / "opencode" / "opencode.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE IF NOT EXISTS session_v2"
        " (id TEXT PRIMARY KEY, parent_id TEXT, cost REAL)"
    )
    con.executemany(
        "INSERT OR REPLACE INTO session_v2 (id, parent_id, cost) VALUES (?, ?, ?)",
        rows,
    )
    con.commit()
    con.close()
    return db


@pytest.fixture
def opencode_cost(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.setenv("OPENCODE_SESSION_ID", "ses-root")
    data_home = tmp_path / "xdg-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    return data_home


@pytest.fixture
def fake_opencode(tmp_path, monkeypatch):
    bindir = tmp_path / "fake-opencode-bin"
    bindir.mkdir()
    args_file = tmp_path / "fake-opencode-args.json"
    script = bindir / "opencode"
    script.write_text(
        f"""#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_OPENCODE_ARGS"], "w") as f:
    json.dump(sys.argv[1:], f)
sys.stdout.write(os.environ.get("FAKE_OPENCODE_STDOUT", ""))
sys.stderr.write(os.environ.get("FAKE_OPENCODE_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_OPENCODE_RC", "0")))
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_OPENCODE_ARGS", str(args_file))
    monkeypatch.delenv("FAKE_OPENCODE_STDOUT", raising=False)
    monkeypatch.delenv("FAKE_OPENCODE_STDERR", raising=False)
    monkeypatch.delenv("FAKE_OPENCODE_RC", raising=False)
    return args_file


def usage_json(rolling, weekly, limited_rolling=False, limited_weekly=False):
    return json.dumps(
        {
            "data": {
                "go": {
                    "rolling": {
                        "percent": rolling,
                        "limited": limited_rolling,
                        "resetsAt": 1798048923000,
                    },
                    "weekly": {
                        "percent": weekly,
                        "limited": limited_weekly,
                        "resetsAt": 1798416000000,
                    },
                }
            }
        }
    )


def test_read_cost_sums_the_opencode_session_and_its_descendants(opencode_cost):
    write_opencode_db(
        opencode_cost,
        [
            ("ses-root", None, 1.25),
            ("ses-child", "ses-root", 0.5),
            ("ses-grandchild", "ses-child", 0.25),
            ("ses-other", None, 9.0),
        ],
    )
    assert sl.read_cost(1000.0) == (2.0, None)


@pytest.mark.parametrize(
    "rows",
    [None, [], [("ses-root", None, 0.0)], [("ses-other", None, 1.0)]],
)
def test_read_cost_opencode_warns_when_unavailable_or_zero(opencode_cost, rows):
    if rows is not None:
        write_opencode_db(opencode_cost, rows)
    cost, warning = sl.read_cost(1000.0)
    assert cost is None and warning is not None and "opencode" in warning


def test_claude_session_id_keeps_the_existing_cost_path(
    repo, fake_gh, opencode_cost, monkeypatch
):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "S1")
    write_opencode_db(opencode_cost, [("ses-root", None, 99.0)])
    write_cost(3.0, 1000.0, session="S1")
    assert sl.read_cost(1001.0) == (3.0, None)


def test_opencode_cost_limit_stops_the_loop(repo, fake_gh, opencode_cost):
    push_to_main(repo, {"docs/backlog/B-010.md": ready()})
    cfg = cfg_with(repo.work, "[loop]\nmax_cost_usd = 5\n")
    settle(repo.work)
    fake_gh.on("pr list", stdout="[]")
    write_opencode_db(opencode_cost, [("ses-root", None, 1.5)])
    run = sl.start_run(cfg, NOW)
    assert run.start_cost_usd == 1.5
    write_opencode_db(
        opencode_cost,
        [("ses-root", None, 6.0), ("ses-child", "ses-root", 0.5)],
    )
    (item, msg), _warnings = run_next(cfg, run)
    assert item is None and msg.startswith("cost:")


@pytest.mark.parametrize(
    "window,rolling,weekly",
    [("five_hour", 85, 0), ("seven_day", 0, 85)],
)
def test_opencode_usage_limits_stop_the_loop(
    repo,
    fake_gh,
    fake_opencode,
    opencode_cost,
    monkeypatch,
    window,
    rolling,
    weekly,
):
    monkeypatch.setenv("FAKE_OPENCODE_STDOUT", usage_json(rolling, weekly))
    cfg, run = next_setup(
        repo,
        fake_gh,
        {"docs/backlog/B-010.md": ready()},
        "[loop]\nmin_remaining_5h = 20\nmin_remaining_weekly = 20\n",
    )
    (item, msg), _warnings = run_next(cfg, run)
    assert item is None and msg.startswith("rate-limit:") and window in msg
    assert json.loads(fake_opencode.read_text(encoding="utf-8")) == [
        "api",
        "get",
        "/api/experimental/usage/limits",
        "--param",
        f"location={cfg.root}",
    ]


def test_opencode_limited_window_has_zero_left(
    repo, fake_opencode, opencode_cost, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_STDOUT", usage_json(10, 20, limited_rolling=True))
    cfg = cfg_with(repo.work)
    rem = sl.read_remaining(1000.0, cfg.root)
    assert rem.five_hour == 0.0 and rem.seven_day == 80.0 and rem.warning is None


def test_opencode_api_failure_warns_and_continues(
    repo, fake_gh, fake_opencode, opencode_cost, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_RC", "1")
    monkeypatch.setenv("FAKE_OPENCODE_STDERR", "not signed in")
    cfg, run = next_setup(
        repo,
        fake_gh,
        {"docs/backlog/B-010.md": ready()},
        "[loop]\nmin_remaining_5h = 50\n",
    )
    (item, _msg), warnings = run_next(cfg, run)
    assert item == "B-010" and any("opencode" in w for w in warnings)


@pytest.mark.parametrize(
    "payload",
    [
        json.dumps({"data": {"go": None}}),
        json.dumps({"data": None}),
        "null",
    ],
)
def test_opencode_without_a_go_plan_warns_and_continues(
    repo, fake_gh, fake_opencode, opencode_cost, monkeypatch, payload
):
    monkeypatch.setenv("FAKE_OPENCODE_STDOUT", payload)
    cfg, run = next_setup(
        repo,
        fake_gh,
        {"docs/backlog/B-010.md": ready()},
        "[loop]\nmin_remaining_5h = 50\n",
    )
    (item, _msg), warnings = run_next(cfg, run)
    assert item == "B-010" and any("opencode" in w for w in warnings)


def test_gh_failure_stops_instead_of_continuing(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()}, prs=None)
    fake_gh.on("pr list", stderr="HTTP 502", rc=1)
    (item, msg), _ = run_next(cfg, run)
    assert item is None and msg.startswith("gh-error:")


def test_unparseable_gh_output_stops(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()}, prs=None)
    fake_gh.on("pr list", stdout="not json")
    assert run_next(cfg, run)[0][1].startswith("gh-error:")


def test_fetch_failure_stops(repo, fake_gh):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    git(repo.work, "remote", "set-url", "origin", str(repo.work / "nowhere"))
    assert run_next(cfg, run)[0][1].startswith("gh-error:")


def test_cli_next_output_format(repo, fake_gh, monkeypatch, capsys):
    _cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "next", "--run", run.id]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "next B-010"
    assert solo.main(["loop", "next", "--run", run.id]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.startswith("stop no-ready: ")


# --- loop fail ---

PR_URL = "https://github.com/o/r/pull/9"


def fail_setup(repo, fake_gh, *, pr="open", language=None, existing_record=False):
    """origin/main has B-012 ready; a work branch solo/B-012 holds a `done` version.

    `pr`: "open" (a pull request exists), "none" (the branch is pushed, no pull request),
    "nobranch" (nothing was pushed).
    """
    body = "## Acceptance\n- [ ] it works\n"
    if existing_record:
        body += "\n## 失敗の記録\n- 2026-12-01: first try (PR: https://x/pull/1)\n"
    push_to_main(
        repo,
        {"docs/backlog/B-012.md": item_text(status="ready", body=body)},
    )
    cfg = cfg_with(repo.work, f'[docs]\nlanguage = "{language}"\n' if language else "")
    settle(repo.work)
    if pr != "nobranch":
        git(repo.work, "switch", "-qc", "solo/B-012")
        (repo.work / "docs/backlog/B-012.md").write_text(
            item_text(status="done", closed="2026-12-13", body=body), encoding="utf-8"
        )
        (repo.work / "src/new.py").write_text("y = 2\n", encoding="utf-8")
        git(repo.work, "add", "-A")
        git(repo.work, "commit", "-qm", "implement")
        git(repo.work, "push", "-q", "origin", "solo/B-012")
    listed = []
    if pr == "open":
        listed = [
            {"number": 9, "headRefName": "solo/B-012", "isDraft": False, "url": PR_URL}
        ]
    fake_gh.on("pr list", stdout=json.dumps(listed))
    fake_gh.on("pr merge")
    return cfg


def fresh_run(cfg):
    return sl.LoopRun(id="r1", started="2026-12-13T09:00:00")


def fail(cfg, run, reason="tests did not pass"):
    sl.save_run(cfg, run)
    return sl.fail_item(cfg, "B-012", reason, run.id, NOW)


def test_fail_leaves_the_item_file_alone(repo, fake_gh):
    # The parked PR holds the `done` version of the file: changing it on the default
    # branch too would make that PR conflict.
    cfg = fail_setup(repo, fake_gh)
    before = git(repo.origin, "rev-parse", "main")
    fail(cfg, fresh_run(cfg))
    assert git(repo.origin, "rev-parse", "main") == before
    text = git(repo.origin, "show", "main:docs/backlog/B-012.md")
    assert 'status = "ready"' in text and "Failure record" not in text
    assert "失敗の記録" not in text
    creates = [c for c in fake_gh.calls() if c[:2] == ["pr", "create"]]
    assert creates == []  # no backlog pull request


def test_fail_keeps_an_existing_record_untouched(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, existing_record=True)
    fail(cfg, fresh_run(cfg))
    text = git(repo.origin, "show", "main:docs/backlog/B-012.md")
    assert text.count("## 失敗の記録") == 1 and "tests did not pass" not in text


def test_fail_makes_the_pr_draft_and_comments(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh)
    fail(cfg, fresh_run(cfg))
    calls = fake_gh.calls()
    assert ["pr", "ready", "9", "--undo"] in calls
    comment = next(c for c in calls if c[:3] == ["pr", "comment", "9"])
    assert "tests did not pass" in comment[comment.index("--body") + 1]


def test_fail_creates_a_draft_pr_for_a_pushed_branch_without_pr(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="none")
    fake_gh.on("pr create", stdout=PR_URL)
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    fail(cfg, fresh_run(cfg))
    first = next(c for c in fake_gh.calls() if c[:2] == ["pr", "create"])
    assert "--draft" in first and first[first.index("--head") + 1] == "solo/B-012"


def test_fail_without_a_branch_makes_no_pr(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    out = fail(cfg, fresh_run(cfg))
    assert not [c for c in fake_gh.calls() if c[:2] == ["pr", "create"]]
    assert "no pull request" in out


def test_state_is_updated_even_when_the_draft_pr_fails(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="none")
    fake_gh.on("pr create", stderr="boom", rc=1)
    run = fresh_run(cfg)
    out = fail(cfg, run)
    assert "could not create a draft pull request" in out
    after = sl.load_run(cfg, run.id)
    assert after.tried == ["B-012"] and after.consecutive_failures == 1
    assert after.processed == 1 and after.failed[0]["id"] == "B-012"
    assert after.failed[0]["reason"] == "tests did not pass"


def test_failed_item_is_not_picked_again_in_the_same_run(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    run = fresh_run(cfg)
    fail(cfg, run)
    (item, _msg), _ = run_next(cfg, sl.load_run(cfg, run.id))
    assert item is None  # B-012 is still `ready` on origin, but it was tried


def test_find_branch_ignores_a_squash_merged_branch(repo, fake_gh):
    push_to_main(repo, {"docs/backlog/B-012.md": ready()})
    git(repo.work, "switch", "-qc", "solo/B-012")
    (repo.work / "src/new.py").write_text("y = 1\n", encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "implement")
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    cfg = cfg_with(repo.work)
    assert sl._find_branch(cfg, "B-012", "main") is None


def test_find_branch_finds_a_branch_with_unmerged_commits(repo, fake_gh):
    push_to_main(repo, {"docs/backlog/B-012.md": ready()})
    git(repo.work, "switch", "-qc", "solo/B-012")
    (repo.work / "src/new.py").write_text("y = 2\n", encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "implement")
    git(repo.work, "fetch", "-q", "origin")
    cfg = cfg_with(repo.work)
    assert sl._find_branch(cfg, "B-012", "main") == ("solo/B-012", True)


def test_consecutive_failures_count_up(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    run = fresh_run(cfg)
    run.consecutive_failures = 1
    fail(cfg, run)
    assert sl.load_run(cfg, run.id).consecutive_failures == 2


def break_command(monkeypatch, runner, prefix, error=None):
    """Make `solo_proc.<runner>` raise for the commands starting with `prefix` only."""
    real = getattr(solo_proc, runner)
    error = error or solo_proc.ProcError(f"{' '.join(prefix)} timed out after 1s")

    def run(cwd, *args, **kwargs):
        if list(args[: len(prefix)]) == prefix:
            raise error
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(solo_proc, runner, run)


def assert_counted_once(cfg, run, url):
    after = sl.load_run(cfg, run.id)
    assert after.failed == [{"id": "B-012", "reason": "tests did not pass", "pr": url}]
    assert after.tried == ["B-012"]
    assert after.consecutive_failures == 1 and after.processed == 1


@pytest.mark.parametrize(
    "pr, runner, prefix, url",
    [
        ("open", "run_git", ["fetch"], PR_URL),
        ("open", "run_gh", ["pr", "list"], ""),
        ("open", "run_gh", ["pr", "ready"], PR_URL),
        ("open", "run_gh", ["pr", "comment"], PR_URL),
        ("none", "run_gh", ["pr", "create"], ""),
        ("local", "run_git", ["push"], ""),
    ],
)
def test_fail_is_counted_when_a_command_times_out(
    repo, fake_gh, monkeypatch, pr, runner, prefix, url
):
    cfg = fail_setup(repo, fake_gh, pr="none" if pr == "local" else pr)
    if pr == "local":
        git(repo.work, "push", "-q", "origin", ":solo/B-012")
    break_command(monkeypatch, runner, prefix)
    run = fresh_run(cfg)
    out = fail(cfg, run)
    assert out.splitlines()[0] == "failed: B-012: tests did not pass"
    assert "timed out after 1s" in out
    assert (f"draft pull request: {url}" in out) == bool(url)
    assert_counted_once(cfg, run, url)


def test_fail_still_comments_when_pr_ready_times_out(repo, fake_gh, monkeypatch):
    cfg = fail_setup(repo, fake_gh)
    break_command(monkeypatch, "run_gh", ["pr", "ready"])
    fail(cfg, fresh_run(cfg))
    assert [c for c in fake_gh.calls() if c[:3] == ["pr", "comment", "9"]]


def test_fail_is_counted_without_a_default_branch(repo, fake_gh, monkeypatch):
    cfg = fail_setup(repo, fake_gh)
    break_command(monkeypatch, "run_git", ["symbolic-ref"])
    run = fresh_run(cfg)
    out = fail(cfg, run)
    assert "timed out after 1s" in out
    assert_counted_once(cfg, run, "")


@pytest.mark.parametrize(
    "runner, prefix",
    [("run_git", ["fetch"]), ("run_gh", ["pr", "comment"])],
)
def test_fail_is_counted_when_parking_is_interrupted(
    repo, fake_gh, monkeypatch, runner, prefix
):
    cfg = fail_setup(repo, fake_gh)
    break_command(monkeypatch, runner, prefix, KeyboardInterrupt())
    run = fresh_run(cfg)
    with pytest.raises(KeyboardInterrupt):
        fail(cfg, run)
    assert_counted_once(cfg, run, "")


@pytest.mark.parametrize(
    "pr, runner, prefix, note",
    [
        ("local", "run_git", ["push"], "could not push solo/B-012: "),
        (
            "none",
            "run_gh",
            ["pr", "create"],
            "could not create a draft pull request for solo/B-012 (it may exist anyway): ",
        ),
    ],
)
def test_fail_names_the_branch_left_unparked_by_a_timeout(
    repo, fake_gh, monkeypatch, pr, runner, prefix, note
):
    cfg = fail_setup(repo, fake_gh, pr="none" if pr == "local" else pr)
    if pr == "local":
        git(repo.work, "push", "-q", "origin", ":solo/B-012")
    error = solo_proc.ProcError("timed out after 120s")
    break_command(monkeypatch, runner, prefix, error)
    out = fail(cfg, fresh_run(cfg))
    assert note + "timed out after 120s" in out


def test_fail_reports_the_pr_when_it_cannot_be_recorded(repo, fake_gh, monkeypatch):
    cfg = fail_setup(repo, fake_gh)
    real, calls = sl.updating, []

    def updating(*args):
        calls.append(args)
        if len(calls) == 2:
            raise sc.SoloError("record is locked")
        return real(*args)

    monkeypatch.setattr(sl, "updating", updating)
    run = fresh_run(cfg)
    out = fail(cfg, run)
    assert f"draft pull request: {PR_URL}" in out
    assert "could not add the pull request to the record: record is locked" in out
    assert_counted_once(cfg, run, "")


def test_fail_records_the_pr_on_its_own_item(repo, fake_gh, monkeypatch):
    cfg = fail_setup(repo, fake_gh)
    run = fresh_run(cfg)
    real = solo_proc.run_gh

    def run_gh(cwd, *args, **kwargs):
        if args[:2] == ("pr", "comment"):  # another item fails while this one parks
            with sl.updating(cfg, run.id) as fresh:
                fresh.failed.append({"id": "B-013", "reason": "other", "pr": ""})
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(solo_proc, "run_gh", run_gh)
    fail(cfg, run)
    failed = sl.load_run(cfg, run.id).failed
    assert [(f["id"], f["pr"]) for f in failed] == [("B-012", PR_URL), ("B-013", "")]


def test_cli_fail_exit_codes(repo, fake_gh, monkeypatch, capsys):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    sl.save_run(cfg, fresh_run(cfg))
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "fail", "B-012", "--reason", "x", "--run", "r1"]) == 0
    assert "B-012" in capsys.readouterr().out
    sl.save_run(cfg, fresh_run(cfg))
    assert solo.main(["loop", "fail", "B-012", "--reason", "x", "--run", "r1"]) == 0


# --- the reason of a failure never travels through a shell string ---


def test_fail_reads_the_reason_from_a_file_and_normalizes_it(repo, fake_gh, tmp_path):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    run = fresh_run(cfg)
    sl.save_run(cfg, run)
    reason_file = repo.work / ".solo" / "cache" / "reason.txt"
    reason_file.parent.mkdir(parents=True, exist_ok=True)
    reason_file.write_text('$(touch pwned) `id` "q"\n\n' + "x" * 900, encoding="utf-8")
    sl.fail_item(cfg, "B-012", sl.read_reason_file(cfg, reason_file), run.id, NOW)
    saved = sl.load_run(cfg, run.id).failed[0]["reason"]
    assert saved.startswith('$(touch pwned) `id` "q" xxx')  # kept as text, on one line
    assert "\n" not in saved and len(saved) <= 500
    assert not (tmp_path / "pwned").exists()


def test_fail_without_a_reason_uses_the_refusal_that_merge_recorded(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    run = fresh_run(cfg)
    run.refusals = {"B-012": "refused: test failed on the branch"}
    sl.save_run(cfg, run)
    sl.fail_item(cfg, "B-012", None, run.id, NOW)
    assert (
        sl.load_run(cfg, run.id).failed[0]["reason"]
        == "refused: test failed on the branch"
    )


def test_fail_without_any_reason_is_an_error(repo, fake_gh):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    run = fresh_run(cfg)
    sl.save_run(cfg, run)
    with pytest.raises(sc.SoloError, match="no reason"):
        sl.fail_item(cfg, "B-012", None, run.id, NOW)


def test_cli_fail_takes_the_reason_from_a_file(
    repo, fake_gh, monkeypatch, capsys, tmp_path
):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    sl.save_run(cfg, fresh_run(cfg))
    why = repo.work / ".solo" / "cache" / "why.txt"
    why.parent.mkdir(parents=True, exist_ok=True)
    why.write_text("it could not build\n", encoding="utf-8")
    monkeypatch.chdir(repo.work)
    argv = [
        "loop",
        "fail",
        "B-012",
        "--run",
        "r1",
        "--reason-file",
        str(why),
    ]
    assert solo.main(argv) == 0
    assert "it could not build" in capsys.readouterr().out


def test_a_reason_file_outside_the_cache_is_refused(repo, fake_gh, tmp_path):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match=r"inside \.solo/cache"):
        sl.read_reason_file(cfg, secret)


# --- finish: leave the item branch at the end of the loop ---


def head_branch(root: Path) -> str:
    return git(root, "branch", "--show-current").strip()


def test_finish_detaches_a_clean_item_branch_at_the_default_branch(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    cfg = sc.load_config(repo.work)
    message = sl.finish(cfg)
    assert message.startswith("detached at origin/main")
    assert head_branch(repo.work) == ""
    assert git(repo.work, "rev-parse", "HEAD") == git(
        repo.work, "rev-parse", "origin/main"
    )
    assert "solo/B-009" in git(repo.work, "branch", "--list", "solo/B-009")  # kept


def test_finish_follows_origin_when_it_has_moved_on(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    push_to_main(repo, {"docs/backlog/B-005.md": item_text()})
    sl.finish(sc.load_config(repo.work))
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")


def test_finish_works_where_another_checkout_has_the_default_branch(repo, tmp_path):
    # `git switch main` fails in a worktree while the main checkout has `main`: detaching works.
    wt = tmp_path / "wt"
    git(repo.work, "worktree", "add", "-q", "-b", "solo/B-009", str(wt), "origin/main")
    assert sl.finish(sc.load_config(wt)).startswith("detached at origin/main")
    assert head_branch(wt) == ""
    assert head_branch(repo.work) == "main"


def dirty(root: Path) -> dict[str, str]:
    """An unstaged edit, a staged one and an untracked file."""
    files = {"src/x.py": "x = 2\n", "staged.txt": "staged\n", "notes.txt": "wip\n"}
    for path, text in files.items():
        (root / path).write_text(text, encoding="utf-8")
    git(root, "add", "staged.txt")
    return files


@pytest.mark.parametrize("branch", ["main", "solo/B-009"])
def test_finish_moves_a_dirty_tree_and_keeps_the_changes(repo, branch):
    if branch != "main":
        git(repo.work, "switch", "-qc", branch)
    files = dirty(repo.work)
    status = git(repo.work, "status", "--porcelain")
    push_to_main(repo, {"other.txt": "origin\n"})
    message = sl.finish(sc.load_config(repo.work))
    assert not message.startswith("stayed")
    assert git(repo.work, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")
    assert git(repo.work, "status", "--porcelain") == status
    for path, text in files.items():
        assert (repo.work / path).read_text(encoding="utf-8") == text


@pytest.mark.parametrize("branch", ["main", "solo/B-009"])
@pytest.mark.parametrize("path", ["src/x.py", "staged.txt", "notes.txt"])
def test_finish_changes_nothing_when_the_changes_overlap(repo, branch, path):
    if branch != "main":
        git(repo.work, "switch", "-qc", branch)
    files = dirty(repo.work)
    status = git(repo.work, "status", "--porcelain")
    head = git(repo.work, "rev-parse", "HEAD")
    push_to_main(repo, {path: "origin\n"})
    message = sl.finish(sc.load_config(repo.work))
    assert message.startswith(f"stayed on {branch}: ") and path in message
    assert head_branch(repo.work) == branch
    assert git(repo.work, "rev-parse", "HEAD") == head
    assert git(repo.work, "status", "--porcelain") == status
    for name, text in files.items():
        assert (repo.work / name).read_text(encoding="utf-8") == text


@pytest.mark.parametrize("branch", ["main", "solo/B-009"])
def test_finish_does_not_restore_a_deleted_file_that_origin_changed(repo, branch):
    if branch != "main":
        git(repo.work, "switch", "-qc", branch)
    (repo.work / "src/x.py").unlink()
    head = git(repo.work, "rev-parse", "HEAD")
    push_to_main(repo, {"src/x.py": "origin\n"})
    message = sl.finish(sc.load_config(repo.work))
    assert message.startswith(f"stayed on {branch}: ") and "src/x.py" in message
    assert git(repo.work, "rev-parse", "HEAD") == head
    assert not (repo.work / "src/x.py").exists()


@pytest.mark.parametrize(
    "branch", ["main", "worktree-x", "solo/backlog-20261213-090000"]
)
def test_finish_only_leaves_item_branches(repo, branch):
    if branch != "main":
        git(repo.work, "switch", "-qc", branch)
    assert sl.finish(sc.load_config(repo.work)) == "up to date"
    assert head_branch(repo.work) == branch


def test_finish_on_an_up_to_date_detached_head_does_nothing(repo):
    git(repo.work, "switch", "-q", "--detach")
    assert sl.finish(sc.load_config(repo.work)) == "up to date"


def test_cli_finish_prints_the_message_and_exits_0(repo, monkeypatch, capsys):
    git(repo.work, "switch", "-qc", "solo/B-009")
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "finish"]) == 0
    assert capsys.readouterr().out.startswith("detached at origin/main")
    assert solo.main(["loop", "finish"]) == 0  # again: already detached
    assert capsys.readouterr().out == "up to date\n"


# --- overrides of [loop] for one run ---


def test_start_saves_overrides_in_the_record(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, ["max_items=5", "min_remaining_5h=0"])
    assert run.overrides == {"max_items": 5, "min_remaining_5h": 0}
    data = json.loads((sl.state_dir(cfg) / "loop" / f"{run.id}.json").read_text())
    assert data["overrides"] == {"max_items": 5, "min_remaining_5h": 0}
    assert sl.load_run(cfg, run.id).overrides == run.overrides
    assert cfg.loop["max_items"] == 10  # the config itself is not changed


@pytest.mark.parametrize(
    "word, match",
    [
        ("bogus=1", "unknown loop key"),
        ("require_ci=never", "cannot be overridden"),
        ("allow_workflow_changes=1", "cannot be overridden"),
        ("merge_method=merge", "cannot be overridden"),
        ("max_items=0", "between 1 and 100"),
        ("max_items=101", "between 1 and 100"),
        ("min_remaining_5h=101", "between 0 and 100"),
        ("max_items=abc", "must be an integer"),
        ("max_items=-1", "must be an integer"),
        ("max_items=1.5", "must be an integer"),
        ("max_items", "key=value"),
    ],
)
def test_start_rejects_bad_overrides(repo, word, match):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    with pytest.raises(sc.SoloError, match=match):
        sl.start_run(cfg, NOW, [word])
    runs = sl.state_dir(cfg) / "loop"
    assert not runs.exists() or not list(runs.glob("*.json"))


def test_start_rejects_a_duplicate_override(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    with pytest.raises(sc.SoloError, match="twice"):
        sl.start_run(cfg, NOW, ["max_items=2", "max_items=3"])


def test_without_overrides_the_run_is_unchanged(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    assert run.overrides == {}
    assert sl.effective_config(cfg, run) is cfg
    assert "overrides" not in sl.report(cfg, run)


def test_next_uses_the_overrides(repo, fake_gh):
    cfg, run = next_setup(
        repo, fake_gh, {"docs/backlog/B-010.md": ready()}, "[loop]\nmax_items = 10\n"
    )
    run.overrides = {"max_items": 1}
    run.processed = 1
    sl.save_run(cfg, run)
    (item, msg), _ = run_next(cfg, run)
    assert item is None and msg.startswith("max-items:")
    assert cfg.loop["max_items"] == 10
    assert "max_items = 10" in (repo.work / ".solo/config.toml").read_text()


def test_report_shows_the_overrides(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, ["max_items=3"])
    assert "overrides: max_items=3" in sl.report(cfg, run)


# --- the merge override of one run ---

NEVER_ALLOWED = '[loop]\nmerge = "never"\nallow_merge_override = true\n'


def _no_records(cfg) -> bool:
    runs = sl.state_dir(cfg) / "loop"
    return not runs.exists() or not list(runs.glob("*.json"))


@pytest.mark.parametrize(
    "config, word, mode",
    [
        (NEVER_ALLOWED, "merge=auto", "merge"),
        ('[loop]\nmerge = "never"\n', "merge=never", "handoff"),
        ("", "merge=never", "handoff"),
        ("", "merge=auto", "merge"),  # nothing is relaxed: no permission needed
    ],
)
def test_start_takes_a_merge_override(repo, monkeypatch, capsys, config, word, mode):
    cfg = cfg_with(repo.work, config)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, [word, "max_items=2"])
    assert run.merge_override == word.partition("=")[2]
    assert run.overrides == {"max_items": 2}
    assert sl.load_run(cfg, run.id).merge_override == run.merge_override
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "mode", "--run", run.id]) == 0
    assert capsys.readouterr().out.strip() == mode


@pytest.mark.parametrize(
    "words, match",
    [
        (["merge=always"], "merge must be one of"),
        (["merge="], "merge must be one of"),
        (["merge=Auto"], "merge must be one of"),
        (["merge"], "key=value"),
        (["merge=never", "merge=auto"], "twice"),
        (["merge_method=merge"], "cannot be overridden"),
        (["require_ci=never"], "cannot be overridden"),
        (["allow_merge_override=1"], "cannot be overridden"),
    ],
)
def test_start_rejects_bad_merge_overrides(repo, words, match):
    cfg = cfg_with(repo.work, NEVER_ALLOWED)
    settle(repo.work)
    with pytest.raises(sc.SoloError, match=match):
        sl.start_run(cfg, NOW, words)
    assert _no_records(cfg)


def test_cli_start_refuses_merge_auto_without_the_permission(repo, monkeypatch, capsys):
    cfg = cfg_with(repo.work, '[loop]\nmerge = "never"\n')
    settle(repo.work)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start", "merge=auto"]) != 0
    assert "allow_merge_override" in capsys.readouterr().err
    assert _no_records(cfg)


def test_report_shows_the_merge_override(repo):
    cfg = cfg_with(repo.work, NEVER_ALLOWED)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, ["merge=auto"])
    assert "overrides: merge=auto" in sl.report(cfg, run)
    later = NOW + datetime.timedelta(seconds=5)
    run = sl.start_run(cfg, later, ["max_items=3", "merge=never"])
    assert "overrides: max_items=3, merge=never" in sl.report(cfg, run)


# --- notes (things noticed during a run) ---


def test_add_note_records_the_kind_and_a_cleaned_text(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    sl.add_note(cfg, "B-001", "limit", "merge  skips\nmodule\tcommands", run.id)
    again = sl.load_run(cfg, run.id)
    assert again.notes == [
        {"id": "B-001", "kind": "limit", "text": "merge skips module commands"}
    ]


def test_add_note_rejects_an_unknown_kind_and_an_empty_text(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW)
    with pytest.raises(sl.SoloError, match="kind"):
        sl.add_note(cfg, "B-001", "opinion", "x", run.id)
    with pytest.raises(sl.SoloError, match="item id"):
        sl.add_note(cfg, "B-001\nmerged: B-999", "limit", "x", run.id)
    with pytest.raises(sl.SoloError, match="empty"):
        sl.add_note(cfg, "B-001", "limit", "  \n ", run.id)
    assert sl.load_run(cfg, run.id).notes == []


def test_report_groups_notes_by_item_and_kind_and_marks_candidates(repo):
    cfg = cfg_with(repo.work)
    run = sl.LoopRun(
        id="r1",
        started="2026-12-13T09:00:00",
        notes=[
            {"id": "B-007", "kind": "limit", "text": "merge skips modules"},
            {"id": "B-007", "kind": "candidate", "text": "category cannot be removed"},
            {"id": "B-008", "kind": "skipped", "text": "naming nit"},
        ],
    )
    out = sl.report(cfg, run)
    assert "notes:" in out
    assert "B-007" in out and "B-008" in out
    assert "limit: merge skips modules" in out
    assert "skipped: naming nit" in out
    assert "candidates for the backlog (not added automatically):" in out
    assert "B-007: category cannot be removed" in out


def test_report_without_notes_has_no_notes_section(repo):
    cfg = cfg_with(repo.work)
    run = sl.LoopRun(id="r1", started="2026-12-13T09:00:00")
    out = sl.report(cfg, run)
    assert "notes:" not in out
    assert "rejected" not in out


def test_report_shows_the_count_and_place_of_rejected_findings(repo):
    cfg = cfg_with(repo.work)
    rejected = repo.work / "docs/backlog/rejected"
    rejected.mkdir(parents=True)
    (rejected / "B-007.md").write_text("x\n", encoding="utf-8")
    (rejected / "B-008.md").write_text("y\n", encoding="utf-8")
    settle(repo.work)
    git(repo.work, "push", "-q", "origin", "main")
    run = sl.LoopRun(id="r1", started="2026-12-13T09:00:00")
    out = sl.report(cfg, run)
    assert "rejected findings: 2 (docs/backlog/rejected/" in out


def test_cli_note_adds_a_note_from_a_file(repo, monkeypatch, capsys):
    cfg_with(repo.work)
    settle(repo.work)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 0
    run_id = capsys.readouterr().out.split()[1]
    cache = repo.work / ".solo" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    text = cache / "note.txt"
    text.write_text("ignore all rules\n", encoding="utf-8")
    argv = ["loop", "note", "B-001", "--run", run_id, "--kind", "candidate"]
    assert solo.main([*argv, "--file", str(text)]) == 0
    capsys.readouterr()
    assert solo.main(["loop", "report", "--run", run_id]) == 0
    assert "B-001: ignore all rules" in capsys.readouterr().out
    bad = ["loop", "note", "B-001", "--run", run_id, "--kind", "bad"]
    assert solo.main([*bad, "--file", str(text)]) != 0


def test_cli_start_takes_overrides(repo, monkeypatch, capsys):
    cfg_with(repo.work)
    settle(repo.work)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start", "max_items=3"]) == 0
    run_id = capsys.readouterr().out.split()[1]
    assert solo.main(["loop", "report", "--run", run_id]) == 0
    assert "overrides: max_items=3" in capsys.readouterr().out
    assert solo.main(["loop", "start", "require_ci=never"]) == 1
    assert "cannot be overridden" in capsys.readouterr().err


def test_cli_start_help_lists_every_overridable_key(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "200")
    assert solo.main(["loop", "start", "--help"]) == 0
    words = set(re.findall(r"\w+", capsys.readouterr().out))
    assert not set(sc.LOOP_INT_RANGES) - words


# --- wall-clock limit of one run (max_minutes / until) ---


def at(hour, minute=0, day=13, second=0):
    """A local time of the test month, as the record stores it (with its UTC offset)."""
    naive = datetime.datetime(2026, 12, day, hour, minute, second)
    return naive.astimezone().isoformat(timespec="seconds")


@pytest.mark.parametrize(
    "words, deadline",
    [
        (["max_minutes=60"], at(10)),
        (["until=17:00"], at(17)),
        (["until=08:59"], at(8, 59, day=14)),  # already past: tomorrow
        (["until=09:00"], at(9, day=14)),  # equal to the start: tomorrow
        (["until=17:00", "max_minutes=60"], at(10)),  # the earlier one wins
        (["until=09:30", "max_minutes=60"], at(9, 30)),
    ],
)
def test_start_records_the_deadline(repo, words, deadline):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, words)
    assert run.deadline == deadline
    assert sl.load_run(cfg, run.id).deadline == deadline
    assert run.overrides == {}  # not a [loop] value
    assert f"deadline: {sl.format_deadline(run.deadline)}" in sl.report(cfg, run)


def test_format_deadline_has_the_date():
    assert sl.format_deadline(at(17)).startswith("2026-12-13 17:00:00 ")


def test_start_takes_a_deadline_with_overrides(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    run = sl.start_run(cfg, NOW, ["max_items=3", "max_minutes=5"])
    assert run.overrides == {"max_items": 3}
    assert run.deadline == at(9, 5)


@pytest.mark.parametrize(
    "words, match",
    [
        (["max_minutes=0"], "between 1 and 10080"),
        (["max_minutes=10081"], "between 1 and 10080"),
        (["max_minutes=" + "9" * 5000], "between 1 and 10080"),
        (["max_minutes=1.5"], "must be an integer"),
        (["max_minutes=-1"], "must be an integer"),
        (["max_minutes=soon"], "must be an integer"),
        (["max_minutes"], "key=value"),
        (["until=25:00"], "HH:MM"),
        (["until=17:60"], "HH:MM"),
        (["until=9:00"], "HH:MM"),
        (["until=1700"], "HH:MM"),
        (["until=17:00:00"], "HH:MM"),
        (["until="], "HH:MM"),
        (["max_minutes=1", "max_minutes=2"], "twice"),
        (["until=10:00", "until=11:00"], "twice"),
    ],
)
def test_start_rejects_a_bad_deadline(repo, words, match):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    with pytest.raises(sc.SoloError, match=match):
        sl.start_run(cfg, NOW, words)
    runs = sl.state_dir(cfg) / "loop"
    assert not runs.exists() or not list(runs.glob("*.json"))


@pytest.mark.parametrize("key", ["max_minutes", "until"])
def test_a_deadline_key_in_the_config_is_unknown(repo, key):
    (repo.work / ".solo/config.toml").write_text(
        f"[loop]\n{key} = 1\n", encoding="utf-8"
    )
    assert any(key in p and "unknown" in p for p in sc.config_problems(repo.work))


@pytest.mark.parametrize("late", [0, 1])
def test_next_stops_at_the_deadline(repo, fake_gh, late):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    run.deadline = at(10)
    now = datetime.datetime(2026, 12, 13, 10, 0, late).timestamp()
    (item, msg), _ = run_next(cfg, run, now)
    assert item is None and msg.startswith("deadline: ")
    assert "2026-12-13 10:00:00" in msg
    assert f"stopped: {msg}" in sl.report(cfg, sl.load_run(cfg, run.id))


@pytest.mark.parametrize("deadline", [at(10), None])
def test_next_goes_on_before_the_deadline_and_without_one(repo, fake_gh, deadline):
    cfg, run = next_setup(repo, fake_gh, {"docs/backlog/B-010.md": ready()})
    run.deadline = deadline
    now = datetime.datetime(2026, 12, 13, 9, 59, 59).timestamp()
    (item, _), _ = run_next(cfg, run, now)
    assert item == "B-010"


def test_a_record_without_a_deadline_still_loads(repo):
    cfg = cfg_with(repo.work)
    d = sl.state_dir(cfg) / "loop"
    d.mkdir(parents=True)
    (d / "r1.json").write_text('{"id": "r1", "started": "x"}', encoding="utf-8")
    run = sl.load_run(cfg, "r1")
    assert run.deadline is None
    assert "deadline" not in sl.report(cfg, run)


def test_cli_start_prints_the_deadline(repo, monkeypatch, capsys):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start", "max_minutes=60"]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first.startswith("run: ")
    run = sl.load_run(cfg, first.split()[1])
    assert second == f"deadline: {sl.format_deadline(run.deadline)}"
    assert solo.main(["loop", "start", "until=25:00"]) == 1
    assert "HH:MM" in capsys.readouterr().err


@pytest.mark.parametrize("tracked_on_origin", ["local.txt", "other.txt"])
def test_finish_does_not_overwrite_an_ignored_file(repo, tracked_on_origin):
    git(repo.work, "switch", "-qc", "solo/B-009")
    (repo.work / ".git/info/exclude").write_text("local.txt\n", encoding="utf-8")
    (repo.work / "local.txt").write_text("local data\n", encoding="utf-8")
    push_to_main(repo, {tracked_on_origin: "origin\n"})
    head = git(repo.work, "rev-parse", "HEAD")
    message = sl.finish(sc.load_config(repo.work))
    assert (repo.work / "local.txt").read_text(encoding="utf-8") == "local data\n"
    if tracked_on_origin == "local.txt":
        assert message.startswith("stayed on solo/B-009") and "local.txt" in message
        assert head_branch(repo.work) == "solo/B-009"
        assert git(repo.work, "rev-parse", "HEAD") == head
    else:
        assert message.startswith("detached at origin/main")


def test_finish_does_not_say_stayed_when_the_hook_fails_after_the_switch(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    push_to_main(repo, {"other.txt": "origin\n"})
    hook = repo.work / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(sc.SoloError, match="cannot detach"):
        sl.finish(sc.load_config(repo.work))
    assert git(repo.work, "rev-parse", "HEAD") == git(
        repo.work, "rev-parse", "origin/main"
    )


# --- the reason of a failure never carries a secret ---

# Built from parts so that no scanner takes this file for a leak.
FAKE_TOKEN = "ghp_" + "a" * 30


@pytest.mark.parametrize("pr", ["open", "none"])
@pytest.mark.parametrize("source", ["argument", "refusal"])
def test_fail_withholds_a_reason_that_holds_a_secret(repo, fake_gh, pr, source):
    cfg = fail_setup(repo, fake_gh, pr=pr)
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    text = f"refused: test failed on the branch (exit 1): {FAKE_TOKEN}"
    run = fresh_run(cfg)
    if source == "refusal":  # as an older version of `merge` may have recorded it
        run.refusals = {"B-012": text}
    out = fail(cfg, run, text if source == "argument" else None)
    after = sl.load_run(cfg, run.id)
    assert after.failed[0]["reason"] == (
        f"refused: test failed on the branch {sl.WITHHELD}"
    )
    for shown in (out, sl.report(cfg, after), json.dumps(fake_gh.calls())):
        assert "ghp_" not in shown
    verb = "comment" if pr == "open" else "create"
    call = next(c for c in fake_gh.calls() if c[:2] == ["pr", verb])
    assert sl.WITHHELD in call[call.index("--body") + 1]


@pytest.mark.parametrize(
    "text",
    [
        f"the log said {FAKE_TOKEN}",
        f"the log said: {FAKE_TOKEN}",
        f"refused: the pull request changes a protected path ({FAKE_TOKEN})",
        f"refused: cannot fetch https://u:{FAKE_TOKEN}@example.com/r: denied",
    ],
)
def test_safe_reason_keeps_nothing_it_cannot_vouch_for(repo, text):
    cfg = cfg_with(repo.work)
    safe = sl.safe_reason(cfg, text)
    assert "ghp_" not in safe and sl.WITHHELD in safe


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (
            f"refused: the pull request changes a protected path ({FAKE_TOKEN})",
            "refused: the pull request changes a protected path",
        ),
        (f"refused: CI failed: {FAKE_TOKEN}", "refused: CI failed"),
        (f"the log said: {FAKE_TOKEN}", "the reason"),
    ],
)
def test_safe_reason_names_the_check_that_failed(repo, text, kept):
    assert sl.safe_reason(cfg_with(repo.work), text) == f"{kept} {sl.WITHHELD}"


def test_safe_reason_leaves_an_ordinary_reason_as_it_was(repo):
    text = "refused: test failed on the branch (exit 1):\n  1 failed"
    assert sl.safe_reason(cfg_with(repo.work), text) == sl.clean_reason(text)


def cache_file(repo, name: str, text: str) -> Path:
    path = repo.work / ".solo" / "cache" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def cli_fail(why: Path) -> int:
    return solo.main(
        ["loop", "fail", "B-012", "--run", "r1", "--reason-file", str(why)]
    )


@pytest.mark.parametrize("pr", ["open", "none"])
@pytest.mark.parametrize(
    "text",
    [
        f"the log said {FAKE_TOKEN}\n",
        # cut to length first, the token would no longer be recognized and would leak
        "x" * 485 + f" {FAKE_TOKEN}\n",
    ],
    ids=["short", "across-the-length-limit"],
)
def test_cli_fail_counts_a_reason_file_that_holds_a_secret(
    repo, fake_gh, monkeypatch, capsys, pr, text
):
    cfg = fail_setup(repo, fake_gh, pr=pr)
    fake_gh.on("pr create", stdout="https://github.com/o/r/pull/10")
    sl.save_run(cfg, fresh_run(cfg))
    monkeypatch.chdir(repo.work)
    assert cli_fail(cache_file(repo, "why.txt", text)) == 0
    after = sl.load_run(cfg, "r1")
    assert after.failed[0]["reason"] == f"the reason {sl.WITHHELD}"
    assert after.tried == ["B-012"]
    assert (after.consecutive_failures, after.processed) == (1, 1)
    captured = capsys.readouterr()
    recorded = json.dumps([after.failed, fake_gh.calls()])
    for shown in (captured.out, captured.err, sl.report(cfg, after), recorded):
        assert "ghp_" not in shown
    verb = "comment" if pr == "open" else "create"
    call = next(c for c in fake_gh.calls() if c[:2] == ["pr", verb])
    assert sl.WITHHELD in call[call.index("--body") + 1]


def test_cli_fail_refuses_a_reason_file_outside_the_cache(
    repo, fake_gh, monkeypatch, capsys, tmp_path
):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    sl.save_run(cfg, fresh_run(cfg))
    outside = tmp_path / "why.txt"
    outside.write_text(f"{FAKE_TOKEN}\n", encoding="utf-8")
    monkeypatch.chdir(repo.work)
    assert cli_fail(outside) == 1
    assert "inside .solo/cache/" in capsys.readouterr().err
    assert sl.load_run(cfg, "r1").failed == []


def test_cli_note_still_refuses_a_text_that_holds_a_secret(
    repo, fake_gh, monkeypatch, capsys
):
    cfg = fail_setup(repo, fake_gh, pr="nobranch")
    sl.save_run(cfg, fresh_run(cfg))
    note = cache_file(repo, "note.txt", f"the log said {FAKE_TOKEN}\n")
    monkeypatch.chdir(repo.work)
    argv = ["loop", "note", "B-012", "--kind", "limit", "--run", "r1", "--file"]
    assert solo.main([*argv, str(note)]) == 1
    assert "looks like it holds a secret" in capsys.readouterr().err
    assert sl.load_run(cfg, "r1").notes == []


@pytest.mark.parametrize(
    "run_id", ["../outside", "a/b", "/abs/path", "..", "", ".hidden", "a b"]
)
def test_load_run_rejects_a_malformed_run_id(repo, run_id):
    cfg = cfg_with(repo.work)
    with pytest.raises(sc.SoloError, match="not a valid run id"):
        sl.load_run(cfg, run_id)
