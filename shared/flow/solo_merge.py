"""solo_merge: check every merge condition of an implementation PR, then merge it (or only check).

Conditions (all checked here, in the CLI, not left to the AI): the item is `done` and every
non-`(manual)` acceptance condition is marked; build, test and lint pass on the PR's branch;
CI passes (when the project has CI for pull requests); the PR can be merged; the PR's head is the
commit of origin's branch that is checked; the PR targets the default branch (looked at when it is
picked and again after CI). The merge is pinned to that commit
(`--match-head-commit`). With `check_only` the same conditions are checked and nothing is merged.
"""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import solo_branch
import solo_items
import solo_loop
import solo_proc
import solo_publish
from solo_config import (
    CONFIG_PATH,
    Config,
    SoloError,
    build_argv,
    check_runs,
    load_config_text,
    with_loop_overrides,
)

TAIL_BYTES = 65536  # how much of the end of a local check's output is kept
CI_POLL = 5.0  # seconds between two looks at the checks
CI_SETTLE = 10.0  # seconds to wait after all checks passed, for late workflows
# about a minute: right after another merge GitHub takes a while to answer
MERGEABLE_ATTEMPTS = 30
MERGEABLE_POLL = 2.0  # seconds between two looks at the mergeable state
VIEW_FAILURES = 3  # failed views after CI before giving up: each may take `git_timeout`
PULL_REQUEST_RE = re.compile(r"\bpull_request(_target)?\b")


