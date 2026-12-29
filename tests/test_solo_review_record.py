"""`merge --run` merges only an item that has a `skip` or `reviewed` record (B-251)."""

import json

import pytest
import solo
import solo_loop as sl
import solo_merge as sm
from solo_helpers import git
from test_solo_merge import (
    PR_URL,
    clock,
    merge_calls,
    run_check,
    run_merge,
    setup,
    start_loop_run,
)

__all__ = ["clock"]


def on_item_branch(repo):
    git(repo.work, "switch", "-q", "solo/B-012")


def signals(capsys, run_id):
    assert solo.main(["review-signals", "--run", run_id]) == 0
    return capsys.readouterr().out.splitlines()[-1]


def test_a_merge_without_a_review_record_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    with pytest.raises(sm.MergeRefused, match="review"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []
    after = sl.load_run(cfg, run.id)
    assert "review" in after.refusals["B-012"]
    assert "`solo` plugin may be older" in after.refusals["B-012"]
    assert after.merged == [] and after.processed == 0


def test_an_unknown_review_value_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    run.reviews = {"B-012": "run"}
    sl.save_run(cfg, run)
    with pytest.raises(sm.MergeRefused, match="review"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []


def test_a_record_without_the_field_is_unreviewed(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    path = sl.state_dir(cfg) / "loop" / f"{run.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["reviews"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(sm.MergeRefused, match="review"):
        run_merge(cfg, clock, run.id)


def test_a_skip_of_review_signals_merges(tmp_path, fake_gh, clock, monkeypatch, capsys):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    on_item_branch(repo)
    monkeypatch.chdir(repo.work)
    assert signals(capsys, run.id).startswith("skip: ")
    assert sl.load_run(cfg, run.id).reviews == {"B-012": "skip"}
    assert run_merge(cfg, clock, run.id) == PR_URL
    assert len(merge_calls(fake_gh)) == 1


def test_a_run_of_review_signals_is_refused_and_drops_an_older_skip(
    tmp_path, fake_gh, clock, monkeypatch, capsys
):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    on_item_branch(repo)
    monkeypatch.chdir(repo.work)
    assert signals(capsys, run.id).startswith("skip: ")
    lines = "".join(f"a{i} = {i}\n" for i in range(500))
    (repo.work / "big.py").write_text(lines, encoding="utf-8")
    git(repo.work, "add", "big.py")
    assert signals(capsys, run.id).startswith("run: ")
    git(repo.work, "rm", "-q", "-f", "big.py")
    assert sl.load_run(cfg, run.id).reviews == {}
    with pytest.raises(sm.MergeRefused, match="review"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []


def test_review_signals_without_a_run_records_nothing(
    tmp_path, fake_gh, monkeypatch, capsys
):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    on_item_branch(repo)
    monkeypatch.chdir(repo.work)
    assert solo.main(["review-signals"]) == 0
    assert sl.load_run(cfg, run.id).reviews == {}


def test_a_skip_that_cannot_be_recorded_is_an_error(
    tmp_path, fake_gh, monkeypatch, capsys
):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    monkeypatch.chdir(repo.work)  # the default branch names no item
    assert solo.main(["review-signals", "--run", run.id]) == 1
    captured = capsys.readouterr()
    assert "skip:" not in captured.out and "item branch" in captured.err
    assert sl.load_run(cfg, run.id).reviews == {}


def test_a_recorded_review_merges(tmp_path, fake_gh, clock, monkeypatch, capsys):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    monkeypatch.chdir(repo.work)
    state = ["loop", "review-state", "B-012", "--run", run.id]
    assert solo.main(state) == 0
    assert capsys.readouterr().out == "unreviewed\n"
    assert solo.main([*state, "--reviewed"]) == 0
    assert capsys.readouterr().out == "reviewed\n"
    assert run_merge(cfg, clock, run.id) == PR_URL
    assert len(merge_calls(fake_gh)) == 1


def test_review_state_refuses_a_bad_item_id(tmp_path, fake_gh, monkeypatch, capsys):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    monkeypatch.chdir(repo.work)
    argv = ["loop", "review-state", "../x", "--run", run.id, "--reviewed"]
    assert solo.main(argv) == 1
    assert "item id" in capsys.readouterr().err
    assert sl.load_run(cfg, run.id).reviews == {}


def test_check_only_and_a_merge_by_hand_need_no_record(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    assert run_check(cfg, clock, run.id) == PR_URL
    assert merge_calls(fake_gh) == []
    assert (
        run_merge(cfg, clock) == PR_URL
    )  # no `--run`: the latest record is unreviewed
    assert len(merge_calls(fake_gh)) == 1
