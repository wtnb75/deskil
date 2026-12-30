"""`solo merge <ID>`: every condition is checked before the pull request is merged."""

import datetime
import json
import os
import time

import pytest
import solo
import solo_config as sc
import solo_loop as sl
import solo_merge as sm
from solo_helpers import (
    git,
    item_text,
    make_repo,
    push_exact_path,
    push_to_main,
)

PR_URL = "https://github.com/o/r/pull/7"
WORKFLOW = "name: CI\non:\n  pull_request:\n  push:\n    branches: [main]\njobs: {}\n"
PUSH_ONLY = "name: CI\non:\n  push:\n    branches: [main]\njobs: {}\n"


class Clock:
    """A fake clock: `sleep` moves time forward, so waiting is instant."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(autouse=True)
def _state_env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))


def check(name: str, bucket: str) -> dict:
    return {"name": name, "bucket": bucket}


def pr_entry(repo, **changes):
    """The pull request of `solo/B-012` as `gh pr list` shows it, at the branch head of origin."""
    sha = git(repo.origin, "rev-parse", "refs/heads/solo/B-012").strip()
    return {
        "number": 7,
        "headRefName": "solo/B-012",
        "headRefOid": sha,
        "isCrossRepository": False,
        "baseRefName": "main",
        "isDraft": False,
        "url": PR_URL,
        **changes,
    }


def list_prs(fake_gh, *prs):
    fake_gh.on("pr list", stdout=json.dumps(list(prs)), replace=True)


def setup(
    tmp_path,
    fake_gh,
    *,
    status="done",
    mark="x",
    manual_open=True,
    workflow=WORKFLOW,
    pr_workflow="same",
    workflow_file="ci.yml",
    pr_files=None,
    config="",
    draft=False,
    modules=None,
    main_modules=None,
):
    """A repo whose origin has `solo/B-012` (a pull request) on top of main.

    `workflow` is on main; `pr_workflow` is what the pull request does to it:
    "same", "deleted", "changed" or "renamed" (moved out of .github/workflows).
    `pr_files` are more files the pull request adds (path -> text).
    `modules` are the item's modules on the pull request's branch. `main_modules` puts the item
    on main too, with these modules (`[]`: without any); None leaves it out of main.
    """
    repo = make_repo(tmp_path, config=config)
    work = repo.work
    if workflow:
        push_to_main(repo, {f".github/workflows/{workflow_file}": workflow})
    if main_modules is not None:
        ready = item_text(status="ready", modules=main_modules)
        push_to_main(repo, {"docs/backlog/B-012.md": ready})
    git(work, "merge", "-q", "--ff-only", "origin/main")
    git(work, "switch", "-qc", "solo/B-012")
    body = f"## Acceptance\n- [{mark}] it works\n"
    if manual_open:
        body += "- [ ] (manual) looks right\n"
    closed = "2026-12-13" if status in ("done", "dropped") else None
    (work / "docs/backlog/B-012.md").write_text(
        item_text(status=status, closed=closed, body=body, modules=modules),
        encoding="utf-8",
    )
    if workflow and pr_workflow == "deleted":
        (work / ".github/workflows" / workflow_file).unlink()
    elif workflow and pr_workflow == "renamed":
        git(work, "mv", f".github/workflows/{workflow_file}", "docs/ci.yml.disabled")
    elif workflow and pr_workflow == "changed":
        (work / ".github/workflows" / workflow_file).write_text(
            workflow + "# changed\n", encoding="utf-8"
        )
    for rel, text in (pr_files or {}).items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "implement B-012")
    git(work, "push", "-q", "origin", "solo/B-012")
    git(work, "switch", "-q", "main")
    cfg = sc.load_config(work)
    list_prs(fake_gh, pr_entry(repo, isDraft=draft))
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "MERGEABLE"}))
    fake_gh.on("pr checks", stdout=json.dumps([check("test", "pass")]), replace=True)
    fake_gh.on("pr merge")
    return repo, cfg


def run_merge(cfg, clock, run_id=None):
    return sm.merge(cfg, "B-012", run_id, sleep=clock.sleep, now=clock.now)


def merge_calls(fake_gh):
    return [c for c in fake_gh.calls() if c[:2] == ["pr", "merge"]]


def no_leftover_worktrees(repo):
    cache = repo.work / ".solo" / "cache"
    return not cache.is_dir() or not list(cache.glob("publish-*"))


def test_merges_when_everything_passes(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    sha = git(repo.origin, "rev-parse", "refs/heads/solo/B-012").strip()
    assert run_merge(cfg, clock) == PR_URL
    assert merge_calls(fake_gh) == [
        ["pr", "merge", "7", "--squash", "--delete-branch", "--match-head-commit", sha]
    ]
    assert no_leftover_worktrees(repo)


def test_manual_conditions_are_not_required(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, manual_open=True)
    assert run_merge(cfg, clock) == PR_URL


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"mark": " "}, "acceptance"),
        ({"status": "ready"}, "not done"),
    ],
)
def test_refuses_an_item_that_is_not_finished(tmp_path, fake_gh, clock, kwargs, reason):
    repo, cfg = setup(tmp_path, fake_gh, **kwargs)
    with pytest.raises(sm.MergeRefused, match=reason):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize("name", ["build", "test", "lint"])
def test_refuses_failing_build_test_or_lint(tmp_path, fake_gh, clock, name):
    repo, cfg = setup(tmp_path, fake_gh, config=f'[commands]\n{name} = "exit 1"\n')
    with pytest.raises(sm.MergeRefused, match=name):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_commands_run_on_the_pr_branch_with_the_main_config(tmp_path, fake_gh, clock):
    # the marker file only exists on the PR branch: the test command must see that tree
    _repo, cfg = setup(
        tmp_path, fake_gh, config='[commands]\ntest = "test -f docs/backlog/B-012.md"\n'
    )
    assert run_merge(cfg, clock) == PR_URL


def test_refuses_unmergeable_pr(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "CONFLICTING"}), replace=True)
    with pytest.raises(sm.MergeRefused, match="conflict"):
        run_merge(cfg, clock)


BEHIND = {"mergeable": "MERGEABLE", "mergeStateStatus": "BEHIND"}
BEHIND_NEEDLES = (
    "Require branches to be up to date before merging",
    "update the pull request's branch",
    "turn that rule off",
    "parallel = 1",
)


@pytest.mark.parametrize("check_only", [False, True])
@pytest.mark.parametrize("mergeable", ["MERGEABLE", "UNKNOWN"])
def test_refuses_a_pr_behind_the_default_branch(
    tmp_path, fake_gh, clock, check_only, mergeable
):
    repo, cfg = setup(tmp_path, fake_gh)
    state = {**BEHIND, "mergeable": mergeable}
    fake_gh.on("pr view", stdout=json.dumps(state), replace=True)
    with pytest.raises(sm.MergeRefused) as refused:
        sm.merge(
            cfg,
            "B-012",
            None,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    for needle in BEHIND_NEEDLES:
        assert needle in str(refused.value), needle
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize("check_only", [False, True])
def test_refuses_a_pr_that_fell_behind_while_it_was_checked(
    tmp_path, fake_gh, clock, check_only
):
    # Another pull request can be merged while CI and the local commands run.
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "MERGEABLE"}), replace=True)
    fake_gh.on("pr view", stdout=json.dumps(BEHIND))
    with pytest.raises(sm.MergeRefused, match="up to date before merging"):
        sm.merge(
            cfg,
            "B-012",
            None,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    assert merge_calls(fake_gh) == []


def test_asks_again_while_the_state_after_ci_is_unknown(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    clean = {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN"}
    fake_gh.on("pr view", stdout=json.dumps(clean), replace=True)
    fake_gh.on("pr view", stdout=json.dumps({"mergeStateStatus": "UNKNOWN"}))
    fake_gh.on("pr view", stdout=json.dumps(BEHIND))
    with pytest.raises(sm.MergeRefused, match="up to date before merging"):
        sm.merge(
            cfg,
            "B-012",
            None,
            sleep=clock.sleep,
            now=clock.now,
            check_only=True,
        )


@pytest.mark.parametrize(
    "answer", [{"rc": 1, "stderr": "HTTP 502"}, {"stdout": "not json"}]
)
def test_an_unreadable_state_after_ci_does_not_refuse(tmp_path, fake_gh, clock, answer):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "MERGEABLE"}), replace=True)
    fake_gh.on("pr view", **answer)
    assert run_merge(cfg, clock) == PR_URL
    assert len(merge_calls(fake_gh)) == 1
    views = [c for c in fake_gh.calls() if c[:2] == ["pr", "view"]]
    assert len(views) == 1 + sm.VIEW_FAILURES  # one before CI, then it gives up


@pytest.mark.parametrize("status", ["CLEAN", "BLOCKED", "UNSTABLE", "UNKNOWN"])
def test_other_merge_states_do_not_refuse(tmp_path, fake_gh, clock, status):
    _repo, cfg = setup(tmp_path, fake_gh)
    state = {"mergeable": "MERGEABLE", "mergeStateStatus": status}
    fake_gh.on("pr view", stdout=json.dumps(state), replace=True)
    assert run_merge(cfg, clock) == PR_URL


def test_refuses_when_there_is_no_open_pr_and_ignores_drafts(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, draft=True)
    with pytest.raises(sm.MergeRefused, match="no open pull request"):
        run_merge(cfg, clock)


def test_ci_failure_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on("pr checks", stdout=json.dumps([check("test", "fail")]), replace=True)
    with pytest.raises(sm.MergeRefused, match="CI failed"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_ci_pending_then_pass_waits_then_merges(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    fake_gh.on("pr checks", stdout=json.dumps([check("test", "pass")]))
    assert run_merge(cfg, clock) == PR_URL
    assert clock.slept  # it did wait


def test_ci_never_appearing_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config="[loop]\nci_appear_timeout = 30\n")
    fake_gh.on(
        "pr checks", stderr="no checks reported on the 'x' branch", rc=1, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="CI did not start"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_checks_that_appear_late_are_waited_for(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on(
        "pr checks", stderr="no checks reported on the 'x' branch", rc=1, replace=True
    )
    fake_gh.on("pr checks", stdout=json.dumps([check("test", "pass")]))
    assert run_merge(cfg, clock) == PR_URL


def test_a_late_second_workflow_is_waited_for(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on("pr checks", stdout=json.dumps([check("test", "pass")]), replace=True)
    both = [check("test", "pass"), check("lint", "pending")]
    fake_gh.on("pr checks", stdout=json.dumps(both), rc=8)
    done = [check("test", "pass"), check("lint", "fail")]
    fake_gh.on("pr checks", stdout=json.dumps(done), rc=1)
    with pytest.raises(sm.MergeRefused, match="CI failed.*lint"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_ci_timeout_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config="[loop]\nci_timeout = 60\n")
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="CI did not finish"):
        run_merge(cfg, clock)


@pytest.mark.parametrize("workflow", [None, PUSH_ONLY])
def test_no_pull_request_workflow_skips_ci(tmp_path, fake_gh, clock, workflow):
    _repo, cfg = setup(tmp_path, fake_gh, workflow=workflow)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "fail")]), rc=1, replace=True
    )
    fake_gh.on(
        "pr checks 7 --required",
        stderr="no required checks reported on the 'x' branch",
        rc=1,
    )
    assert run_merge(cfg, clock) == PR_URL
    assert ["pr", "checks", "7", "--json", "name,bucket"] not in fake_gh.calls()


def required(fake_gh, *checks):
    fake_gh.on("pr checks 7 --required", stdout=json.dumps(list(checks)), replace=True)


def test_required_check_failure_is_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    required(fake_gh, check("test", "fail"))
    with pytest.raises(sm.MergeRefused, match="CI failed: test"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_optional_check_failure_is_not_refused(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    required(fake_gh, check("test", "pass"))
    fake_gh.on(
        "pr checks 7 --json",
        stdout=json.dumps([check("test", "pass"), check("extra", "fail")]),
        rc=1,
        replace=True,
    )
    assert run_merge(cfg, clock) == PR_URL


def test_require_ci_never_does_not_wait(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config='[loop]\nrequire_ci = "never"\n')
    required(fake_gh, check("test", "fail"))
    assert run_merge(cfg, clock) == PR_URL
    assert not any(c[:2] == ["pr", "checks"] for c in fake_gh.calls())


@pytest.mark.parametrize("workflow", [None, PUSH_ONLY])
def test_require_ci_always_waits_without_required_checks(
    tmp_path, fake_gh, clock, workflow
):
    _repo, cfg = setup(
        tmp_path, fake_gh, workflow=workflow, config='[loop]\nrequire_ci = "always"\n'
    )
    fake_gh.on(
        "pr checks 7 --required",
        stderr="no required checks reported on the 'x' branch",
        rc=1,
    )
    fake_gh.on(
        "pr checks 7 --json",
        stdout=json.dumps([check("test", "pending")]),
        rc=8,
        replace=True,
    )
    fake_gh.on("pr checks 7 --json", stdout=json.dumps([check("test", "fail")]), rc=1)
    with pytest.raises(sm.MergeRefused, match="CI failed: test"):
        run_merge(cfg, clock)
    assert clock.slept  # it waited for the checks to finish


def test_require_ci_rejects_an_unknown_value(tmp_path):
    with pytest.raises(sc.SoloError, match="loop.require_ci"):
        make_repo(tmp_path, config='[loop]\nrequire_ci = "sometimes"\n')


def test_head_moved_after_verification_is_not_merged(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on(
        "pr merge",
        stderr="Head branch was modified (match-head-commit)",
        rc=1,
        replace=True,
    )
    with pytest.raises(sm.MergeRefused, match="merge"):
        run_merge(cfg, clock)


def test_success_updates_the_run_record(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0))
    run.reviews = {"B-012": "reviewed"}
    run.consecutive_failures = 2
    sl.save_run(cfg, run)
    run_merge(cfg, clock, run.id)
    after = sl.load_run(cfg, run.id)
    assert after.merged == ["B-012"] and after.processed == 1
    assert after.consecutive_failures == 0


def test_refusal_leaves_the_run_record_alone(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, mark=" ")
    run = sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0))
    with pytest.raises(sm.MergeRefused):
        run_merge(cfg, clock, run.id)
    assert sl.load_run(cfg, run.id).processed == 0


def test_cli_exit_codes(tmp_path, fake_gh, monkeypatch, capsys):
    repo, _cfg = setup(tmp_path, fake_gh)
    monkeypatch.chdir(repo.work)
    assert solo.main(["merge", "B-012"]) == 0
    assert PR_URL in capsys.readouterr().out
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "CONFLICTING"}), replace=True)
    assert solo.main(["merge", "B-012"]) == 1
    assert capsys.readouterr().out.splitlines()[0].startswith("refused: ")


# --- check only ---


def run_check(cfg, clock, run_id=None):
    return sm.merge(
        cfg, "B-012", run_id, sleep=clock.sleep, now=clock.now, check_only=True
    )


def start_loop_run(cfg):
    return sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0))


def test_check_only_does_not_merge_and_records_the_handover(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    run.consecutive_failures = 2
    sl.save_run(cfg, run)
    assert run_check(cfg, clock, run.id) == PR_URL
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [{"id": "B-012", "url": PR_URL}]
    assert after.processed == 1 and after.consecutive_failures == 0
    assert after.merged == []


def test_an_unreviewed_item_handed_over_by_a_merging_run_is_reported(
    tmp_path, fake_gh, clock
):
    # What the loop does for an item whose independent review could not be done.
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    assert run.merge_mode == "merge"
    reason = "independent review could not be done"
    sl.add_note(cfg, "B-012", "limit", reason, run.id)
    assert run_check(cfg, clock, run.id) == PR_URL
    assert merge_calls(fake_gh) == []
    after = sl.load_run(cfg, run.id)
    assert after.notes == [{"id": "B-012", "kind": "limit", "text": reason}]
    out = sl.report(cfg, after)
    assert "merged: none" in out
    assert f"  B-012: {PR_URL}" in out
    assert f"    limit: {reason}" in out


def test_check_only_refuses_when_the_branch_moved_during_the_checks(
    tmp_path, fake_gh, clock, monkeypatch
):
    # A plain merge is pinned to the checked commit; a check must not report a newer one.
    repo, cfg = setup(tmp_path, fake_gh)
    original = sm._check_ci_and_commands

    def push_meanwhile(*args):
        original(*args)
        git(repo.origin, "update-ref", "refs/heads/solo/B-012", "refs/heads/main")

    monkeypatch.setattr(sm, "_check_ci_and_commands", push_meanwhile)
    run = start_loop_run(cfg)
    with pytest.raises(sm.MergeRefused, match="changed while it was checked"):
        run_check(cfg, clock, run.id)
    assert sl.load_run(cfg, run.id).handed_over == []


def test_check_only_compares_the_exact_ref_of_the_branch(
    tmp_path, fake_gh, clock, monkeypatch
):
    # `ls-remote` matches the tail of a ref name, and this decoy sorts before the real branch.
    repo, cfg = setup(tmp_path, fake_gh)
    sha = git(repo.origin, "rev-parse", "refs/heads/solo/B-012").strip()
    git(repo.origin, "update-ref", "refs/heads/refs/heads/solo/B-012", sha)
    original = sm._check_ci_and_commands

    def push_meanwhile(*args):
        original(*args)
        git(repo.origin, "update-ref", "refs/heads/solo/B-012", "refs/heads/main")

    monkeypatch.setattr(sm, "_check_ci_and_commands", push_meanwhile)
    with pytest.raises(sm.MergeRefused, match="changed while it was checked"):
        run_check(cfg, clock)


def test_check_only_twice_counts_the_item_once(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    run_check(cfg, clock, run.id)
    run_check(cfg, clock, run.id)
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [{"id": "B-012", "url": PR_URL}]
    assert after.processed == 1


def test_check_only_without_a_run_id_does_not_count(tmp_path, fake_gh, clock):
    # A check by hand must not count in the latest loop run.
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    assert run_check(cfg, clock) == PR_URL
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [] and after.processed == 0


def test_check_only_refusal_without_a_run_id_goes_to_the_latest_run(
    tmp_path, fake_gh, clock
):
    # The same as a refusal of a plain merge.
    _repo, cfg = setup(tmp_path, fake_gh, mark=" ")
    run = start_loop_run(cfg)
    with pytest.raises(sm.MergeRefused):
        run_check(cfg, clock)
    assert sl.load_run(cfg, run.id).refusals["B-012"].startswith("refused: ")


@pytest.mark.parametrize(
    ("kwargs", "gh", "reason"),
    [
        ({"mark": " "}, None, "acceptance"),
        ({"config": '[commands]\nbuild = "exit 1"\n'}, None, "build failed"),
        ({"config": '[commands]\ntest = "exit 1"\n'}, None, "test failed"),
        ({"config": '[commands]\nlint = "exit 1"\n'}, None, "lint failed"),
        ({}, ("pr checks", [check("test", "fail")]), "CI failed"),
        ({}, ("pr view", {"mergeable": "CONFLICTING"}), "conflicts"),
    ],
)
def test_check_only_records_the_refusal(tmp_path, fake_gh, clock, kwargs, gh, reason):
    _repo, cfg = setup(tmp_path, fake_gh, **kwargs)
    if gh:
        fake_gh.on(gh[0], stdout=json.dumps(gh[1]), replace=True)
    run = start_loop_run(cfg)
    with pytest.raises(sm.MergeRefused, match=reason):
        run_check(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []
    after = sl.load_run(cfg, run.id)
    assert after.refusals["B-012"].startswith("refused: ")
    assert reason in after.refusals["B-012"]
    assert after.handed_over == [] and after.processed == 0


def test_cli_check_only(tmp_path, fake_gh, monkeypatch, capsys):
    repo, _cfg = setup(tmp_path, fake_gh)
    monkeypatch.chdir(repo.work)
    assert solo.main(["merge", "B-012", "--check-only"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"checked: {PR_URL}"]
    fake_gh.on("pr view", stdout=json.dumps({"mergeable": "CONFLICTING"}), replace=True)
    assert solo.main(["merge", "B-012", "--check-only"]) == 1
    assert capsys.readouterr().out.splitlines()[0].startswith("refused: ")
    assert merge_calls(fake_gh) == []


def test_a_run_record_without_handed_over_still_loads(tmp_path, fake_gh):
    _repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    path = sl.state_dir(cfg) / "loop" / f"{run.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("handed_over", None)
    path.write_text(json.dumps(data), encoding="utf-8")
    assert sl.load_run(cfg, run.id).handed_over == []


# --- which pull request is the item's ---


def test_a_fork_pull_request_is_not_taken_for_the_item(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    fork = pr_entry(
        repo, number=99, headRefOid="0" * 40, isCrossRepository=True, url="fork"
    )
    list_prs(fake_gh, pr_entry(repo), fork)
    assert run_merge(cfg, clock) == PR_URL
    assert merge_calls(fake_gh)[0][2] == "7"


def test_only_a_fork_pull_request_is_no_pull_request(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    list_prs(fake_gh, pr_entry(repo, isCrossRepository=True))
    with pytest.raises(sm.MergeRefused, match="no open pull request"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("check_only", [False, True])
@pytest.mark.parametrize("head", ["0" * 40, None], ids=["other commit", "no head"])
def test_refuses_a_pr_whose_head_is_not_the_checked_commit(
    tmp_path, fake_gh, clock, check_only, head
):
    repo, cfg = setup(tmp_path, fake_gh)
    list_prs(fake_gh, pr_entry(repo, headRefOid=head))
    run = start_loop_run(cfg)
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused, match="head of the pull request"):
        sm.merge(
            cfg,
            "B-012",
            run.id,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [] and after.processed == 0
    assert after.refusals["B-012"].count("refused: ") == 1


@pytest.mark.parametrize("check_only", [False, True])
@pytest.mark.parametrize("base", ["release", None], ids=["other branch", "no base"])
def test_refuses_a_pr_that_does_not_target_the_default_branch(
    tmp_path, fake_gh, clock, check_only, base
):
    repo, cfg = setup(tmp_path, fake_gh)
    list_prs(fake_gh, pr_entry(repo, baseRefName=base))
    run = start_loop_run(cfg)
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused) as refused:
        sm.merge(
            cfg,
            "B-012",
            run.id,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    assert "default branch (main)" in str(refused.value)
    assert f"#7 targets {base or 'an unknown branch'}" in str(refused.value)
    assert merge_calls(fake_gh) == []
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [] and after.processed == 0


@pytest.mark.parametrize("check_only", [False, True])
@pytest.mark.parametrize("later", ["retargeted", "gone", "unreadable"], ids=lambda v: v)
def test_refuses_a_pr_whose_base_cannot_be_confirmed_after_the_checks(
    tmp_path, fake_gh, clock, check_only, later
):
    repo, cfg = setup(tmp_path, fake_gh)
    run = start_loop_run(cfg)
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    list_prs(fake_gh, pr_entry(repo))  # the answer when the pull request is picked
    if later == "unreadable":
        fake_gh.on("pr list", rc=1, stderr="HTTP 502")
    else:
        entries = [pr_entry(repo, baseRefName="release")]
        fake_gh.on("pr list", stdout=json.dumps([] if later == "gone" else entries))
    reason = "HTTP 502" if later == "unreadable" else "while it was checked"
    with pytest.raises(sm.MergeRefused, match=reason):
        sm.merge(
            cfg,
            "B-012",
            run.id,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    assert merge_calls(fake_gh) == []
    after = sl.load_run(cfg, run.id)
    assert after.handed_over == [] and after.processed == 0


def test_a_newer_pr_to_another_branch_is_not_taken_for_the_item(
    tmp_path, fake_gh, clock
):
    repo, cfg = setup(tmp_path, fake_gh)
    other = pr_entry(repo, number=9, baseRefName="release", url="other")
    list_prs(fake_gh, pr_entry(repo), other)
    assert run_merge(cfg, clock) == PR_URL
    assert merge_calls(fake_gh)[0][2] == "7"


def test_the_pr_list_asks_for_the_base_and_keeps_every_base(tmp_path, fake_gh):
    # `list` and `impl` must still see a pull request to another branch.
    repo, cfg = setup(tmp_path, fake_gh)
    list_prs(fake_gh, pr_entry(repo, baseRefName="release"))
    assert [p["number"] for p in sl.open_impl_prs(cfg)] == [7]
    listed = next(c for c in fake_gh.calls() if c[:2] == ["pr", "list"])
    assert "baseRefName" in listed[listed.index("--json") + 1].split(",")


# --- the pull request cannot choose its own CI ---


def test_ci_expectation_comes_from_the_default_branch(tmp_path, fake_gh, clock):
    # The pull request deletes the workflow: CI is still expected, from main's version.
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        pr_workflow="deleted",
        config="[loop]\nallow_workflow_changes = true\n",
    )
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "fail")]), rc=1, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="CI failed"):
        run_merge(cfg, clock)


@pytest.mark.parametrize("pr_workflow", ["deleted", "changed", "renamed"])
def test_refuses_a_pr_that_changes_workflows(tmp_path, fake_gh, clock, pr_workflow):
    repo, cfg = setup(tmp_path, fake_gh, pr_workflow=pr_workflow)
    with pytest.raises(sm.MergeRefused, match="workflow"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_workflow_changes_can_be_allowed_by_the_owner(tmp_path, fake_gh, clock):
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        pr_workflow="changed",
        config="[loop]\nallow_workflow_changes = true\n",
    )
    assert run_merge(cfg, clock) == PR_URL


@pytest.mark.parametrize(
    "path",
    [
        ".solo/config.toml",
        ".claude/settings.json",
        ".claude/hooks/x.sh",
    ],
)
def test_refuses_a_pr_that_changes_the_config_or_claude_dir(
    tmp_path, fake_gh, clock, path
):
    repo, cfg = setup(tmp_path, fake_gh, pr_files={path: "# changed\n"})
    with pytest.raises(sm.MergeRefused, match="config|\\.claude"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_allow_workflow_changes_does_not_allow_config_changes(tmp_path, fake_gh, clock):
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config="[loop]\nallow_workflow_changes = true\n",
        pr_files={
            ".solo/config.toml": "[loop]\nallow_workflow_changes = true\nrequire_ci = 'never'\n"
        },
    )
    with pytest.raises(sm.MergeRefused, match="config"):
        run_merge(cfg, clock)


def test_the_checks_use_the_config_of_origin_not_the_working_tree(
    tmp_path, fake_gh, clock
):
    # The checked-out branch weakens the config (and the pull request does not touch it):
    # origin's config still decides, so CI is waited for and its failure refuses the merge.
    repo, cfg = setup(tmp_path, fake_gh, config='[loop]\nrequire_ci = "always"\n')
    git(repo.work, "switch", "-q", "solo/B-012")
    (repo.work / ".solo/config.toml").write_text(
        '[loop]\nrequire_ci = "never"\n', encoding="utf-8"
    )
    cfg = sc.load_config(repo.work)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "fail")]), rc=1, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="CI failed"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_refuses_when_origin_has_no_readable_config(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    push_to_main(repo, {".solo/config.toml": "[loop\n"})
    with pytest.raises(sm.MergeRefused, match="config"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/\u00e9t\u00e9.yml",  # git would quote a name like this
        ".github/workflows/new.yml",
        ".github/actions/setup/action.yml",  # a local action runs inside the workflows
    ],
)
def test_refuses_added_workflow_files_whatever_their_name(
    tmp_path, fake_gh, clock, path
):
    repo, cfg = setup(tmp_path, fake_gh, pr_files={path: "name: x\n"})
    with pytest.raises(sm.MergeRefused, match="workflow"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_a_workflow_with_an_unusual_name_still_makes_ci_expected(
    tmp_path, fake_gh, clock
):
    _repo, cfg = setup(tmp_path, fake_gh, workflow_file="\u00e9t\u00e9.yml")
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "fail")]), rc=1, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="CI failed"):
        run_merge(cfg, clock)


def test_a_refusal_is_recorded_in_the_run_for_loop_fail(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, mark=" ")
    run = sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0))
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused):
        run_merge(cfg, clock, run.id)
    recorded = sl.load_run(cfg, run.id).refusals["B-012"]
    assert recorded.startswith("refused: ") and "acceptance" in recorded


class SlowClock(Clock):
    """A fake clock whose `sleep` also yields a little real time to the local checks."""

    def sleep(self, seconds: float) -> None:
        time.sleep(0.02)
        super().sleep(seconds)


def _wait_for(path, seconds=15.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.exists():
            return True
        time.sleep(0.02)
    return False


def _marker_config(tmp_path, body: str) -> str:
    marks = tmp_path / "marks"
    marks.mkdir()
    return f'[commands]\ntest = "{body.format(m=marks)}"\n', marks


def test_local_checks_and_ci_run_at_the_same_time(tmp_path, fake_gh, monkeypatch):
    config, marks = _marker_config(
        tmp_path, "touch {m}/started; sleep 1; touch {m}/finished"
    )
    _repo, cfg = setup(tmp_path, fake_gh, config=config)
    seen = {}

    def fake_ci(cfg, base, number, sleep, now):
        seen["started"] = _wait_for(marks / "started")
        seen["running"] = not (marks / "finished").exists()

    monkeypatch.setattr(sm, "_check_ci", fake_ci)
    assert run_merge(cfg, SlowClock()) == PR_URL
    assert seen == {"started": True, "running": True}
    assert (marks / "finished").exists()  # the merge waited for the local checks


def test_a_failing_local_check_is_refused_without_waiting_for_ci(tmp_path, fake_gh):
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config='[loop]\nci_timeout = 100000\n[commands]\ntest = "exit 1"\n',
    )
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="test failed"):
        run_merge(cfg, SlowClock())
    assert merge_calls(fake_gh) == []


def test_a_failing_ci_stops_the_local_checks(tmp_path, fake_gh, monkeypatch):
    config, marks = _marker_config(
        tmp_path, "touch {m}/started; sleep 30; touch {m}/finished"
    )
    repo, cfg = setup(tmp_path, fake_gh, config=config)

    def fake_ci(cfg, base, number, sleep, now):
        assert _wait_for(marks / "started")
        raise sm.MergeRefused("CI failed: test")

    monkeypatch.setattr(sm, "_check_ci", fake_ci)
    began = time.monotonic()
    run = sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0))
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused, match="CI failed"):
        run_merge(cfg, SlowClock(), run.id)
    assert time.monotonic() - began < 20  # it did not wait for the 30 s command
    assert not (marks / "finished").exists()
    assert merge_calls(fake_gh) == []
    assert sl.load_run(cfg, run.id).refusals["B-012"].startswith("refused: CI failed")
    assert no_leftover_worktrees(repo)


def test_both_passing_merges(tmp_path, fake_gh):
    _repo, cfg = setup(tmp_path, fake_gh, config='[commands]\ntest = "true"\n')
    assert run_merge(cfg, SlowClock()) == PR_URL
    assert len(merge_calls(fake_gh)) == 1


def test_merge_uses_the_overrides_of_the_run(tmp_path, fake_gh, clock):
    import solo_loop

    _repo, cfg = setup(tmp_path, fake_gh)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    run = solo_loop.LoopRun(
        id="r1",
        started="x",
        overrides={"ci_timeout": 60},
        reviews={"B-012": "reviewed"},
    )
    solo_loop.save_run(cfg, run)
    with pytest.raises(sm.MergeRefused, match="CI did not finish"):
        run_merge(cfg, clock, "r1")
    assert clock.t < 1000.0 + 300  # the default ci_timeout is 1800


def test_a_local_check_over_its_time_is_killed_and_refused(tmp_path, fake_gh):
    marks = tmp_path / "marks"
    marks.mkdir()
    pidfile = marks / "pid"
    # A child in the same group: killing only the shell would leave it running.
    config = (
        "[loop]\nci_timeout = 100000\nlocal_check_timeout = 1\n"
        f'[commands]\ntest = "sleep 60 & echo $! > {pidfile}; wait"\n'
    )
    _repo, cfg = setup(tmp_path, fake_gh, config=config)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="test timed out"):
        run_merge(cfg, SlowClock())
    pid = int(pidfile.read_text())
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.05)
    else:
        os.kill(pid, 9)
        pytest.fail("the child of the timed-out check is still running")
    assert merge_calls(fake_gh) == []


def test_a_local_check_keeps_only_the_end_of_its_output(tmp_path, fake_gh, monkeypatch):
    config = (
        "[loop]\nci_timeout = 100000\n"
        "[commands]\ntest = \"head -c 5000000 /dev/zero | tr '\\\\0' x; echo; echo the-end; exit 1\"\n"
    )
    _repo, cfg = setup(tmp_path, fake_gh, config=config)
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    kept: list[int] = []
    real = sm.solo_proc.read_tail

    def spy(stream, limit):
        data = real(stream, limit)
        kept.append(len(data))
        return data

    monkeypatch.setattr(sm.solo_proc, "read_tail", spy)
    with pytest.raises(sm.MergeRefused, match="test failed.*the-end"):
        run_merge(cfg, SlowClock())
    assert kept and max(kept) <= sm.TAIL_BYTES


def test_read_tail_is_bounded():
    import io

    import solo_proc

    data = b"a" * 300000 + b"tail"
    assert solo_proc.read_tail(io.BytesIO(data), 100) == b"a" * 96 + b"tail"


MODULE_FILES = {"svc_a/marker": "a\n", "svc_b/marker": "b\n"}


def test_module_test_runs_in_the_module_path(tmp_path, fake_gh, clock):
    # `marker` exists only under svc_a: the command passes only when run there
    config = (
        '[commands]\ntest = "exit 1"\n'
        '[modules.a]\npath = "svc_a"\ntest = "test -f marker"\n'
    )
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["a"],
        main_modules=["a"],
        pr_files=MODULE_FILES,
    )
    assert run_merge(cfg, clock) == PR_URL


def test_failing_module_lint_is_refused_and_later_commands_do_not_run(
    tmp_path, fake_gh, clock
):
    later = tmp_path / "later"
    config = (
        '[modules.a]\npath = "svc_a"\nlint = "exit 1"\n'
        f'[modules.b]\npath = "svc_b"\nlint = "touch {later}"\n'
    )
    repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["a", "b"],
        main_modules=["a", "b"],
        pr_files=MODULE_FILES,
    )
    with pytest.raises(sm.MergeRefused, match="lint failed"):
        run_merge(cfg, clock)
    assert not later.exists()
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_an_item_without_modules_runs_the_top_level_command_once(
    tmp_path, fake_gh, clock
):
    count = tmp_path / "count"
    config = (
        f'[commands]\ntest = "echo x >> {count}"\n'
        '[modules.a]\npath = "svc_a"\ntest = "exit 1"\n'
    )
    _repo, cfg = setup(tmp_path, fake_gh, config=config, pr_files=MODULE_FILES)
    assert run_merge(cfg, clock) == PR_URL
    assert count.read_text().splitlines() == ["x"]


def test_a_module_without_the_command_falls_back_to_the_top_level_one(
    tmp_path, fake_gh, clock
):
    count = tmp_path / "count"
    config = (
        f'[commands]\ntest = "echo x >> {count}"\n'
        '[modules.a]\npath = "svc_a"\n'
        '[modules.b]\npath = "svc_b"\ntest = "test -f marker"\n'
    )
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["a", "b"],
        main_modules=["a", "b"],
        pr_files=MODULE_FILES,
    )
    assert run_merge(cfg, clock) == PR_URL
    assert count.read_text().splitlines() == ["x"]


def test_a_module_command_over_its_time_is_refused(tmp_path, fake_gh):
    config = (
        "[loop]\nci_timeout = 100000\nlocal_check_timeout = 1\n"
        '[modules.a]\npath = "svc_a"\ntest = "sleep 60"\n'
    )
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["a"],
        main_modules=["a"],
        pr_files=MODULE_FILES,
    )
    fake_gh.on(
        "pr checks", stdout=json.dumps([check("test", "pending")]), rc=8, replace=True
    )
    with pytest.raises(sm.MergeRefused, match="test timed out"):
        run_merge(cfg, SlowClock())
    assert merge_calls(fake_gh) == []


def test_a_pull_request_cannot_move_its_item_to_another_module(
    tmp_path, fake_gh, clock
):
    weaker = tmp_path / "weaker"
    config = (
        '[modules.a]\npath = "svc_a"\ntest = "exit 1"\n'
        f'[modules.b]\npath = "svc_b"\ntest = "touch {weaker}"\n'
    )
    repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["b"],
        main_modules=["a"],
        pr_files=MODULE_FILES,
    )
    with pytest.raises(sm.MergeRefused, match="test failed on the branch in svc_a"):
        run_merge(cfg, clock)
    assert not weaker.exists()
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize(
    "main_modules",
    [[], None],
    ids=["item without modules on main", "no item on main"],
)
def test_modules_added_by_the_pull_request_do_not_replace_the_top_level_command(
    tmp_path, fake_gh, clock, main_modules
):
    count = tmp_path / "count"
    weaker = tmp_path / "weaker"
    config = (
        f'[commands]\ntest = "echo x >> {count}"\n'
        f'[modules.a]\npath = "svc_a"\ntest = "touch {weaker}"\n'
    )
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config=config,
        modules=["a"],
        main_modules=main_modules,
        pr_files=MODULE_FILES,
    )
    assert run_merge(cfg, clock) == PR_URL
    assert count.read_text().splitlines() == ["x"]
    assert not weaker.exists()


def test_refuses_when_the_default_branch_backlog_cannot_be_read(
    tmp_path, fake_gh, clock
):
    repo, cfg = setup(tmp_path, fake_gh)
    (repo.seed / "docs/backlog/B-099.md").write_bytes(b"\xff\n")
    push_to_main(repo, {})
    with pytest.raises(
        sm.MergeRefused,
        match=r"backlog of the default branch: docs/backlog/B-099\.md is not valid UTF-8",
    ):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


# --- the protected paths ignore case (macOS maps `.Claude/` to `.claude/`) ---


@pytest.mark.parametrize("path", [".Claude/settings.json", ".Solo/config.toml"])
def test_refuses_config_and_claude_paths_in_any_case(tmp_path, fake_gh, clock, path):
    repo, cfg = setup(tmp_path, fake_gh)
    push_exact_path(repo, "solo/B-012", path, "# changed\n", tmp_path / "index")
    list_prs(fake_gh, pr_entry(repo))
    with pytest.raises(sm.MergeRefused, match="config or \\.claude"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize("allowed", [False, True])
def test_workflow_paths_in_any_case_need_the_owner(tmp_path, fake_gh, clock, allowed):
    config = "[loop]\nallow_workflow_changes = true\n" if allowed else ""
    repo, cfg = setup(tmp_path, fake_gh, config=config)
    push_exact_path(
        repo, "solo/B-012", ".GitHub/Workflows/x.yml", WORKFLOW, tmp_path / "index"
    )
    list_prs(fake_gh, pr_entry(repo))
    if allowed:
        assert run_merge(cfg, clock) == PR_URL
        return
    with pytest.raises(sm.MergeRefused, match="changes CI workflows"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


# --- `[security] protected_paths`: files that define what the checks run ---

PROTECTED = '[security]\nprotected_paths = ["Taskfile.yml", "ci/"]\n'


@pytest.mark.parametrize("path", ["Taskfile.yml", "ci/run.sh"])
def test_refuses_a_pr_that_changes_a_protected_path(tmp_path, fake_gh, clock, path):
    repo, cfg = setup(tmp_path, fake_gh, config=PROTECTED, pr_files={path: "x\n"})
    with pytest.raises(sm.MergeRefused, match=f"protected path.*{path}"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize("entry", ["./Taskfile.yml", "././Taskfile.yml"])
def test_a_leading_dot_slash_in_protected_paths_is_ignored(
    tmp_path, fake_gh, clock, entry
):
    config = f'[security]\nprotected_paths = ["{entry}"]\n'
    _repo, cfg = setup(
        tmp_path, fake_gh, config=config, pr_files={"Taskfile.yml": "x\n"}
    )
    with pytest.raises(sm.MergeRefused, match="protected path.*Taskfile.yml"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("path", ["taskfile.yml", "CI/run.sh"])
def test_protected_paths_ignore_case(tmp_path, fake_gh, clock, path):
    repo, cfg = setup(tmp_path, fake_gh, config=PROTECTED)
    push_exact_path(repo, "solo/B-012", path, "x\n", tmp_path / "index")
    list_prs(fake_gh, pr_entry(repo))
    with pytest.raises(sm.MergeRefused, match=f"protected path.*{path}"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("config", ["", "[security]\nprotected_paths = []\n"])
def test_without_protected_paths_the_same_change_merges(
    tmp_path, fake_gh, clock, config
):
    _repo, cfg = setup(
        tmp_path, fake_gh, config=config, pr_files={"Taskfile.yml": "x\n"}
    )
    assert run_merge(cfg, clock) == PR_URL


def test_a_path_outside_protected_paths_merges(tmp_path, fake_gh, clock):
    _repo, cfg = setup(
        tmp_path, fake_gh, config=PROTECTED, pr_files={"src/Taskfile.yml": "x\n"}
    )
    assert run_merge(cfg, clock) == PR_URL


def test_moving_a_protected_file_away_is_refused(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh, config=PROTECTED)
    push_to_main(repo, {"Taskfile.yml": "version: '3'\n"})
    git(repo.work, "fetch", "-q", "origin")
    git(repo.work, "switch", "-q", "solo/B-012")
    git(repo.work, "merge", "-q", "--no-edit", "origin/main")
    git(repo.work, "mv", "Taskfile.yml", "docs/old-taskfile.yml")
    git(repo.work, "commit", "-qm", "move the Taskfile")
    git(repo.work, "push", "-q", "origin", "solo/B-012")
    git(repo.work, "switch", "-q", "main")
    list_prs(fake_gh, pr_entry(repo))
    with pytest.raises(sm.MergeRefused, match="protected path.*Taskfile.yml"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


def test_allow_workflow_changes_does_not_allow_protected_paths(
    tmp_path, fake_gh, clock
):
    _repo, cfg = setup(
        tmp_path,
        fake_gh,
        config="[loop]\nallow_workflow_changes = true\n" + PROTECTED,
        pr_files={"Taskfile.yml": "x\n"},
    )
    with pytest.raises(sm.MergeRefused, match="protected path"):
        run_merge(cfg, clock)


def test_protected_paths_come_from_the_config_of_origin(tmp_path, fake_gh, clock):
    # The working tree drops the list: origin's config still protects the file.
    repo, _cfg = setup(
        tmp_path, fake_gh, config=PROTECTED, pr_files={"Taskfile.yml": "x\n"}
    )
    (repo.work / ".solo/config.toml").write_text("", encoding="utf-8")
    with pytest.raises(sm.MergeRefused, match="protected path"):
        run_merge(sc.load_config(repo.work), clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("moved", [False, True])
def test_the_local_checks_see_a_default_branch_that_moved_on(
    tmp_path, fake_gh, clock, moved
):
    repo, cfg = setup(
        tmp_path, fake_gh, config='[commands]\ntest = "test -f new.txt"\n'
    )
    if not moved:  # the branch alone does not hold the file
        with pytest.raises(sm.MergeRefused, match="test failed"):
            run_merge(cfg, clock)
        return
    git(repo.work, "switch", "-q", "main")
    push_to_main(repo, {"new.txt": "x\n"})
    assert run_merge(cfg, clock) == PR_URL


# --- a symlink or gitlink at a protected path, or at a parent of one ---


def push_link(repo, fake_gh, tmp_path, path, mode):
    """Add a symlink (120000) or a gitlink (160000) to the pull request's branch."""
    target = "docs"
    if mode == "160000":
        target = git(repo.origin, "rev-parse", "refs/heads/main").strip()
    push_exact_path(repo, "solo/B-012", path, target, tmp_path / "index", mode=mode)
    list_prs(fake_gh, pr_entry(repo))


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", [".claude", ".Claude", ".solo/config.toml"])
def test_refuses_a_link_at_the_claude_dir_or_config(
    tmp_path, fake_gh, clock, path, mode
):
    repo, cfg = setup(tmp_path, fake_gh)
    push_link(repo, fake_gh, tmp_path, path, mode)
    with pytest.raises(sm.MergeRefused, match="config or \\.claude"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", [".github", ".github/workflows", ".GitHub"])
def test_refuses_a_link_at_a_parent_of_the_workflows(
    tmp_path, fake_gh, clock, path, mode
):
    # Nothing is tracked under .github/: only the link itself shows up in the diff.
    repo, cfg = setup(tmp_path, fake_gh, workflow=None)
    push_link(repo, fake_gh, tmp_path, path, mode)
    with pytest.raises(sm.MergeRefused, match="changes CI workflows"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", ["ci", "CI", "ci/scripts"])
def test_refuses_a_link_at_a_parent_of_a_protected_path(
    tmp_path, fake_gh, clock, path, mode
):
    config = '[security]\nprotected_paths = ["ci/scripts/"]\n'
    repo, cfg = setup(tmp_path, fake_gh, config=config)
    push_link(repo, fake_gh, tmp_path, path, mode)
    with pytest.raises(sm.MergeRefused, match="protected path"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize(
    "path", ["link", ".claude-x", ".github-old", ".solo-x", "ci-old", "docs/ci"]
)
def test_an_unrelated_link_merges(tmp_path, fake_gh, clock, path, mode):
    config = '[security]\nprotected_paths = ["ci/scripts/"]\n'
    repo, cfg = setup(tmp_path, fake_gh, config=config, workflow=None)
    push_link(repo, fake_gh, tmp_path, path, mode)
    assert run_merge(cfg, clock) == PR_URL


def test_ignore_settings_of_submodules_do_not_hide_a_gitlink(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    push_link(repo, fake_gh, tmp_path, ".claude", "160000")
    (repo.work / ".gitmodules").write_text(
        '[submodule "x"]\n\tpath = .claude\n\turl = ./x\n\tignore = all\n',
        encoding="utf-8",
    )
    with pytest.raises(sm.MergeRefused, match="config or \\.claude"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []


# Built from parts so that no scanner takes this file for a leak.
FAKE_TOKEN = "ghp_" + "a" * 30


@pytest.mark.parametrize("filler", ["", "x" * 440], ids=["short", "cut"])
def test_a_refusal_that_holds_a_secret_is_not_recorded(
    tmp_path, fake_gh, clock, filler
):
    # "cut": the token straddles the length limit of a recorded reason.
    command = f"echo {filler} {FAKE_TOKEN}; exit 1"
    _repo, cfg = setup(tmp_path, fake_gh, config=f'[commands]\ntest = "{command}"\n')
    run = start_loop_run(cfg)
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused, match=FAKE_TOKEN):  # what merge prints
        run_merge(cfg, clock, run.id)
    recorded = sl.load_run(cfg, run.id).refusals["B-012"]
    assert recorded.startswith("refused: test failed on the branch (")
    assert "ghp_" not in recorded


def test_a_secret_cut_by_the_output_limit_is_not_recorded(tmp_path, fake_gh, clock):
    # One line longer than what is kept: the cut falls inside the token.
    filler = sm.TAIL_BYTES + 10 - len(FAKE_TOKEN) - 2  # the space and the newline
    command = (
        f"printf '%s ' {FAKE_TOKEN}; head -c {filler} /dev/zero | tr '\\\\0' x; "
        "echo; exit 1"
    )
    _repo, cfg = setup(tmp_path, fake_gh, config=f'[commands]\ntest = "{command}"\n')
    run = start_loop_run(cfg)
    sl.record_review(cfg, "B-012", "reviewed", run.id)
    with pytest.raises(sm.MergeRefused):
        run_merge(cfg, clock, run.id)
    recorded = sl.load_run(cfg, run.id).refusals["B-012"]
    assert recorded.startswith("refused: test failed on the branch (")
    assert "a" * 10 not in recorded


# --- handoff and unreadable run records ---


NEVER = '[loop]\nmerge = "never"\n'


@pytest.mark.parametrize("check_only", [False, True])
@pytest.mark.parametrize(
    "run_id", ["20261213-000000", "broken", "../loop/broken", "a/b", ""]
)
def test_an_unreadable_run_is_refused(tmp_path, fake_gh, clock, run_id, check_only):
    _repo, cfg = setup(tmp_path, fake_gh)
    runs = sl.state_dir(cfg) / "loop"
    runs.mkdir(parents=True)
    (runs / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(sm.MergeRefused, match="run"):
        sm.merge(
            cfg,
            "B-012",
            run_id,
            sleep=clock.sleep,
            now=clock.now,
            check_only=check_only,
        )
    assert merge_calls(fake_gh) == []


def test_cli_refuses_an_unknown_run(tmp_path, fake_gh, monkeypatch, capsys):
    repo, _cfg = setup(tmp_path, fake_gh)
    monkeypatch.chdir(repo.work)
    assert solo.main(["merge", "B-012", "--run", "20261213-000000"]) == 1
    assert capsys.readouterr().out.startswith("refused: ")
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize("mode", ["handoff", "Merge"])
def test_a_run_that_does_not_merge_refuses_a_real_merge(tmp_path, fake_gh, clock, mode):
    repo, cfg = setup(tmp_path, fake_gh)  # the config of origin says "auto"
    run = start_loop_run(cfg)
    run.merge_mode = mode
    sl.save_run(cfg, run)
    with pytest.raises(sm.MergeRefused, match="hands pull requests over"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)
    after = sl.load_run(cfg, run.id)
    assert "hands pull requests over" in after.refusals["B-012"]
    assert after.merged == [] and after.processed == 0


def test_merge_never_on_origin_refuses_a_run_that_says_merge(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh, config=NEVER)
    run = start_loop_run(cfg)
    run.merge_mode = "merge"
    run.reviews = {"B-012": "reviewed"}
    sl.save_run(cfg, run)
    # The working tree says "auto": only the config of origin forbids the merge.
    (repo.work / ".solo/config.toml").write_text(
        '[loop]\nmerge = "auto"\n', encoding="utf-8"
    )
    cfg = sc.load_config(repo.work)
    with pytest.raises(sm.MergeRefused, match="loop.merge"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)
    assert "loop.merge" in sl.load_run(cfg, run.id).refusals["B-012"]


ALLOWED = '[loop]\nmerge = "never"\nallow_merge_override = true\n'


def _reviewed_run(cfg, words=()):
    run = sl.start_run(cfg, datetime.datetime(2026, 12, 13, 9, 0, 0), list(words))
    run.reviews = {"B-012": "reviewed"}
    sl.save_run(cfg, run)
    return run


def test_merge_auto_with_the_permission_of_origin_merges(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config=ALLOWED)
    run = _reviewed_run(cfg, ["merge=auto"])
    assert run.merge_mode == "merge"
    assert run_merge(cfg, clock, run.id) == PR_URL
    assert len(merge_calls(fake_gh)) == 1
    assert sl.load_run(cfg, run.id).merged == ["B-012"]


def test_the_permission_alone_does_not_merge(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config=ALLOWED)
    run = _reviewed_run(cfg)
    run.merge_mode = "merge"
    sl.save_run(cfg, run)
    with pytest.raises(sm.MergeRefused, match="loop.merge"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []


@pytest.mark.parametrize(
    "tamper",
    [
        {"merge_override": "auto"},
        {"overrides": {"merge": "auto"}},
        {"overrides": {"allow_merge_override": True}},
        {"merge_override": "auto", "overrides": {"allow_merge_override": True}},
    ],
)
def test_a_record_cannot_grant_itself_a_merge(tmp_path, fake_gh, clock, tamper):
    repo, cfg = setup(tmp_path, fake_gh, config=NEVER)
    run = _reviewed_run(cfg)
    run.merge_mode = "merge"
    for name, value in tamper.items():
        setattr(run, name, value)
    sl.save_run(cfg, run)
    # The working tree grants it: only origin counts.
    (repo.work / ".solo/config.toml").write_text(ALLOWED, encoding="utf-8")
    cfg = sc.load_config(repo.work)
    with pytest.raises(sm.MergeRefused, match="loop.merge") as refused:
        run_merge(cfg, clock, run.id)
    # only a run that asked for merge=auto is told why it was not permitted
    assert ("merge=auto is not permitted" in str(refused.value)) == (
        "merge_override" in tamper
    )
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)


def test_merge_never_override_refuses_a_real_merge(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh)  # the config of origin says "auto"
    run = _reviewed_run(cfg, ["merge=never"])
    assert run.merge_mode == "handoff"
    with pytest.raises(sm.MergeRefused, match="hands pull requests over"):
        run_merge(cfg, clock, run.id)
    # Even when the record was changed to say "merge".
    run = sl.load_run(cfg, run.id)
    run.merge_mode = "merge"
    sl.save_run(cfg, run)
    with pytest.raises(sm.MergeRefused, match="merge=never"):
        run_merge(cfg, clock, run.id)
    assert merge_calls(fake_gh) == []
    assert run_check(cfg, clock, run.id) == PR_URL


def test_check_only_still_works_for_a_handoff_run(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config=NEVER)
    run = start_loop_run(cfg)
    assert run.merge_mode == "handoff"
    assert run_check(cfg, clock, run.id) == PR_URL
    assert merge_calls(fake_gh) == []
    assert sl.load_run(cfg, run.id).handed_over == [{"id": "B-012", "url": PR_URL}]


def test_a_merge_by_hand_is_not_limited_by_handoff(tmp_path, fake_gh, clock):
    _repo, cfg = setup(tmp_path, fake_gh, config=NEVER)
    start_loop_run(cfg)  # the latest record says "handoff"
    assert run_merge(cfg, clock) == PR_URL
    assert len(merge_calls(fake_gh)) == 1


def test_refuses_a_branch_item_that_is_not_utf8(tmp_path, fake_gh, clock):
    repo, cfg = setup(tmp_path, fake_gh)
    git(repo.work, "switch", "-q", "solo/B-012")
    (repo.work / "docs/backlog/B-012.md").write_bytes(b"\xff\n")
    git(repo.work, "commit", "-qam", "break the item")
    git(repo.work, "push", "-q", "origin", "solo/B-012")
    git(repo.work, "switch", "-q", "main")
    list_prs(fake_gh, pr_entry(repo))
    with pytest.raises(sm.MergeRefused, match=r"cannot read .*B-012\.md"):
        run_merge(cfg, clock)
    assert merge_calls(fake_gh) == []
    assert no_leftover_worktrees(repo)