class MergeRefused(SoloError):
    """A merge condition is not met. The message starts with `refused:`."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"refused: {reason}")


def _gh(cfg: Config, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return solo_proc.run_gh(cfg.root, *args)
    except solo_proc.ProcError as exc:
        raise MergeRefused(str(exc)) from exc


def _first_line(res: subprocess.CompletedProcess[str]) -> str:
    lines = (res.stderr or res.stdout).strip().splitlines()
    return lines[0] if lines else f"exit code {res.returncode}"


def _find_pr(cfg: Config, item_id: str) -> dict:
    try:
        prs = solo_loop.open_impl_prs(cfg)
        default = solo_publish.default_branch(cfg.root)
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    mine = [p for p in prs if p["item"] == item_id and not p.get("isDraft")]
    if not mine:
        raise MergeRefused(
            f"no open pull request for {item_id} (drafts are not merged)"
        )
    # The checks compare against the default branch: a merge into another one was not checked.
    usable = [p for p in mine if p.get("baseRefName") == default]
    if not usable:
        others = ", ".join(
            f"#{p['number']} targets {p.get('baseRefName') or 'an unknown branch'}"
            for p in mine
        )
        raise MergeRefused(
            f"no open pull request for {item_id} targets the default branch "
            f"({default}): {others}"
        )
    return max(usable, key=lambda p: int(p["number"]))


def _check_base_unchanged(cfg: Config, number: int) -> None:
    """Refuse unless the pull request still targets the default branch.

    It can be retargeted while it is checked, which `--match-head-commit` does not notice.
    A list that cannot be read refuses too.
    """
    try:
        prs = solo_loop.open_impl_prs(cfg)
        default = solo_publish.default_branch(cfg.root)
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    if not any(
        int(p["number"]) == number and p.get("baseRefName") == default for p in prs
    ):
        raise MergeRefused(
            f"pull request #{number} was closed or retargeted from the default branch "
            f"({default}) while it was checked; check it again"
        )


def _default_modules(cfg: Config, item_id: str) -> list[str]:
    """The modules of the item on the default branch of origin.

    Never the pull request's: it could name a module with weaker checks. An item that is not
    there has no modules, so the top-level commands run.
    """
    try:
        items = solo_loop.origin_items(cfg)
    except (SoloError, UnicodeDecodeError) as exc:
        raise MergeRefused(
            f"cannot read the backlog of the default branch: {exc}"
        ) from exc
    return next((i.modules for i in items if i.id == item_id), [])


def _check_item(cfg: Config, wt: Path, item_id: str) -> None:
    """Check that the item is finished on the branch."""
    rel = cfg.backlog_dir.relative_to(cfg.root).as_posix()
    path = wt / rel / f"{item_id}.md"
    if not path.is_file():
        raise MergeRefused(f"{item_id} has no item file on the pull request's branch")
    try:
        text = solo_items.decode_item(path.read_bytes(), f"{rel}/{item_id}.md")
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    item = solo_items.parse_item(path, text)
    if item.status != "done":
        raise MergeRefused(
            f"{item_id} is not done on the branch (status: {item.status})"
        )
    open_conditions = [
        c for c in solo_items.criteria(item) if not c.manual and not c.checked
    ]
    if open_conditions:
        numbers = ", ".join(str(c.index) for c in open_conditions)
        raise MergeRefused(
            f"acceptance condition(s) {numbers} of {item_id} are not marked"
        )


class _LocalChecks:
    """Runs build, test and lint of the branch in a background thread, one after the other.

    The first failure is kept in `error`. `stop` ends a running command (and its children) early.
    """

    def __init__(self, cfg: Config, wt: Path, modules: list[str]) -> None:
        # The checks come from the loop owner's config, not the branch's: a pull request
        # cannot weaken them. They run in the branch's tree.
        self._wt = wt
        self._modules = modules
        # A check that can read copied files may print them, and the reason of a refusal can be
        # put on the pull request. Read before the code of the pull request runs.
        self._hide_output = bool(solo_branch.included_paths(wt))
        self._cfg = dataclasses.replace(
            cfg, root=wt, backlog_dir=wt / cfg.backlog_dir.relative_to(cfg.root)
        )
        self.error: MergeRefused | None = None
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def finished(self) -> bool:
        return not self._thread.is_alive()

    def join(self) -> None:
        self._thread.join()

    def stop(self) -> None:
        with self._lock:
            self._stopped.set()
            if self._proc is not None:
                solo_proc.kill_group(self._proc)
        self._thread.join()

    def _run(self) -> None:
        try:
            argv = build_argv(self._cfg, "build")
            if argv is not None:
                self._run_one("build", argv, self._wt)
            # The same rule as `solo run`: the modules of the item, else the top-level command.
            for name in ("test", "lint"):
                for argv, cwd in check_runs(self._cfg, name, self._modules):
                    self._run_one(name, argv, cwd)
        except MergeRefused as exc:
            self.error = exc

    def _run_one(self, name: str, argv: list[str], cwd: Path) -> None:
        with self._lock:
            if self._stopped.is_set():
                return
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,  # its own group: stop kills the children too
                )
            except OSError as exc:
                raise MergeRefused(f"{name} could not run: {exc}") from exc
            self._proc = proc
        # Only the end of the output is kept: a command that prints without end must not fill memory.
        tail_box: list[bytes] = []
        stream = proc.stdout
        assert stream is not None

        def collect() -> None:
            tail_box.append(solo_proc.read_tail(stream, TAIL_BYTES))

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        limit = int(self._cfg.loop["local_check_timeout"])
        timed_out = False
        try:
            proc.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            timed_out = True
            solo_proc.kill_group(proc)
            proc.wait()
        reader.join(timeout=10)  # a child that left the group may still hold the pipe
        with self._lock:
            self._proc = None
        if self._stopped.is_set():
            return
        if timed_out:
            raise MergeRefused(f"{name} timed out on the branch (over {limit}s)")
        out = tail_box[0].decode(errors="replace") if tail_box else ""
        if proc.returncode != 0:
            lines = out.splitlines()
            if tail_box and len(tail_box[0]) >= TAIL_BYTES:
                # The first line may be cut: what is left of a secret no longer looks like one.
                lines = lines[1:]
                if not "".join(lines).strip():
                    lines = ["(the last line is too long to show)"]
            tail = "\n".join(lines).strip().splitlines()[-1:] or [""]
            if self._hide_output:
                tail = ["(output withheld: the check could read the copied files)"]
            where = (
                "" if cwd == self._wt else f" in {cwd.relative_to(self._wt).as_posix()}"
            )
            raise MergeRefused(
                f"{name} failed on the branch{where} (exit {proc.returncode}): {tail[0]}"
            )


def _check_ci_and_commands(
    cfg: Config,
    wt: Path,
    base: str,
    number: int,
    modules: list[str],
    sleep: Callable[[float], None],
    now: Callable[[], float],
) -> None:
    """Run the local checks and wait for CI at the same time.

    The first failure refuses at once and stops the other side. When both fail at the same
    moment the local failure is reported.
    """
    local = _LocalChecks(cfg, wt, modules)

    def watch(seconds: float) -> None:
        # Looked at before and after each wait of the CI poll, so a local failure ends it.
        if local.error is not None:
            raise local.error
        sleep(seconds)
        if local.error is not None:
            raise local.error

    local.start()
    try:
        try:
            _check_ci(cfg, base, number, watch, now)
        except MergeRefused:
            local.stop()
            if local.error is not None:
                raise local.error from None
            raise
        local.join()
        if local.error is not None:
            raise local.error
    finally:
        local.stop()


def _combine_with_base(cfg: Config, wt: Path, base: str, sha: str) -> None:
    """When `base` moved on since the branch was cut, check the branch merged with it.

    The merge stays uncommitted in the temporary worktree: nothing is pushed.
    """
    try:
        if solo_branch.is_ancestor(cfg, base, sha):
            return
        res = solo_publish.git(
            wt,
            "-c",
            "user.name=solo",
            "-c",
            "user.email=solo@localhost",
            "merge",
            "--no-commit",
            "--no-ff",
            base,
            check=False,
        )
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    if res.returncode == 0:
        return
    unmerged = solo_publish.git(wt, "ls-files", "--unmerged", check=False)
    if unmerged.stdout.strip():
        raise MergeRefused("the pull request conflicts with the default branch")
    lines = res.stderr.decode(errors="replace").strip().splitlines()
    raise MergeRefused(
        "cannot merge the default branch into the pull request: "
        + (lines[0] if lines else f"git exited {res.returncode}")
    )


# GitHub reports BEHIND when branch protection requires an up to date branch.
BEHIND_REASON = (
    "the pull request is behind the default branch and branch protection has "
    "'Require branches to be up to date before merging'; update the pull request's "
    "branch and check it again, or turn that rule off (to keep parallel waves from "
    "causing this without turning it off, set parallel = 1 under [loop])"
)


def _view_mergeable(cfg: Config, number: int) -> tuple[object, object]:
    """The `mergeable` and `mergeStateStatus` of the pull request."""
    res = _gh(cfg, "pr", "view", str(number), "--json", "mergeable,mergeStateStatus")
    if res.returncode != 0:
        raise MergeRefused(f"cannot read the pull request: {_first_line(res)}")
    try:
        data = json.loads(res.stdout)
        return data.get("mergeable"), data.get("mergeStateStatus")
    except (ValueError, AttributeError):
        raise MergeRefused("cannot read the pull request's mergeable state") from None


def _check_mergeable(cfg: Config, number: int, sleep: Callable[[float], None]) -> None:
    for _attempt in range(MERGEABLE_ATTEMPTS):
        state, status = _view_mergeable(cfg, number)
        if state == "CONFLICTING":
            raise MergeRefused("the pull request has conflicts with the default branch")
        if status == "BEHIND":
            raise MergeRefused(BEHIND_REASON)
        if state == "MERGEABLE":
            return
        sleep(MERGEABLE_POLL)  # UNKNOWN: GitHub is still computing it
    raise MergeRefused("GitHub could not tell whether the pull request is mergeable")


def _check_not_behind(cfg: Config, number: int, sleep: Callable[[float], None]) -> None:
    """Look once more after CI: another pull request may have been merged meanwhile.

    Only BEHIND refuses here. An UNKNOWN or unreadable state is asked for again (a failing
    view only a few times); when it stays so, the check passes (GitHub's branch protection
    still guards the merge itself).
    """
    failures = 0
    for _attempt in range(MERGEABLE_ATTEMPTS):
        try:
            _state, status = _view_mergeable(cfg, number)
        except MergeRefused:
            failures += 1
            if failures >= VIEW_FAILURES:
                return
            status = "UNKNOWN"
        if status == "BEHIND":
            raise MergeRefused(BEHIND_REASON)
        if status != "UNKNOWN":
            return
        sleep(MERGEABLE_POLL)


def _ci_expected(cfg: Config, base: str) -> bool:
    """Whether the default branch has a workflow that runs for pull requests.

    Decided from the default branch, never from the pull request: a pull request must not be
    able to switch off the wait for its own CI.
    """
    listed = solo_publish.git(
        cfg.root,
        "ls-tree",
        "--name-only",
        "-z",
        base,
        ".github/workflows/",
        check=False,
    )  # -z: names are not quoted, so an unusual one cannot hide a workflow
    for line in listed.stdout.decode("utf-8", errors="surrogateescape").split("\0"):
        if not line.endswith((".yml", ".yaml")):
            continue
        shown = solo_publish.git(cfg.root, "show", f"{base}:{line}", check=False)
        if PULL_REQUEST_RE.search(shown.stdout.decode(errors="replace")):
            return True
    return False


def _owner_config(cfg: Config, overrides: dict[str, int]) -> Config:
    """The config of the default branch of origin, with the run's  overrides.

    The checks of a merge come from there and never from the working tree: the branch of the
    item is checked out, so a pull request could otherwise weaken its own checks.
    """
    path = CONFIG_PATH.as_posix()
    try:
        base = f"origin/{solo_publish.default_branch(cfg.root)}"
        shown = solo_publish.git(cfg.root, "show", f"{base}:{path}")
        text = shown.stdout.decode("utf-8")
        owner = load_config_text(cfg.root, text)
    except (SoloError, UnicodeDecodeError) as exc:
        raise MergeRefused(f"cannot read {path} of the default branch: {exc}") from exc
    return with_loop_overrides(owner, overrides)


# The lists live in solo_publish, which refuses the same paths in `publish --include`.
CI_PATH_PREFIXES = solo_publish.CI_PATH_PREFIXES


# A pull request must not change the settings of solo itself or of Claude Code (its hooks run
# on the owner's machine after the merge): a person reviews and merges such a change.
OWNER_PATHS = solo_publish.OWNER_PATHS


def _shown(paths: list[str]) -> str:
    """The first three paths, printable even when a name is not valid UTF-8."""
    return ", ".join(p.encode("utf-8", "backslashreplace").decode() for p in paths[:3])


def _check_workflows_untouched(cfg: Config, base: str, sha: str) -> None:
    # -z (no quoting of unusual names) and --no-renames (a moved-away workflow shows up under
    # its old name too) so that no change to those paths can hide from the check.
    # --ignore-submodules=none: `ignore = all` in .gitmodules would drop a gitlink from the list.
    diff = solo_publish.git(
        cfg.root,
        "diff",
        "--name-only",
        "-z",
        "--no-renames",
        "--ignore-submodules=none",
        f"{base}...{sha}",
    )
    paths = diff.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    owned = [p for p in paths if solo_publish.matches_protected(p, OWNER_PATHS)]
    if owned:
        raise MergeRefused(
            f"the pull request changes the config or .claude/ ({_shown(owned)}); "
            "a person has to review and merge that"
        )
    # The owner's list of files that define what the checks run (Taskfile.yml, ...).
    listed = tuple(cfg.protected_paths)
    guarded = (
        [p for p in paths if solo_publish.matches_protected(p, listed)]
        if listed
        else []  # unset: nothing changes
    )
    if guarded:
        raise MergeRefused(
            f"the pull request changes a protected path ({_shown(guarded)}); "
            "a person has to review and merge that"
        )
    touched = [p for p in paths if solo_publish.matches_protected(p, CI_PATH_PREFIXES)]
    if touched and not cfg.loop.get("allow_workflow_changes"):
        raise MergeRefused(
            f"the pull request changes CI workflows ({_shown(touched)}); "
            "a person has to review that (or set loop.allow_workflow_changes)"
        )


def _read_checks(cfg: Config, number: int, required: bool = False) -> list[dict]:
    """The checks of the pull request; with `required`, only those branch protection requires."""
    args = ["pr", "checks", str(number)]
    if required:
        args.append("--required")
    res = _gh(cfg, *args, "--json", "name,bucket")
    text = res.stdout.strip()
    if text:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, list):
            return data
    # "no checks reported" or "no required checks reported"
    if "checks reported" in res.stderr:
        return []
    raise MergeRefused(f"cannot read the CI status: {_first_line(res)}")


def _wait_for_ci(
    cfg: Config,
    number: int,
    sleep: Callable[[float], None],
    now: Callable[[], float],
    required: bool = False,
) -> None:
    start = now()
    appear_deadline = start + int(cfg.loop["ci_appear_timeout"])
    finish_deadline = start + int(cfg.loop["ci_timeout"])
    seen: set[str] = set()
    settled = False
    while True:
        checks = _read_checks(cfg, number, required)
        if not checks:
            if now() >= appear_deadline:
                raise MergeRefused("CI did not start (no check was registered in time)")
            sleep(CI_POLL)
            continue
        names = {c["name"] for c in checks}
        failed = [c["name"] for c in checks if c["bucket"] in ("fail", "cancel")]
        if failed:
            raise MergeRefused(f"CI failed: {', '.join(sorted(failed))}")
        pending = [c for c in checks if c["bucket"] == "pending"]
        if pending:
            settled = False
        elif settled and names == seen:
            return
        elif not settled:
            settled = True
            seen = names
            sleep(CI_SETTLE)  # a second workflow may still register
            continue
        else:  # new checks showed up while settling and they are done: look once more
            seen = names
            sleep(CI_SETTLE)
            continue
        if now() >= finish_deadline:
            raise MergeRefused("CI did not finish in time")
        sleep(CI_POLL)


def _check_ci(
    cfg: Config,
    base: str,
    number: int,
    sleep: Callable[[float], None],
    now: Callable[[], float],
) -> None:
    """Wait for CI as `loop.require_ci` says.

    `never`: do not wait. Otherwise, when the pull request has required checks (branch
    protection), only those are waited for, so a failing optional check does not refuse the
    merge. Without required checks, `always` waits for all checks, and `auto` does so only when
    a workflow of the default branch runs on `pull_request` (the older rule, kept as a fallback).
    """
    mode = cfg.loop["require_ci"]
    if mode == "never":
        return
    if _read_checks(cfg, number, required=True):
        _wait_for_ci(cfg, number, sleep, now, required=True)
    elif mode == "always" or _ci_expected(cfg, base):
        _wait_for_ci(cfg, number, sleep, now)


def merge(
    cfg: Config,
    item_id: str,
    run_id: str | None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    check_only: bool = False,
) -> str:
    """Merge the pull request of `item_id` if every condition holds; return its URL.

    A refusal is also written to the run record, so that `loop fail` can use it as the reason
    without the text passing through the AI (and through a shell).
    With `check_only` nothing is merged; success is recorded only when `run_id` is given.
    With `run_id`, the record must be readable, and a real merge is refused when the record
    or the config of origin's default branch hands pull requests over to a person, or when the
    record has no `skip` or `reviewed` entry for the item. The `merge="never"` of the config is
    lifted only for a run with `merge=auto` when origin's config allows the override.
    """
    overrides: dict[str, int] = {}
    merge_override: str | None = None
    try:
        try:
            run = solo_loop.load_run(cfg, run_id)
            overrides = run.overrides
            merge_override = run.merge_override
            cfg = solo_loop.effective_config(cfg, run)
        except SoloError as exc:
            if run_id is not None:
                raise MergeRefused(f"cannot use the loop run: {exc}") from exc
            # merge used outside a loop run
        else:
            if run_id is not None and not check_only and run.merge_mode != "merge":
                raise MergeRefused(
                    "this loop run hands pull requests over; a person has to merge it"
                )
            if run_id is not None and not check_only and merge_override == "never":
                raise MergeRefused(
                    "this loop run was started with merge=never; a person has to merge it"
                )
            # A forgotten record must end up here, never in a merge of an unreviewed change.
            if (
                run_id is not None
                and not check_only
                and run.reviews.get(item_id) not in solo_loop.REVIEW_STATES
            ):
                raise MergeRefused(
                    f"this loop run has no review record for {item_id} (no `skip` of "
                    "`review-signals` and no recorded review); a person has to merge it. "
                    "If the review was done, the `solo` plugin may be older than deskil: "
                    "update it"
                )
        return _merge(
            cfg, item_id, run_id, sleep, now, overrides, merge_override, check_only
        )
    except MergeRefused as exc:
        try:
            run = solo_loop.load_run(cfg, run_id)
        except SoloError:
            run = None  # merge used outside a loop run
        if run is not None:
            try:
                with solo_loop.updating(cfg, run.id) as fresh:
                    fresh.refusals[item_id] = solo_loop.safe_reason(cfg, str(exc))
            except OSError as lock_error:  # the refusal itself must still be reported
                _warn_record(lock_error)
        raise


def _merge(
    cfg: Config,
    item_id: str,
    run_id: str | None,
    sleep: Callable[[float], None],
    now: Callable[[], float],
    overrides: dict[str, int],
    merge_override: str | None,
    check_only: bool,
) -> str:
    pr = _find_pr(cfg, item_id)
    branch = pr["headRefName"]
    try:
        solo_publish.git(cfg.root, "fetch", "origin")
        cfg = _owner_config(cfg, overrides)
        sha = (
            solo_publish.git(cfg.root, "rev-parse", f"origin/{branch}")
            .stdout.decode()
            .strip()
        )
        wt = solo_publish.prepare_worktree(cfg, sha, f"merge-{int(now())}")
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    try:
        # A run does not merge what the owner's config leaves to a person, unless the run has
        # `merge=auto` and that config (never the run record) allows the override.
        allowed = (
            merge_override == "auto" and cfg.loop.get("allow_merge_override") is True
        )
        if (
            run_id is not None
            and not check_only
            and cfg.loop.get("merge") == "never"
            and not allowed
        ):
            why = (
                " (this run's merge=auto is not permitted: the config there does not set "
                "loop.allow_merge_override = true)"
                if merge_override == "auto"
                else ""
            )
            raise MergeRefused(
                'the config of the default branch sets loop.merge = "never", which '
                f"hands pull requests over{why}; a person has to merge it"
            )
        # The URL and CI belong to the pull request, the local checks to origin's branch.
        if pr.get("headRefOid") != sha:
            raise MergeRefused(
                "the head of the pull request is not the commit of origin's branch; "
                "check it again"
            )
        base = f"origin/{solo_publish.default_branch(cfg.root)}"
        _check_workflows_untouched(cfg, base, sha)
        _check_item(cfg, wt, item_id)
        _combine_with_base(cfg, wt, base, sha)
        modules = _default_modules(cfg, item_id)
        # after the merge with base: git must not meet these files while it merges
        try:
            solo_branch.copy_included(cfg, wt)
        except SoloError as exc:
            raise MergeRefused(str(exc)) from exc
        _check_mergeable(cfg, int(pr["number"]), sleep)
        _check_ci_and_commands(cfg, wt, base, int(pr["number"]), modules, sleep, now)
    finally:
        solo_publish.cleanup(cfg, wt)
    _check_not_behind(cfg, int(pr["number"]), sleep)
    _check_base_unchanged(cfg, int(pr["number"]))
    url = str(pr["url"])
    if check_only:
        _check_head_unchanged(cfg, branch, sha)
        # Without a run id this is a check by hand: it must not count in the latest run.
        if run_id is not None:
            _record_success(cfg, item_id, run_id, handed_over_url=url)
        return url
    method = str(cfg.loop.get("merge_method", "squash"))
    res = _gh(
        cfg,
        "pr",
        "merge",
        str(pr["number"]),
        f"--{method}",
        "--delete-branch",
        "--match-head-commit",
        sha,
    )
    if res.returncode != 0:
        raise MergeRefused(f"the merge was not accepted: {_first_line(res)}")
    _record_success(cfg, item_id, run_id)
    return url


def _check_head_unchanged(cfg: Config, branch: str, sha: str) -> None:
    """Refuse when origin's branch is no longer the commit that was checked.

    A merge is protected by `--match-head-commit`; a check without a merge needs this look.
    """
    ref = f"refs/heads/{branch}"
    try:
        listed = solo_publish.git(cfg.root, "ls-remote", "origin", ref)
    except SoloError as exc:
        raise MergeRefused(str(exc)) from exc
    # The pattern matches the tail of a ref name: take only the ref of exactly this name.
    lines = listed.stdout.decode(errors="surrogateescape").splitlines()
    if f"{sha}\t{ref}" not in lines:
        raise MergeRefused(
            "the pull request's branch changed while it was checked; check it again"
        )


def _warn_record(error: OSError) -> None:
    sys.stderr.write(f"solo: warning: could not update the run record: {error}\n")


def _record_success(
    cfg: Config, item_id: str, run_id: str | None, handed_over_url: str | None = None
) -> None:
    """Count the item as processed: handed over when a URL is given, else merged."""
    try:
        run_id = solo_loop.load_run(cfg, run_id).id
    except SoloError:
        return  # merge used outside a loop run
    try:
        with solo_loop.updating(cfg, run_id) as run:
            # A check can be repeated on the still open pull request: count the item once.
            repeated = False
            if handed_over_url is None:
                run.merged.append(item_id)
            else:
                others = [h for h in run.handed_over if h["id"] != item_id]
                repeated = len(others) != len(run.handed_over)
                run.handed_over = [*others, {"id": item_id, "url": handed_over_url}]
            if not repeated:
                run.processed += 1
            run.consecutive_failures = 0
    except OSError as error:  # the merge happened: never report it as a failure
        _warn_record(error)
