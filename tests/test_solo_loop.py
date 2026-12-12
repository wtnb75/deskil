"""`solo loop`: the run record, start and report."""

import dataclasses
import datetime
import json
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_loop as sl
from solo_helpers import git, item_text, make_repo, push_to_main

NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture(autouse=True)
def _state_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))


def settle(root: Path) -> None:
    """Commit whatever is changed (nothing to do when the tree is clean)."""
    if git(root, "status", "--porcelain").strip():
        git(root, "add", "-A")
        git(root, "commit", "-qm", "settle")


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


def test_start_refuses_dirty_backlog_with_publish_guidance(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    (repo.work / "docs/backlog/B-009.md").write_text(item_text(), encoding="utf-8")
    with pytest.raises(sc.SoloError, match="deskil solo publish"):
        sl.start_run(cfg, NOW)


def test_start_refuses_other_dirty_files_with_commit_guidance(repo):
    cfg = cfg_with(repo.work)
    settle(repo.work)
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match="commit"):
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
