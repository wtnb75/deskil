"""`[loop] parallel`: waves of items, the locks that protect parallel work, stale bases."""

import datetime
import errno
import json
import subprocess
import sys
import threading
from pathlib import Path

import atomic
import pytest
import solo
import solo_config as sc
import solo_items
import solo_loop as sl
import solo_merge
import solo_publish
from atomic import file_lock
from solo_helpers import git, item_text, make_repo, push_to_main

NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)
ENGINE = Path(__file__).resolve().parents[1] / "shared" / "flow"

MODULES = """\
[modules.a]
path = "a"
[modules.a2]
path = "a/sub"
[modules.b]
path = "b"
[modules.c]
path = "c"
[modules.all]
path = "."
"""


def config(parallel: int = 3, more: str = "") -> str:
    return f"[loop]\nparallel = {parallel}\n{more}\n{MODULES}"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))


def ready(modules=None, parallel=None, priority="P2") -> str:
    text = item_text(status="ready", priority=priority, modules=modules)
    if parallel is None:
        return text
    head, _, tail = text.partition("\n")
    return f"{head}\nparallel = {str(parallel).lower()}\n{tail}"


def project(tmp_path, items: dict[str, str], cfg_text: str, monkeypatch, prs=()):
    """A repository whose origin holds exactly these ready items."""
    repo = make_repo(tmp_path, config=cfg_text)
    files = {f"docs/backlog/{i}.md": text for i, text in items.items()}
    push_to_main(repo, files)
    git(repo.work, "merge", "-q", "--ff-only", "origin/main")
    monkeypatch.setattr(sl, "open_impl_prs", lambda cfg: list(prs))
    return repo


def wave(repo) -> list[str]:
    cfg = sc.load_config(repo.work)
    run = sl.start_run(cfg, NOW)
    ids, message = sl.next_wave(cfg, run, NOW.timestamp())
    assert ids, message
    assert sl.load_run(cfg, run.id).tried == ids
    return ids


# --- config and items ---


def test_parallel_defaults_to_1_and_has_a_range(tmp_path):
    repo = make_repo(tmp_path)
    assert sc.load_config(repo.work).loop["parallel"] == 1
    assert sc.parse_loop_overrides(["parallel=4"]) == {"parallel": 4}
    for bad in ("parallel=0", "parallel=101"):
        with pytest.raises(sc.SoloError):
            sc.parse_loop_overrides([bad])
    assert (
        sc.config_schema()["properties"]["loop"]["properties"]["parallel"]["maximum"]
        == 100
    )


