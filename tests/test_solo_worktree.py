"""`solo -C <dir>` and the item worktrees of the loop (`solo loop worktree add|remove`)."""

import datetime
import shutil
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_doctor
import solo_loop as sl
from solo_helpers import git, item_text, make_repo, push_to_main

NOW = datetime.datetime(2026, 12, 13, 9, 0, 0)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("SOLO_STATE_DIR", raising=False)
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)
    monkeypatch.setenv("SOLO_CACHE_DIR", str(tmp_path / "cache"))
    made = make_repo(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    monkeypatch.chdir(made.work)
    return made


def start(repo) -> str:
    return sl.start_run(sc.load_config(repo.work), NOW).id


def add(repo, capsys, run: str, item: str = "B-001") -> Path:
    capsys.readouterr()
    assert solo.main(["loop", "worktree", "add", item, "--run", run]) == 0
    return Path(capsys.readouterr().out.strip().removeprefix("worktree: "))


def remove(run: str, item: str = "B-001") -> int:
    return solo.main(["loop", "worktree", "remove", item, "--run", run])


def snapshot(root: Path) -> tuple[str, str, str]:
    return (
        git(root, "rev-parse", "HEAD"),
        git(root, "branch", "--show-current"),
        git(root, "status", "--porcelain"),
    )


# --- add ---


def test_add_makes_a_detached_worktree_of_origins_default_branch(repo, capsys):
    run = start(repo)
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    wt = add(repo, capsys, run)
    assert wt == repo.work.resolve() / ".solo/cache/loop" / run / "B-001"
    assert git(wt, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")
    assert git(wt, "branch", "--show-current").strip() == ""


def test_add_fails_and_leaves_nothing_without_a_config(repo, capsys):
    run = start(repo)
    git(repo.seed, "rm", "-q", ".solo/config.toml")
    git(repo.seed, "commit", "-qm", "drop config")
    git(repo.seed, "push", "-q", "origin", "main")
    assert solo.main(["loop", "worktree", "add", "B-001", "--run", run]) == 1
    assert ".solo/config.toml" in capsys.readouterr().err
    assert not (repo.work / ".solo/cache/loop" / run / "B-001").exists()
    assert "B-001" not in git(repo.work, "worktree", "list")


@pytest.mark.parametrize(
    "item, run", [("../x", None), ("B-001", "../x"), ("B-001", "nope")]
)
def test_add_rejects_a_bad_item_or_run(repo, item, run):
    run = run or start(repo)
    assert solo.main(["loop", "worktree", "add", item, "--run", run]) == 1
    assert git(repo.work, "worktree", "list").count("\n") == 1


def test_add_refuses_a_symlinked_parent(repo, tmp_path):
    run = start(repo)
    (tmp_path / "out").mkdir()
    (repo.work / ".solo/cache").mkdir(parents=True, exist_ok=True)
    (repo.work / ".solo/cache/loop").symlink_to(tmp_path / "out")
    assert solo.main(["loop", "worktree", "add", "B-001", "--run", run]) == 1
    assert list((tmp_path / "out").iterdir()) == []


# --- solo -C ---


def test_dash_c_works_on_the_worktree_and_leaves_the_checkout_alone(
    repo, capsys, monkeypatch
):
    run = start(repo)
    wt = add(repo, capsys, run)
    before = snapshot(repo.work)
    where = ["-C", str(wt)]
    assert solo.main([*where, "branch", "B-001"]) == 0
    (wt / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    capsys.readouterr()
    assert solo.main([*where, "diff"]) == 0
    assert "+x = 2" in capsys.readouterr().out
    cache = wt / ".solo/cache"
    cache.mkdir(parents=True)
    (cache / "m.txt").write_text("change x\n", encoding="utf-8")
    assert solo.main([*where, "commit", "--message-file", ".solo/cache/m.txt"]) == 0
    assert solo.main([*where, "push"]) == 0
    assert git(repo.origin, "log", "-1", "--format=%s", "solo/B-001") == "change x\n"

    seen = []

    def fake_gh(root, *args):
        seen.append(Path(root))
        return type("R", (), {"returncode": 0, "stdout": "http://pr/1\n", "stderr": ""})

    monkeypatch.setattr("solo_proc.run_gh", fake_gh)
    (cache / "t.txt").write_text("title\n", encoding="utf-8")
    (cache / "b.txt").write_text("body\n", encoding="utf-8")
    args = ["pr", "B-001", "--title-file", ".solo/cache/t.txt"]
    assert solo.main([*where, *args, "--body-file", ".solo/cache/b.txt"]) == 0
    assert seen == [wt]
    assert snapshot(repo.work) == before
    assert Path.cwd() == repo.work.resolve()


def test_dash_c_runs_the_configured_command_in_the_worktree(repo, capsys):
    push_to_main(repo, {".solo/config.toml": '[commands]\ntest = "touch ran"\n'})
    git(repo.work, "merge", "-q", "--ff-only", "origin/main")
    wt = add(repo, capsys, start(repo))
    assert solo.main(["-C", str(wt), "run", "test"]) == 0
    assert (wt / "ran").is_file() and not (repo.work / "ran").exists()


def test_dash_c_with_a_missing_directory_changes_nothing(repo, capsys):
    before = snapshot(repo.work)
    assert solo.main(["-C", "nowhere", "branch", "B-001"]) == 1
    assert "nowhere" in capsys.readouterr().err
    assert snapshot(repo.work) == before
    assert "solo/B-001" not in git(repo.work, "branch", "--list")


# --- remove ---


def test_remove_deletes_the_worktree_and_keeps_the_branch(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0
    capsys.readouterr()
    assert remove(run) == 0
    assert capsys.readouterr().out.startswith("removed: ")
    assert not wt.exists()
    assert "solo/B-001" in git(repo.work, "branch", "--list")


def test_remove_twice_or_without_a_worktree_is_fine(repo, capsys):
    run = start(repo)
    assert remove(run) == 0
    assert capsys.readouterr().out.startswith("no worktree")


def test_remove_saves_uncommitted_work_as_a_wip_commit(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0
    hook = repo.work / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    (wt / "src/x.py").write_text("x = 3\n", encoding="utf-8")
    (wt / "untracked.txt").write_text("u\n", encoding="utf-8")
    (wt / ".flow").mkdir()
    (wt / ".flow/run.json").write_text("{}", encoding="utf-8")
    capsys.readouterr()
    assert remove(run) == 0
    assert capsys.readouterr().out.startswith("removed with a WIP commit")
    assert not wt.exists()
    files = git(repo.work, "show", "--name-only", "--format=%s", "solo/B-001")
    assert files.startswith("WIP: B-001")
    assert "src/x.py" in files and "untracked.txt" in files and ".flow" not in files
    assert git(repo.origin, "branch", "--list", "solo/*") == ""  # not pushed


def test_remove_keeps_the_worktree_when_no_branch_can_take_the_work(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    (wt / "src/x.py").write_text("x = 3\n", encoding="utf-8")
    assert remove(run) == 1
    assert wt.name in capsys.readouterr().err
    assert (wt / "src/x.py").read_text(encoding="utf-8") == "x = 3\n"


def test_remove_never_commits_through_a_broken_worktree(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    (wt / ".git").unlink()  # git would now walk up to the main checkout
    before = git(repo.work, "rev-parse", "HEAD")
    assert remove(run) == 1
    assert wt.exists() and git(repo.work, "rev-parse", "HEAD") == before


def test_remove_forgets_a_worktree_whose_directory_is_gone(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    shutil.rmtree(wt)
    assert remove(run) == 0
    assert "B-001" not in git(repo.work, "worktree", "list")


# --- finish ---


def origin_head(repo) -> str:
    return git(repo.seed, "rev-parse", "HEAD")


@pytest.mark.parametrize("state", ["main", "worktree-x", "detached"])
def test_finish_fast_forwards_a_clean_checkout(repo, state):
    if state == "detached":
        git(repo.work, "switch", "-q", "--detach")
    elif state != "main":
        git(repo.work, "switch", "-qc", state)
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    message = sl.finish(sc.load_config(repo.work))
    assert message.startswith("fast-forwarded to ")
    assert git(repo.work, "rev-parse", "HEAD") == origin_head(repo)


def test_finish_changes_nothing_when_it_cannot_fast_forward(repo):
    git(repo.work, "switch", "-qc", "worktree-x")
    (repo.work / "src/x.py").write_text("x = 9\n", encoding="utf-8")
    git(repo.work, "commit", "-qam", "local")
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    before = snapshot(repo.work)
    message = sl.finish(sc.load_config(repo.work))
    assert message.startswith("stayed on worktree-x: ")
    assert snapshot(repo.work) == before


def test_finish_leaves_a_dirty_default_branch_alone(repo):
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    (repo.work / "src/x.py").write_text("x = 9\n", encoding="utf-8")
    before = snapshot(repo.work)
    message = sl.finish(sc.load_config(repo.work))
    assert message.startswith("stayed on main: uncommitted")
    assert snapshot(repo.work) == before


# --- report ---


def test_report_counts_the_rejected_findings_of_origin(repo):
    run = sl.load_run(sc.load_config(repo.work), start(repo))
    push_to_main(
        repo,
        {
            "docs/backlog/rejected/B-001.md": "# B-001\n",
            "docs/backlog/rejected/B-003.md": "# B-003\n",
            "docs/backlog/B-005.md": item_text(),
        },
    )
    out = sl.report(sc.load_config(repo.work), run)
    assert "rejected findings: 2 (docs/backlog/rejected/" in out


# --- doctor ---


def test_doctor_warns_about_item_worktrees_and_keeps_them(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    problems, warnings = solo_doctor.check(platform="linux")
    assert problems == []
    assert any(str(wt) in w for w in warnings)
    assert wt.is_dir()


def test_doctor_outside_a_repository_has_no_worktree_warning(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert solo_doctor.check(platform="linux")[1] == []


# --- after the review ---


def test_remove_keeps_a_detached_worktree_with_commits(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    (wt / "src/x.py").write_text("x = 4\n", encoding="utf-8")
    git(wt, "commit", "-qam", "on no branch")
    assert remove(run) == 1
    assert "detached" in capsys.readouterr().err and wt.is_dir()


@pytest.mark.parametrize("command", ["add", "remove"])
def test_worktree_rejects_a_run_id_that_is_a_path(repo, tmp_path, command):
    run = start(repo)
    record = sl.state_dir(sc.load_config(repo.work)) / "loop" / f"{run}.json"
    shutil.copy(record, tmp_path / "elsewhere.json")
    argv = ["loop", "worktree", command, "B-001", "--run", str(tmp_path / "elsewhere")]
    assert solo.main(argv) == 1
    assert not (tmp_path / "elsewhere").exists()


def test_finish_fetches_even_when_the_checkout_is_dirty(repo):
    git(repo.seed, "commit", "-q", "--allow-empty", "-m", "later")
    git(repo.seed, "push", "-q", "origin", "main")
    (repo.work / "src/x.py").write_text("x = 9\n", encoding="utf-8")
    sl.finish(sc.load_config(repo.work))
    assert git(repo.work, "rev-parse", "origin/main") == origin_head(repo)


@pytest.mark.parametrize("directory", ["", "src", ".solo/cache/gone"])
def test_dash_c_takes_only_a_project_root(repo, capsys, directory):
    (repo.work / ".solo/cache/gone").mkdir(parents=True)
    assert solo.main(["-C", directory, "status"]) == 1
    assert capsys.readouterr().err.startswith("solo: ")


def test_dash_c_refuses_another_repository(repo, tmp_path, capsys):
    other = tmp_path / "other"
    (other / ".solo").mkdir(parents=True)
    (other / ".solo/config.toml").write_text(
        '[commands]\ntest = "touch ran"\n', encoding="utf-8"
    )
    git(other, "init", "-q")
    assert solo.main(["-C", str(other), "run", "test"]) == 1
    assert "same git repository" in capsys.readouterr().err
    assert not (other / "ran").exists()


def test_doctor_does_not_report_a_deleted_worktree(repo, capsys):
    wt = add(repo, capsys, start(repo))
    shutil.rmtree(wt)
    assert solo_doctor.check(platform="linux")[1] == []


def test_remove_messages_never_hold_the_absolute_path(repo, capsys):
    # the loop posts these lines to the pull request when the item fails
    run = start(repo)
    wt = add(repo, capsys, run)
    assert solo.main(["loop", "worktree", "add", "B-001", "--run", run]) == 1
    (wt / "src/x.py").write_text("x = 3\n", encoding="utf-8")
    assert remove(run) == 1
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0
    assert remove(run) == 0
    assert remove(run) == 0
    seen = capsys.readouterr()
    text = (seen.out + seen.err).replace(f"worktree: {wt}", "")
    assert str(repo.work.resolve()) not in text
    assert f".solo/cache/loop/{run}/B-001" in text


def test_remove_keeps_a_worktree_holding_a_nested_repository(repo, capsys):
    run = start(repo)
    wt = add(repo, capsys, run)
    assert solo.main(["-C", str(wt), "branch", "B-001"]) == 0
    nested = wt / "vendor"
    nested.mkdir()
    git(nested, "init", "-q")
    git(nested, "config", "user.name", "t")
    git(nested, "config", "user.email", "t@example.invalid")
    (nested / "f.txt").write_text("f\n", encoding="utf-8")
    git(nested, "add", "-A")
    git(nested, "commit", "-qm", "f")
    assert remove(run) == 1
    assert "nested repository" in capsys.readouterr().err
    assert (nested / "f.txt").is_file()


def test_fail_leaves_the_checkouts_path_out_of_the_reason(repo, monkeypatch):
    monkeypatch.setattr(sl, "open_impl_prs", lambda cfg: [])
    run = start(repo)
    cfg = sc.load_config(repo.work)
    reason = f"cannot read {cfg.root}/src/x.py"
    out = sl.fail_item(cfg, "B-001", reason, run, NOW)
    assert "failed: B-001: cannot read src/x.py" in out