def test_set_parallel_writes_a_boolean_and_lint_checks_it(
    tmp_path, monkeypatch, capsys
):
    repo = make_repo(tmp_path)
    monkeypatch.chdir(repo.work)
    path = repo.work / "docs/backlog/B-001.md"
    assert solo.main(["set", "B-001", "parallel", "true"]) == 0
    assert "parallel = true\n" in path.read_text(encoding="utf-8")
    assert solo.main(["set", "B-001", "parallel", "yes"]) == 1
    path.write_text(
        path.read_text(encoding="utf-8").replace("parallel = true", 'parallel = "x"'),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert solo.main(["lint"]) == 1
    assert "parallel must be true or false" in capsys.readouterr().out


# --- the wave ---


def test_a_wave_holds_only_parallel_items_of_disjoint_modules(tmp_path, monkeypatch):
    items = {
        "B-010": ready(["a"], True),
        "B-011": ready(["a2"], True),  # nested in a
        "B-012": ready(["b"]),  # not marked
        "B-013": ready(None, True),  # no modules
        "B-014": ready(["all"], True),  # "." holds everything
        "B-015": ready(["c"], True),
    }
    repo = project(tmp_path, items, config(5), monkeypatch)
    assert wave(repo) == ["B-010", "B-015"]


@pytest.mark.parametrize("head", [ready(["a"]), ready(None, True)])
def test_an_item_that_runs_alone_makes_its_own_wave(tmp_path, monkeypatch, head):
    items = {"B-010": head, "B-011": ready(["b"], True)}
    repo = project(tmp_path, items, config(), monkeypatch)
    assert wave(repo) == ["B-010"]


@pytest.mark.parametrize(
    "parallel, more, size",
    [(1, "", 1), (2, "", 2), (3, "max_items = 2", 2), (3, "max_open_prs = 2", 1)],
)
def test_the_size_of_a_wave_is_limited(tmp_path, monkeypatch, parallel, more, size):
    items = {f"B-01{n}": ready([m], True) for n, m in enumerate("abc")}
    # one open pull request of an item that is not a candidate
    prs = [{"item": "B-099", "number": 1}] if "max_open_prs" in more else []
    repo = project(tmp_path, items, config(parallel, more), monkeypatch, prs)
    assert len(wave(repo)) == size


def test_a_wave_avoids_the_modules_of_open_pull_requests(tmp_path, monkeypatch):
    items = {
        "B-010": ready(["b"], True),
        "B-011": ready(["a2"], True),
        "B-012": ready(["c"], True),
        "B-020": ready(["a"]),
    }
    prs = [{"item": "B-020", "number": 1}]
    repo = project(tmp_path, items, config(), monkeypatch, prs)
    # B-011 is nested in the module of the open pull request: it may not join the wave
    assert wave(repo) == ["B-010", "B-012"]


def test_cli_next_prints_one_line_per_item(tmp_path, monkeypatch, capsys):
    items = {"B-010": ready(["a"], True), "B-011": ready(["b"], True)}
    repo = project(tmp_path, items, config(), monkeypatch)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 0
    run = capsys.readouterr().out.split()[1]
    assert solo.main(["loop", "next", "--run", run]) == 0
    assert capsys.readouterr().out == "next B-010\nnext B-011\n"


def test_report_lists_items_without_a_recorded_result(tmp_path):
    cfg = sc.load_config(make_repo(tmp_path).work)
    run = sl.LoopRun(
        id="r1",
        started="x",
        tried=["B-010", "B-011", "B-012"],
        merged=["B-010"],
        failed=[{"id": "B-011", "reason": "r"}],
    )
    assert "(or still running): B-012" in sl.report(cfg, run)


# --- the locks ---


def child(code: str, cwd: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import sys\nsys.path.insert(0, {str(ENGINE)!r})\n{code}",
        ],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_processes_that_note_at_the_same_time_lose_nothing(tmp_path):
    repo = make_repo(tmp_path)
    cfg = sc.load_config(repo.work)
    run = sl.start_run(cfg, NOW)
    code = (
        "import solo_config as sc, solo_loop as sl\n"
        "cfg = sc.load_config(sc.find_root(__import__('pathlib').Path.cwd()))\n"
        f"for n in range(20): sl.add_note(cfg, 'B-001', 'limit', str(n), {run.id!r})\n"
    )
    procs = [child(code, repo.work) for _ in range(4)]
    for proc in procs:
        assert proc.wait(60) == 0, proc.stderr.read()
    assert len(sl.load_run(cfg, run.id).notes) == 80


@pytest.mark.parametrize("command", ["fetch", "push"])
def test_fetch_and_push_wait_for_each_other(tmp_path, command):
    repo = make_repo(tmp_path)
    code = (
        "from pathlib import Path\nimport solo_publish\n"
        f"solo_publish.git(Path.cwd(), {command!r}, 'origin', 'HEAD')\n"
        "print('done')\n"
    )
    with file_lock(repo.work / ".git/solo/git-remote.lock", 1):
        proc = child(code, repo.work)
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(1.5)
    assert proc.wait(60) == 0, proc.stderr.read()


def test_a_lock_that_is_never_released_is_an_error(tmp_path):
    path = tmp_path / "x.lock"
    errors = []

    def take():
        try:
            with file_lock(path, 0.2):
                pass
        except OSError as exc:
            errors.append(str(exc))

    with file_lock(path, 1):
        thread = threading.Thread(target=take)
        thread.start()
        thread.join(10)
    assert errors and "x.lock" in errors[0]


# --- merge on a stale base ---


def test_stale_base_is_tested_together_with_the_default_branch(tmp_path):
    repo = make_repo(tmp_path)
    work = repo.work
    cfg = sc.load_config(work)
    git(work, "switch", "-qc", "solo/B-012")
    (work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(work, "commit", "-qam", "branch")
    sha = git(work, "rev-parse", "HEAD").strip()
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    wt = tmp_path / "wt"
    git(work, "worktree", "add", "-q", "--detach", str(wt), sha)
    solo_merge._combine_with_base(cfg, wt, "origin/main", sha)
    assert (wt / "src/new.py").is_file()
    assert (wt / "src/x.py").read_text(encoding="utf-8") == "x = 2\n"
    assert git(work, "rev-parse", "HEAD").strip() == sha  # nothing was committed


def test_stale_base_that_conflicts_is_refused(tmp_path):
    repo = make_repo(tmp_path)
    work = repo.work
    cfg = sc.load_config(work)
    git(work, "switch", "-qc", "solo/B-012")
    (work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(work, "commit", "-qam", "branch")
    sha = git(work, "rev-parse", "HEAD").strip()
    push_to_main(repo, {"src/x.py": "x = 3\n"})
    wt = tmp_path / "wt"
    git(work, "worktree", "add", "-q", "--detach", str(wt), sha)
    with pytest.raises(solo_merge.MergeRefused, match="conflicts"):
        solo_merge._combine_with_base(cfg, wt, "origin/main", sha)


def test_items_without_parallel_are_read_as_alone():
    item = solo_items.parse_item(Path("B-001.md"), ready(["a"]))
    assert item.parallel is False
    assert json.dumps(item.parallel) == "false"


# --- review findings ---


def test_the_first_item_may_not_be_nested_in_an_open_pull_request(
    tmp_path, monkeypatch
):
    items = {
        "B-010": ready(["a2"], True, "P1"),
        "B-011": ready(["b"], True),
        "B-020": ready(["a"]),
    }
    prs = [{"item": "B-020", "number": 1}]
    repo = project(tmp_path, items, config(), monkeypatch, prs)
    assert wave(repo) == ["B-011"]


def test_next_item_takes_only_the_item_it_returns(tmp_path, monkeypatch):
    items = {"B-010": ready(["a"], True), "B-011": ready(["b"], True)}
    repo = project(tmp_path, items, config(), monkeypatch)
    cfg = sc.load_config(repo.work)
    run = sl.start_run(cfg, NOW)
    assert sl.next_item(cfg, run, NOW.timestamp()) == ("B-010", "")
    assert run.tried == ["B-010"]


def test_a_merge_is_still_a_success_when_the_record_stays_locked(
    tmp_path, monkeypatch, capsys
):
    cfg = sc.load_config(make_repo(tmp_path).work)
    run = sl.start_run(cfg, NOW)
    monkeypatch.setattr(sl, "RECORD_LOCK_TIMEOUT", 0.1)
    with sl.record_lock(cfg, run.id):
        solo_merge._record_success(cfg, "B-001", run.id)
    assert "could not update the run record" in capsys.readouterr().err


def test_an_unchecked_fetch_does_not_raise_when_the_lock_stays_taken(
    tmp_path, monkeypatch
):
    repo = make_repo(tmp_path)
    monkeypatch.setattr(solo_publish, "REMOTE_LOCK_TIMEOUT", 0.1)
    with file_lock(repo.work / ".git/solo/git-remote.lock", 1):
        res = solo_publish.git(repo.work, "fetch", "origin", check=False)
        assert res.returncode != 0 and b"git-remote.lock" in res.stderr
        with pytest.raises(sc.SoloError, match="git-remote.lock"):
            solo_publish.git(repo.work, "fetch", "origin")


def test_a_lock_that_cannot_be_taken_at_all_fails_at_once(tmp_path, monkeypatch):
    def no_flock(fd, flags):
        raise OSError(errno.ENOLCK, "no locks available")

    monkeypatch.setattr(atomic.fcntl, "flock", no_flock)
    with (
        pytest.raises(OSError, match="no locks available"),
        file_lock(tmp_path / "x.lock", 60),
    ):
        pass


def test_a_recorded_refusal_carries_no_local_path(tmp_path, monkeypatch):
    cfg = sc.load_config(make_repo(tmp_path).work)
    run = sl.start_run(cfg, NOW)
    sl.record_review(cfg, "B-001", "reviewed", run.id)

    def refuse(*args):
        raise solo_merge.MergeRefused(f"cannot write {cfg.root}/x")

    monkeypatch.setattr(solo_merge, "_merge", refuse)
    with pytest.raises(solo_merge.MergeRefused):
        solo_merge.merge(cfg, "B-001", run.id)
    assert sl.load_run(cfg, run.id).refusals == {"B-001": "refused: cannot write x"}


def test_a_lock_timeout_names_the_file_only(tmp_path):
    path = tmp_path / "x.lock"
    with (
        file_lock(path, 1),
        pytest.raises(TimeoutError) as info,
        file_lock(path, 0.1),
    ):
        pass
    assert "x.lock" in str(info.value) and str(tmp_path) not in str(info.value)


def test_solo_branch_in_a_linked_worktree_waits_for_the_shared_lock(tmp_path):
    repo = make_repo(tmp_path)
    wt = tmp_path / "linked"
    git(repo.work, "worktree", "add", "-q", "--detach", str(wt))
    code = "import solo\nraise SystemExit(solo.main(['branch', 'B-001']))\n"
    with file_lock(repo.work / ".git/solo/git-remote.lock", 1):
        proc = child(code, wt)
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(1.5)
    assert proc.wait(60) == 0, proc.stderr.read()
    assert git(wt, "branch", "--show-current").strip() == "solo/B-001"


def test_one_failed_item_of_a_wave_does_not_lose_the_others(
    tmp_path, monkeypatch, capsys
):
    items = {"B-010": ready(["a"], True), "B-011": ready(["b"], True)}
    repo = project(tmp_path, items, config(), monkeypatch)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start"]) == 0
    run_id = capsys.readouterr().out.split()[1]
    assert solo.main(["loop", "next", "--run", run_id]) == 0
    cfg = sc.load_config(repo.work)
    solo_merge._record_success(cfg, "B-010", run_id)
    reason = repo.work / ".solo/cache/fail-reason.txt"
    reason.parent.mkdir(parents=True, exist_ok=True)
    reason.write_text("broke\n", encoding="utf-8")
    fail = ["loop", "fail", "B-011", "--run", run_id, "--reason-file", str(reason)]
    assert solo.main(fail) == 0
    run = sl.load_run(cfg, run_id)
    assert run.merged == ["B-010"] and [f["id"] for f in run.failed] == ["B-011"]
    assert run.processed == 2 and run.consecutive_failures == 1
    assert "no result recorded" not in sl.report(cfg, run)


def test_items_already_processed_shrink_the_wave(tmp_path, monkeypatch):
    items = {f"B-01{n}": ready([m], True) for n, m in enumerate("abc")}
    repo = project(tmp_path, items, config(3, "max_items = 3"), monkeypatch)
    cfg = sc.load_config(repo.work)
    run = sl.start_run(cfg, NOW)
    run.processed = 2
    ids, message = sl.next_wave(cfg, run, NOW.timestamp())
    assert ids == ["B-010"], message


def test_a_config_value_out_of_range_is_refused_and_an_override_is_used(
    tmp_path, monkeypatch, capsys
):
    with pytest.raises(sc.SoloError, match="parallel must be between"):
        make_repo(tmp_path, config="[loop]\nparallel = 0\n")  # it loads the config
    (tmp_path / "two").mkdir()
    items = {"B-010": ready(["a"], True), "B-011": ready(["b"], True)}
    repo = project(tmp_path / "two", items, config(1), monkeypatch)
    monkeypatch.chdir(repo.work)
    assert solo.main(["loop", "start", "parallel=2"]) == 0
    run_id = capsys.readouterr().out.split()[1]
    assert solo.main(["loop", "next", "--run", run_id]) == 0
    assert capsys.readouterr().out == "next B-010\nnext B-011\n"


def test_the_loop_skill_lists_every_key_that_can_be_overridden():
    skill = ENGINE.parents[1] / "plugins/solo/skills/loop/SKILL.md"
    text = skill.read_text(encoding="utf-8")
    listed = text.split("The keys that can be overridden are", 1)[1].split("\n", 1)[0]
    for key in sc.LOOP_INT_RANGES:
        assert f"`{key}`" in listed, key
