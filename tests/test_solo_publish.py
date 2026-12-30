"""`solo publish`: collecting changes, a temporary worktree, commit and push."""

import subprocess
import sys
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_publish as sp
from solo_helpers import ITEM, commit_on_origin, git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def squash_branch(repo, name="solo/B-009"):
    """Commit src/x.py on `name` and apply the same patch to origin/main."""
    git(repo.work, "switch", "-qc", name)
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "work")
    (repo.seed / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-qm", "squash")
    git(repo.seed, "push", "-q", "origin", "main")
    git(repo.work, "fetch", "-q", "origin")


def test_allowed_paths_default_and_include(repo):
    always = ["docs/backlog", ".solo/config.toml", "docs/attack-surface.md"]
    assert sp.allowed_paths(repo.cfg, []) == always
    assert sp.allowed_paths(repo.cfg, ["docs/attack-surface.md"]) == always
    assert sp.allowed_paths(repo.cfg, ["CLAUDE.md", "docs/BACKLOG.md"]) == [
        *always,
        "CLAUDE.md",
        "docs/BACKLOG.md",
    ]


@pytest.mark.parametrize(
    "bad", ["../x", "/abs/x", ".git/config", ".solo/cache/x", "a/../../x"]
)
def test_include_rejects_outside_root_git_and_cache(repo, bad):
    with pytest.raises(sc.SoloError, match="outside|not allowed"):
        sp.allowed_paths(repo.cfg, [bad])


@pytest.mark.parametrize(
    "bad",
    [
        ".github/workflows/ci.yml",
        ".github/workflows",
        ".github/actions/x/action.yml",
        ".github/actions",
        ".github",
        ".claude/settings.json",
        ".claude",
        ".Claude/x",
        ".GitHub/Workflows/x.yml",
        ".",
    ],
)
def test_include_rejects_ci_and_claude_paths(repo, bad):
    with pytest.raises(sc.SoloError, match="not allowed"):
        sp.allowed_paths(repo.cfg, [bad])


def test_include_allows_other_github_paths(repo):
    assert ".github/ISSUE_TEMPLATE/a.md" in sp.allowed_paths(
        repo.cfg, [".github/ISSUE_TEMPLATE/a.md"]
    )


def test_merge_check_uses_the_same_ci_list():
    import solo_merge

    assert solo_merge.CI_PATH_PREFIXES is sp.CI_PATH_PREFIXES
    assert sp.CLAUDE_PATH_PREFIX in solo_merge.OWNER_PATHS


def test_collect_changes_rejects_wildcard_into_protected_paths(repo):
    wf = repo.work / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "x.yml").write_text("name: x\n", encoding="utf-8")
    allowed = sp.allowed_paths(repo.cfg, [".github/*"])
    with pytest.raises(sc.SoloError, match="protected"):
        sp.collect_changes(repo.cfg, allowed)


def test_collect_changes_add_modify_delete(repo):
    w = repo.work
    (w / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    (w / "docs/backlog/B-001.md").write_text(ITEM + "more\n", encoding="utf-8")
    (w / "docs/backlog/B-003.md").unlink()
    allowed = sp.allowed_paths(repo.cfg, [])
    got = {(c.path, c.kind) for c in sp.collect_changes(repo.cfg, allowed)}
    assert got == {
        ("docs/backlog/B-002.md", "add"),
        ("docs/backlog/B-001.md", "modify"),
        ("docs/backlog/B-003.md", "delete"),
    }


def test_collect_ignores_paths_outside_allowed(repo):
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    assert sp.collect_changes(repo.cfg, sp.allowed_paths(repo.cfg, [])) == []


def test_default_branch(repo):
    assert sp.default_branch(repo.work) == "main"


def test_default_branch_unknown_raises(tmp_path):
    git(tmp_path, "init", "-b", "main")
    with pytest.raises(sc.SoloError, match="default branch"):
        sp.default_branch(tmp_path)


def push_to_main(repo, name: str, text: str) -> None:
    (repo.seed / "docs/backlog" / name).write_text(text, encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-m", "x")
    git(repo.seed, "push", "origin", "main")
    git(repo.work, "fetch", "origin")


def changes_for(repo):
    return sp.collect_changes(repo.cfg, sp.allowed_paths(repo.cfg, []))


def test_conflict_when_origin_added_the_same_path(repo):
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    push_to_main(repo, "B-002.md", ITEM + "other\n")
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == [
        "docs/backlog/B-002.md"
    ]


def test_conflict_when_origin_modified_the_same_file(repo):
    (repo.work / "docs/backlog/B-001.md").write_text(ITEM + "mine\n", encoding="utf-8")
    push_to_main(repo, "B-001.md", ITEM + "theirs\n")
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == [
        "docs/backlog/B-001.md"
    ]


def test_no_conflict_when_origin_differs_elsewhere(repo):
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    push_to_main(repo, "B-009.md", ITEM)
    assert sp.find_conflicts(repo.cfg, changes_for(repo), "origin/main") == []


def test_building_blocks_move_only_the_changes_and_leave_the_tree_alone(repo):
    w = repo.work
    git(w, "switch", "-c", "solo/B-009")
    (w / "src/x.py").write_text("x = 99\n", encoding="utf-8")  # unrelated work
    crlf = ITEM.replace("\n", "\r\n").encode()
    (w / "docs/backlog/B-002.md").write_bytes(crlf)
    (w / "docs/backlog/B-003.md").unlink()
    changes = changes_for(repo)
    wt = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000000")
    sp.apply_changes(repo.cfg, wt, changes)
    sp.commit_and_push(wt, "solo/backlog-20261212-000000", "solo: update backlog")
    sp.cleanup(repo.cfg, wt)

    tree = git(
        repo.origin, "ls-tree", "-r", "--name-only", "solo/backlog-20261212-000000"
    )
    assert "docs/backlog/B-002.md" in tree.split()
    assert "docs/backlog/B-003.md" not in tree.split()
    assert "src/x.py" in tree.split()
    shown = subprocess.run(
        ["git", "show", "solo/backlog-20261212-000000:docs/backlog/B-002.md"],
        cwd=repo.origin,
        capture_output=True,
        check=True,
    ).stdout
    assert shown == crlf
    assert (
        git(repo.origin, "show", "solo/backlog-20261212-000000:src/x.py") == "x = 1\n"
    )
    assert git(w, "branch", "--show-current").strip() == "solo/B-009"
    assert (w / "src/x.py").read_text(encoding="utf-8") == "x = 99\n"
    assert not wt.exists()


def test_stale_worktrees_are_removed_on_prepare(repo):
    old = repo.work / ".solo/cache/publish-20261212-000001"
    git(repo.work, "worktree", "add", "--detach", str(old), "origin/main")
    new = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000002")
    assert not old.exists() and new.exists()
    sp.cleanup(repo.cfg, new)
    assert not new.exists()
    assert "publish-" not in git(repo.work, "worktree", "list")


def test_worktree_in_use_survives_another_prepare(repo):
    held = sp.prepare_worktree(repo.cfg, "origin/main", "merge-1")
    other = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000002")
    assert held.exists() and other.exists()
    sp.cleanup(repo.cfg, held)
    sp.cleanup(repo.cfg, other)
    assert not held.exists() and not other.exists()


def test_same_stamp_does_not_take_over_a_worktree_in_use(repo):
    first = sp.prepare_worktree(repo.cfg, "origin/main", "merge-1")
    second = sp.prepare_worktree(repo.cfg, "origin/main", "merge-1")
    assert first != second
    assert first.exists() and second.exists()
    sp.cleanup(repo.cfg, first)
    sp.cleanup(repo.cfg, second)


HOLD = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import solo_config, solo_publish
cfg = solo_config.load_config(Path(sys.argv[2]))
print(solo_publish.prepare_worktree(cfg, "origin/main", "merge-1"), flush=True)
time.sleep(60)
"""


def test_worktree_of_another_process_is_removed_only_after_it_ends(repo):
    engine = str(Path(sp.__file__).parent)
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLD, engine, str(repo.work)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        held = Path(proc.stdout.readline().strip())
        assert held.is_dir()
        sp.cleanup(repo.cfg, sp.prepare_worktree(repo.cfg, "origin/main", "2"))
        assert held.is_dir()
    finally:
        proc.kill()
        proc.wait()
    sp.cleanup(repo.cfg, sp.prepare_worktree(repo.cfg, "origin/main", "3"))
    assert not held.exists()


def test_apply_refuses_a_symlink_source(repo, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret\n", encoding="utf-8")
    (repo.work / "docs/backlog/B-002.md").symlink_to(secret)
    wt = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000003")
    with pytest.raises(sc.SoloError, match="symlink"):
        sp.apply_changes(repo.cfg, wt, changes_for(repo))
    assert not (wt / "docs/backlog/B-002.md").exists()
    sp.cleanup(repo.cfg, wt)


def test_apply_refuses_to_write_through_a_symlinked_directory(repo, tmp_path):
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM, encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    wt = sp.prepare_worktree(repo.cfg, "origin/main", "20261212-000004")
    for f in (wt / "docs/backlog").iterdir():
        f.unlink()
    (wt / "docs/backlog").rmdir()
    (wt / "docs/backlog").symlink_to(outside)
    with pytest.raises(sc.SoloError, match="symlink"):
        sp.apply_changes(repo.cfg, wt, changes_for(repo))
    assert list(outside.iterdir()) == []
    sp.cleanup(repo.cfg, wt)


# --- publish end to end (a fake gh) ---


def origin_branches(repo) -> list[str]:
    out = git(repo.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return out.split()


def worktree_dirs(repo) -> list[str]:
    cache = repo.work / ".solo" / "cache"
    return [p.name for p in cache.glob("publish-*")] if cache.is_dir() else []


def add_local_item(repo, name="B-002.md", text=ITEM) -> None:
    (repo.work / "docs/backlog" / name).write_text(text, encoding="utf-8")


def test_publish_happy_path_on_default_branch(repo, fake_gh, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("merged: https://github.com/o/r/pull/7")
    create, merge = fake_gh.calls()
    assert create[:2] == ["pr", "create"]
    assert create[create.index("--base") + 1] == "main"
    assert create[create.index("--head") + 1].startswith("solo/backlog-")
    assert create[create.index("--title") + 1] == "solo: update backlog (1 added)"
    assert merge == ["pr", "merge", "7", "--squash", "--delete-branch"]
    assert git(repo.work, "status", "--porcelain") == ""
    assert git(repo.work, "ls-files", "docs/backlog/B-002.md").strip()
    assert worktree_dirs(repo) == []


def test_publish_on_a_branch_with_unmerged_commits_keeps_the_diff_and_says_why(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    git(repo.work, "switch", "-c", "solo/B-009")
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(repo.work, "commit", "-qam", "work in progress")  # not on origin/main
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows" in out
    assert "not on origin/main" in out
    assert (repo.work / "docs/backlog/B-002.md").is_file()
    assert git(repo.work, "branch", "--show-current").strip() == "solo/B-009"


def test_publish_on_another_branch_without_unmerged_commits_syncs(
    repo, fake_gh, monkeypatch, capsys
):
    # A branch that origin/main contains (a work branch after its merge, a worktree's own
    # branch): the published changes are undone and the branch moves to origin/main.
    monkeypatch.chdir(repo.work)
    git(repo.work, "switch", "-c", "worktree-x")
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert "note:" not in capsys.readouterr().out
    assert git(repo.work, "status", "--porcelain") == ""
    assert git(repo.work, "branch", "--show-current").strip() == "worktree-x"
    assert git(repo.work, "rev-parse", "HEAD") == git(
        repo.work, "rev-parse", "origin/main"
    )
    assert git(repo.work, "ls-files", "docs/backlog/B-002.md").strip()


def test_publish_twice_in_a_row_from_a_stale_branch_does_not_conflict(repo, fake_gh):
    import datetime

    git(repo.work, "switch", "-c", "worktree-x")
    add_local_item(repo, "B-002.md")
    first = sp.publish(repo.cfg, [], "t", datetime.datetime(2026, 12, 13, 9, 0, 0))
    assert first.synced
    # The same file is edited again: the first publish left HEAD at origin/main, so its
    # copy on origin is not "changed since this checkout".
    add_local_item(repo, "B-004.md")
    (repo.work / "docs/backlog/B-002.md").write_text(ITEM + "more\n", encoding="utf-8")
    second = sp.publish(repo.cfg, [], "t", datetime.datetime(2026, 12, 13, 9, 0, 5))
    assert second.synced and second.sync_note == ""


def test_publish_from_a_branch_behind_origin_syncs_when_nothing_overlaps(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    git(repo.work, "switch", "-c", "worktree-x")
    push_to_main(repo, "B-005.md", ITEM)  # origin moves on
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert "note:" not in capsys.readouterr().out
    assert (repo.work / "docs/backlog/B-005.md").is_file()  # brought along


def test_publish_uses_configured_merge_method(tmp_path, fake_gh, monkeypatch):
    repo = make_repo(tmp_path, '[loop]\nmerge_method = "rebase"\n')
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert fake_gh.calls()[1][3] == "--rebase"


def test_publish_nothing_to_publish_exits_1_without_pr(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    assert solo.main(["publish"]) == 1
    assert "nothing to publish" in capsys.readouterr().err
    assert fake_gh.calls() == []


def test_publish_conflict_exits_3_and_leaves_no_branch_or_worktree(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    push_to_main(repo, "B-002.md", ITEM + "other\n")
    assert solo.main(["publish"]) == 3
    assert "conflict: docs/backlog/B-002.md" in capsys.readouterr().err
    assert origin_branches(repo) == ["main"]
    assert worktree_dirs(repo) == []
    assert fake_gh.calls() == []


def test_publish_merge_conflict_closes_the_pr_and_exits_3(repo, fake_gh, monkeypatch):
    monkeypatch.chdir(repo.work)
    monkeypatch.setenv("FAKE_GH_MERGE", "conflict")
    add_local_item(repo)
    assert solo.main(["publish"]) == 3
    assert ["pr", "close", "7", "--delete-branch"] in fake_gh.calls()
    assert origin_branches(repo) == ["main"]
    assert worktree_dirs(repo) == []


def test_publish_protected_merge_keeps_the_pr_and_exits_1(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    monkeypatch.setenv("FAKE_GH_MERGE", "protected")
    add_local_item(repo)
    assert solo.main(["publish"]) == 1
    assert not any(c[:2] == ["pr", "close"] for c in fake_gh.calls())
    cap = capsys.readouterr()
    assert "pull/7" in cap.err
    assert "merged" not in cap.out + cap.err
    assert any(b.startswith("solo/backlog-") for b in origin_branches(repo))


def test_publish_help_says_it_merges_and_deletes_the_branch(capsys):
    assert solo.main(["publish", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "merges" in out and "deletes" in out
    assert "[loop] merge_method" in out


def test_publish_without_gh_fails_cleanly(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    monkeypatch.setattr(sp, "_gh_path", lambda: None)
    add_local_item(repo)
    assert solo.main(["publish"]) == 1
    assert "gh is not installed" in capsys.readouterr().err
    assert origin_branches(repo) == ["main"]
    assert worktree_dirs(repo) == []


def test_publish_without_origin_fails_cleanly(tmp_path, fake_gh, monkeypatch, capsys):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo/config.toml").write_text("", encoding="utf-8")
    (tmp_path / "docs/backlog").mkdir(parents=True)
    (tmp_path / "docs/backlog/B-001.md").write_text(ITEM, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert solo.main(["publish"]) == 1
    assert "default branch" in capsys.readouterr().err


def test_publish_include_moves_extra_files(repo, fake_gh, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    (repo.work / "CLAUDE.md").write_text("rules\n", encoding="utf-8")
    assert solo.main(["publish"]) == 1  # not carried without --include
    capsys.readouterr()
    assert solo.main(["publish", "--include", "CLAUDE.md"]) == 0
    assert "CLAUDE.md" in git(repo.origin, "ls-tree", "--name-only", "main")
    assert solo.main(["publish", "--include", "../x"]) == 1
    assert "outside" in capsys.readouterr().err


def origin_file(repo, path: str) -> str:
    return git(repo.origin, "show", f"main:{path}")


def test_publish_carries_a_new_security_memo_without_include(
    repo, fake_gh, monkeypatch
):
    monkeypatch.chdir(repo.work)
    (repo.work / "docs/attack-surface.md").write_text("memo\n", encoding="utf-8")
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert origin_file(repo, "docs/attack-surface.md") == "memo\n"
    assert origin_file(repo, "docs/backlog/B-002.md") == ITEM
    assert git(repo.work, "status", "--porcelain") == ""


def test_publish_carries_a_modified_security_memo_alone(repo, fake_gh, monkeypatch):
    monkeypatch.chdir(repo.work)
    (repo.seed / "docs/attack-surface.md").write_text("memo\n", encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-m", "memo")
    git(repo.seed, "push", "origin", "main")
    git(repo.work, "pull", "--ff-only")
    (repo.work / "docs/attack-surface.md").write_text("fixed\n", encoding="utf-8")
    assert solo.main(["publish"]) == 0
    assert origin_file(repo, "docs/attack-surface.md") == "fixed\n"
    assert git(repo.work, "status", "--porcelain") == ""


def test_publish_without_a_security_memo_carries_the_backlog_only(
    repo, fake_gh, monkeypatch
):
    monkeypatch.chdir(repo.work)
    assert not (repo.work / "docs/attack-surface.md").exists()
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert origin_file(repo, "docs/backlog/B-002.md") == ITEM
    tree = git(repo.origin, "ls-tree", "-r", "--name-only", "main")
    assert "docs/attack-surface.md" not in tree


# --- the summary of the carried changes ---


def _summary(repo):
    changes = sp.collect_changes(repo.cfg, sp.allowed_paths(repo.cfg, []))
    return sp.summarize(repo.cfg, changes, "HEAD")


def test_summary_distinguishes_added_removed_updated_and_field_changes(repo):
    from solo_helpers import item_text

    backlog = repo.work / "docs/backlog"
    (backlog / "B-001.md").write_text(
        ITEM.replace("todo", "ready"), encoding="utf-8"
    )  # status todo -> ready
    (backlog / "B-003.md").write_text(
        ITEM.replace("P2", "P1") + "", encoding="utf-8"
    )  # priority only
    (backlog / "B-004.md").write_text(item_text(title="four"), encoding="utf-8")
    (backlog / "B-002.md").write_text(item_text(title="two"), encoding="utf-8")
    s = _summary(repo)
    assert "B-001 (todo -> ready): t" in s.lines
    assert "B-003 (priority P2 -> P1): t" in s.lines
    assert "B-004 (added): four" in s.lines
    assert s.counts == {"added": 2, "updated": 2, "removed": 0}


def test_summary_uses_the_configured_id_prefix(repo):
    import dataclasses

    from solo_helpers import item_text

    cfg = dataclasses.replace(repo.cfg, id_prefix="T")
    changes = []
    for name, title in (("T-004", "four"), ("B-005", "five")):
        path = f"docs/backlog/{name}.md"
        (repo.work / path).write_text(item_text(title=title), encoding="utf-8")
        changes.append(sp.Change(path, "add"))
    s = sp.summarize(cfg, changes, "HEAD")
    assert s.lines == ["T-004 (added): four"]
    assert s.other == ["docs/backlog/B-005.md"]
    assert s.title() == "solo: update backlog (1 added, 1 other)"


def test_summary_removed_body_only_and_depends(repo):
    backlog = repo.work / "docs/backlog"
    (backlog / "B-001.md").unlink()
    (backlog / "B-003.md").write_text(ITEM + "\nmore text\n", encoding="utf-8")
    s = _summary(repo)
    assert s.lines == ["B-001 (removed): t", "B-003 (updated): t"]
    assert s.title() == "solo: update backlog (1 updated, 1 removed)"
    (backlog / "B-003.md").write_text(
        ITEM.replace("status", 'depends = ["B-001"]\nstatus'), encoding="utf-8"
    )
    (backlog / "B-001.md").write_text(ITEM, encoding="utf-8")
    s = _summary(repo)
    assert s.lines == ["B-003 (depends none -> B-001): t"]


def test_summary_limits_to_twenty_items_and_lists_other_files(repo):
    backlog = repo.work / "docs/backlog"
    for n in range(10, 35):  # 25 added items
        (backlog / f"B-{n:03d}.md").write_text(ITEM, encoding="utf-8")
    (repo.work / ".solo/config.toml").write_text(
        (repo.work / ".solo/config.toml").read_text() + "\n# x\n", encoding="utf-8"
    )
    s = _summary(repo)
    assert len(s.lines) == 21
    assert s.lines[-1] == "... and 5 more item(s)"
    assert s.other == [".solo/config.toml"]
    assert "Other files:\n- .solo/config.toml" in s.body()
    assert s.title() == "solo: update backlog (25 added, 1 other)"


def test_publish_writes_the_summary_to_the_pr_body_and_commit(
    repo, fake_gh, monkeypatch
):
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    create = fake_gh.calls()[0]
    assert create[create.index("--title") + 1] == "solo: update backlog (1 added)"
    assert "B-002 (added): t" in create[create.index("--body") + 1]
    log = git(repo.origin, "log", "--all", "--format=%B", "-n", "3")
    assert "B-002 (added): t" in log


def test_publish_title_option_wins(repo, fake_gh, monkeypatch):
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    assert solo.main(["publish", "--title", "mine"]) == 0
    create = fake_gh.calls()[0]
    assert create[create.index("--title") + 1] == "mine"


def test_publish_merge_and_security_share_the_path_check(repo, monkeypatch):
    import solo_merge
    import solo_security

    seen = []
    real = sp.matches_protected

    def spy(path, prefixes):
        seen.append(prefixes)
        return real(path, prefixes)

    monkeypatch.setattr(sp, "matches_protected", spy)

    sp.allowed_paths(repo.cfg, ["CLAUDE.md"])
    assert seen == [sp.PROTECTED_PREFIXES]

    seen.clear()
    (repo.work / "docs/backlog/B-001.md").write_text("changed\n", encoding="utf-8")
    assert sp.collect_changes(repo.cfg, ["docs/backlog"])
    assert seen == [sp.PROTECTED_PREFIXES]

    seen.clear()
    git(repo.work, "commit", "-qam", "x")
    solo_merge._check_workflows_untouched(repo.cfg, "origin/main", "HEAD")
    assert set(seen) == {sp.OWNER_PATHS, sp.CI_PATH_PREFIXES}  # once per path

    seen.clear()
    assert not solo_security.is_owner_path("src/x.py")
    assert seen == [sp.OWNER_PATHS]


def test_unmerged_commits_ignores_a_squash_merged_single_commit(repo):
    squash_branch(repo)
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == []


def test_unmerged_commits_lists_commits_not_in_base(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    git(repo.work, "commit", "-qam", "work")
    sha = git(repo.work, "rev-parse", "HEAD").strip()
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == [sha]


INSIDE = "def f(x):\n    if x:\n        g()\n        h()\n"
OUTSIDE = "def f(x):\n    if x:\n        g()\n    h()\n"


def commit_file(tree, name, text):
    (tree / name).write_text(text, encoding="utf-8")
    git(tree, "add", name)
    git(tree, "commit", "-qm", name)
    return git(tree, "rev-parse", "HEAD").strip()


def push_and_fetch(repo):
    git(repo.seed, "push", "-q", "origin", "main")
    git(repo.work, "fetch", "-q", "origin")


def cherry_signs(repo, ref):
    out = git(repo.work, "cherry", "origin/main", ref)
    return [line[0] for line in out.splitlines()]


def test_unmerged_commits_keeps_a_commit_that_differs_only_in_indentation(repo):
    commit_file(repo.seed, "f.py", "def f(x):\n    if x:\n        g()\n")
    push_and_fetch(repo)
    git(repo.work, "switch", "-qc", "solo/B-009", "origin/main")
    merged = commit_file(repo.work, "other.py", "a = 1\n")
    indented = commit_file(repo.work, "f.py", INSIDE)
    commit_file(repo.seed, "f.py", OUTSIDE)
    commit_file(repo.seed, "other.py", "a = 1\n")
    push_and_fetch(repo)
    assert cherry_signs(repo, "solo/B-009") == ["-", "-"]  # git ignores whitespace
    unmerged = sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009")
    assert unmerged == [indented]
    assert merged not in unmerged


def test_unmerged_commits_ignores_a_merged_commit_whose_context_was_reindented(repo):
    commit_file(repo.seed, "f.py", "if x:\n    a()\n")
    push_and_fetch(repo)
    git(repo.work, "switch", "-qc", "solo/B-009", "origin/main")
    commit_file(repo.work, "f.py", "if x:\n    a()\nb()\n")
    commit_file(repo.seed, "f.py", "if x:\n        a()\n")
    commit_file(repo.seed, "f.py", "if x:\n        a()\nb()\n")
    push_and_fetch(repo)
    assert cherry_signs(repo, "solo/B-009") == ["-"]
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == []


def test_unmerged_commits_is_not_fooled_by_the_same_line_added_elsewhere(repo):
    tail = "\n\ndef k(x):\n    if x:\n        g2()\n"
    base = "def f(x):\n    if x:\n        g()\n"
    commit_file(repo.seed, "f.py", base + tail)
    push_and_fetch(repo)
    git(repo.work, "switch", "-qc", "solo/B-009", "origin/main")
    sha = commit_file(repo.work, "f.py", INSIDE + tail)
    commit_file(repo.seed, "f.py", OUTSIDE + tail)
    commit_file(repo.seed, "f.py", OUTSIDE + tail + "        h()\n")
    push_and_fetch(repo)
    assert cherry_signs(repo, "solo/B-009") == ["-"]
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == [sha]


def test_unmerged_commits_says_which_git_it_needs(repo, monkeypatch):
    squash_branch(repo)
    real = sp.git

    def old_git(cwd, *args, **kwargs):
        if args[:2] == ("patch-id", "--verbatim"):
            usage = b"usage: git patch-id [--stable | --unstable]\n"
            return subprocess.CompletedProcess(list(args), 129, b"", usage)
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(sp, "git", old_git)
    with pytest.raises(sc.SoloError, match=r"git 2\.39 or newer.*usage: git patch-id"):
        sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009")


def test_unmerged_commits_ignores_commits_rebased_onto_an_advanced_base(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    shas = [commit_file(repo.work, name, name + "\n") for name in ("a.txt", "b.txt")]
    commit_file(repo.seed, "later.txt", "later\n")
    git(repo.seed, "fetch", "-q", str(repo.work), "solo/B-009")
    git(repo.seed, "cherry-pick", *shas)
    push_and_fetch(repo)
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == []


def test_unmerged_commits_checks_a_commit_without_a_parent_too(repo):
    commit_file(repo.seed, "f.py", OUTSIDE)
    push_and_fetch(repo)
    git(repo.work, "switch", "-q", "--orphan", "solo/B-009")
    sha = commit_file(repo.work, "f.py", INSIDE)
    assert cherry_signs(repo, "solo/B-009") == ["-"]
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == [sha]


def test_unmerged_commits_leaves_an_empty_commit_as_git_cherry_judges_it(repo):
    git(repo.work, "switch", "-qc", "solo/B-009")
    git(repo.work, "commit", "-qm", "empty", "--allow-empty")
    git(repo.seed, "commit", "-qm", "empty on main", "--allow-empty")
    push_and_fetch(repo)
    assert cherry_signs(repo, "solo/B-009") == ["-"]
    assert sp.unmerged_commits(repo.cfg, "origin/main", "solo/B-009") == []


def test_publish_from_a_squash_merged_branch_syncs(repo, fake_gh, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    squash_branch(repo)
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows" not in out
    assert git(repo.work, "branch", "--show-current").strip() == "solo/B-009"
    assert git(repo.work, "rev-parse", "HEAD") == git(
        repo.work, "rev-parse", "origin/main"
    )
    assert git(repo.work, "status", "--porcelain") == ""
    assert git(repo.work, "ls-files", "docs/backlog/B-002.md").strip()


def test_publish_squash_sync_keeps_unrelated_uncommitted_changes(
    repo, fake_gh, monkeypatch
):
    monkeypatch.chdir(repo.work)
    squash_branch(repo)
    (repo.work / "notes.txt").write_text("keep\n", encoding="utf-8")
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert git(repo.work, "branch", "--show-current").strip() == "solo/B-009"
    assert git(repo.work, "rev-parse", "HEAD") == git(
        repo.work, "rev-parse", "origin/main"
    )
    assert (repo.work / "notes.txt").read_text(encoding="utf-8") == "keep\n"


def start_state(repo, route):
    """A checkout that `publish` follows by a fast-forward or, squash merged, by a reset."""
    if route == "squash":
        squash_branch(repo)
    else:
        git(repo.work, "switch", "-qc", "worktree-x")


@pytest.mark.parametrize("route", ["fast-forward", "squash"])
@pytest.mark.parametrize(
    ("local", "incoming"),
    [("local.txt", "local.txt"), ("local", "local/x"), ("local/x", "local")],
)
def test_publish_does_not_overwrite_an_ignored_file(
    repo, fake_gh, monkeypatch, capsys, route, local, incoming
):
    monkeypatch.chdir(repo.work)
    start_state(repo, route)
    commit_on_origin(repo, {incoming: "origin\n"})
    (repo.work / ".git/info/exclude").write_text("local*\n", encoding="utf-8")
    (repo.work / local).parent.mkdir(exist_ok=True)
    (repo.work / local).write_text("local data\n", encoding="utf-8")
    add_local_item(repo)
    edited = ITEM + "more\n"
    (repo.work / "docs/backlog/B-001.md").write_text(edited, encoding="utf-8")
    head = git(repo.work, "rev-parse", "HEAD")
    status = git(repo.work, "status", "--porcelain")
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows" in out
    assert local in out
    assert (repo.work / local).read_text(encoding="utf-8") == "local data\n"
    assert git(repo.work, "rev-parse", "HEAD") == head
    assert git(repo.work, "status", "--porcelain") == status
    assert (repo.work / "docs/backlog/B-001.md").read_text(encoding="utf-8") == edited


@pytest.mark.parametrize("route", ["fast-forward", "squash"])
def test_publish_syncs_past_an_unrelated_ignored_file(
    repo, fake_gh, monkeypatch, capsys, route
):
    monkeypatch.chdir(repo.work)
    start_state(repo, route)
    commit_on_origin(repo, {"local/new": "origin\n"})
    (repo.work / ".git/info/exclude").write_text("*.cfg\n", encoding="utf-8")
    (repo.work / "local").mkdir()
    (repo.work / "local/a.cfg").write_text("local data\n", encoding="utf-8")
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    assert "note:" not in capsys.readouterr().out
    assert (repo.work / "local/new").read_text(encoding="utf-8") == "origin\n"
    assert (repo.work / "local/a.cfg").read_text(encoding="utf-8") == "local data\n"


@pytest.mark.parametrize("route", ["fast-forward", "squash"])
def test_publish_does_not_overwrite_an_ignored_file_differing_in_case(
    repo, fake_gh, monkeypatch, capsys, route
):
    monkeypatch.chdir(repo.work)
    start_state(repo, route)
    commit_on_origin(repo, {"Local": "origin\n"})
    (repo.work / ".git/info/exclude").write_text("local/\n", encoding="utf-8")
    (repo.work / "local").mkdir()
    (repo.work / "local/x").write_text("local data\n", encoding="utf-8")
    add_local_item(repo)
    head = git(repo.work, "rev-parse", "HEAD")
    # where the filesystem keeps the case, `Local` and `local/` can both exist
    ignores_case = (repo.work / "LOCAL").exists()
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert (repo.work / "local/x").read_text(encoding="utf-8") == "local data\n"
    if ignores_case:
        assert "local/x" in out
        assert git(repo.work, "rev-parse", "HEAD") == head
    else:
        assert "note:" not in out
        assert (repo.work / "Local").read_text(encoding="utf-8") == "origin\n"


def test_publish_caps_the_list_of_blocking_files(repo, fake_gh, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    start_state(repo, "fast-forward")
    commit_on_origin(repo, {"local": "origin\n"})
    (repo.work / ".git/info/exclude").write_text("local/\n", encoding="utf-8")
    (repo.work / "local").mkdir()
    for n in range(sp.MAX_SUMMARY_ITEMS + 3):
        (repo.work / f"local/f{n:02}").write_text("local data\n", encoding="utf-8")
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert f"local/f{sp.MAX_SUMMARY_ITEMS - 1:02}" in out
    assert f"local/f{sp.MAX_SUMMARY_ITEMS:02}" not in out
    assert "and 3 more file(s)" in out
    assert "move or remove" in out


def test_publish_prints_a_blocking_name_that_is_not_utf8(
    repo, fake_gh, monkeypatch, capsys
):
    # APFS rejects such a name, so the lookup is replaced instead of creating the file
    monkeypatch.chdir(repo.work)
    monkeypatch.setattr(sp, "_files_in_the_way", lambda *a: ["bad\udcff"])
    add_local_item(repo)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "bad\ufffd" in out
    out.encode("utf-8")


# --- a failed sync puts the published changes back ---


def change_backlog(repo) -> dict[str, bytes | None]:
    """Add, edit and delete an item; return what each path holds (None: deleted)."""
    added = ITEM.replace("\n", "\r\n").encode()
    edited = (ITEM + "more\n").encode()
    (repo.work / "docs/backlog/B-002.md").write_bytes(added)
    (repo.work / "docs/backlog/B-001.md").write_bytes(edited)
    (repo.work / "docs/backlog/B-003.md").unlink()
    return {
        "docs/backlog/B-002.md": added,
        "docs/backlog/B-001.md": edited,
        "docs/backlog/B-003.md": None,
    }


def assert_holds(repo, expected: dict[str, bytes | None]) -> None:
    for path, data in expected.items():
        file = repo.work / path
        assert (file.read_bytes() if file.exists() else None) == data, path


@pytest.mark.parametrize("route", ["fast-forward", "squash"])
def test_publish_failed_sync_keeps_the_changes_in_the_working_tree(
    repo, fake_gh, monkeypatch, capsys, route
):
    monkeypatch.chdir(repo.work)
    start_state(repo, route)
    commit_on_origin(repo, {"src/x.py": "x = 3\n"})
    (repo.work / "src/x.py").write_text("x = 99\n", encoding="utf-8")  # overlaps
    expected = change_backlog(repo)
    head = git(repo.work, "rev-parse", "HEAD")
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows the published changes" in out
    failed = "git reset failed" if route == "squash" else "git merge failed"
    why = next(line for line in out.splitlines() if failed in line)
    assert "src/x.py" in why
    assert "already merged, so do not publish them again" in out
    assert_holds(repo, expected)
    assert (repo.work / "src/x.py").read_text(encoding="utf-8") == "x = 99\n"
    assert git(repo.work, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("error", [sc.SoloError("boom"), OSError("boom")])
def test_publish_failure_while_undoing_keeps_the_changes(
    repo, fake_gh, monkeypatch, capsys, error
):
    monkeypatch.chdir(repo.work)
    expected = change_backlog(repo)
    real = sp.git

    def failing_git(cwd, *args, **kwargs):
        # B-001 is undone by now; the untracked B-002 comes last
        if args[:3] == ("checkout", "HEAD", "--") and args[3].endswith("B-003.md"):
            raise error
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(sp, "git", failing_git)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows the published changes (boom)" in out
    assert_holds(repo, expected)


def test_publish_says_which_changes_it_could_not_put_back(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    commit_on_origin(repo, {"src/x.py": "x = 3\n"})
    (repo.work / "src/x.py").write_text("x = 99\n", encoding="utf-8")
    expected = change_backlog(repo)
    real = Path.write_bytes

    def full_disk(self, data):
        if self == repo.work / "docs/backlog/B-002.md":
            raise OSError("no space left")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    assert solo.main(["publish"]) == 0
    out = capsys.readouterr().out
    assert "note: your working tree still shows" not in out
    assert "could not be written back" in out
    assert "docs/backlog/B-002.md" in out
    del expected["docs/backlog/B-002.md"]
    assert_holds(repo, expected)  # the other paths are put back all the same


def test_join_names_is_capped_and_printable():
    names = [f"f{i}" for i in range(sp.MAX_SUMMARY_ITEMS + 2)]
    assert sp.join_names(names).endswith(", ... and 2 more file(s)")
    assert sp.join_names(["bad\udcff"]) == "bad\ufffd"


def test_put_back_restores_the_permission_bits(repo):
    path = repo.work / "run.sh"
    path.write_bytes(b"x")
    path.chmod(0o755)
    saved = sp._snapshot(repo.cfg, [sp.Change("run.sh", "modify")])
    path.unlink()
    assert sp._put_back(repo.cfg, saved) == []
    assert path.stat().st_mode & 0o777 == 0o755


def test_put_back_removes_a_file_before_writing_below_it(repo):
    (repo.work / "a").write_bytes(b"in the way")
    saved = {"a/b": (b"x", 0o644), "a": None}
    assert sp._put_back(repo.cfg, saved) == []
    assert (repo.work / "a/b").read_bytes() == b"x"


def test_put_back_does_not_write_through_a_symlinked_parent(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo.work / "link").symlink_to(outside)
    assert sp._put_back(repo.cfg, {"link/f": (b"x", 0o644)}) == ["link/f"]
    assert not (outside / "f").exists()


def test_snapshot_of_a_rename_in_case_only_holds_only_the_new_name(repo):
    (repo.work / "name").write_bytes(b"x")
    (repo.work / "NAME").write_bytes(b"x")
    changes = [sp.Change("name", "delete"), sp.Change("NAME", "add")]
    saved = sp._snapshot(repo.cfg, changes)
    assert saved["name"] is None
    assert saved["NAME"] is not None


@pytest.mark.parametrize("folder", ["docs/backlog", "docs/backlog/rejected"])
def test_publish_refuses_an_item_that_is_not_utf8(
    repo, fake_gh, monkeypatch, capsys, folder
):
    monkeypatch.chdir(repo.work)
    (repo.work / folder).mkdir(parents=True, exist_ok=True)
    (repo.work / folder / "B-002.md").write_bytes(b'+++\ntitle = "\xff"\n+++\n')
    assert solo.main(["publish"]) == 1
    assert f"cannot read {folder}/B-002.md" in capsys.readouterr().err
    assert origin_branches(repo) == ["main"]
    assert fake_gh.calls() == []


# --- publish --include and [security] protected_paths ---

PROTECTED = '[security]\nprotected_paths = ["Taskfile.yml", "./ops/"]\n'


def write_work(repo, rel: str, text: str = "changed\n") -> None:
    path = repo.work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def guarded(tmp_path, monkeypatch):
    made = make_repo(tmp_path, PROTECTED)
    monkeypatch.chdir(made.work)
    return made


def assert_refused(repo, fake_gh, capsys, *include: str) -> None:
    args = [a for path in include for a in ("--include", path)]
    assert solo.main(["publish", *args]) == 1
    assert "protected" in capsys.readouterr().err
    assert origin_branches(repo) == ["main"]
    assert worktree_dirs(repo) == []
    assert fake_gh.calls() == []


@pytest.mark.parametrize(
    ("changed", "include"),
    [
        ("Taskfile.yml", "Taskfile.yml"),
        ("taskfile.yml", "./taskfile.yml"),  # compared ignoring case
        ("Taskfile.yml", "Task*"),  # git expands it
        ("ops/run.sh", "ops/run.sh"),
        ("ops/run.sh", "ops"),
        ("ops/run.sh", "o*"),
    ],
)
def test_publish_include_refuses_a_protected_path(
    guarded, fake_gh, capsys, changed, include
):
    write_work(guarded, changed)
    assert_refused(guarded, fake_gh, capsys, include)


def test_publish_include_refuses_an_unchanged_protected_path(guarded, fake_gh, capsys):
    add_local_item(guarded)  # there is something else to publish
    assert_refused(guarded, fake_gh, capsys, "Taskfile.yml")


def test_publish_include_ignores_a_loosened_local_list(guarded, fake_gh, capsys):
    write_work(guarded, ".solo/config.toml", "")
    write_work(guarded, "Taskfile.yml")
    assert_refused(guarded, fake_gh, capsys, "Taskfile.yml")


@pytest.mark.parametrize("include", ["o*", "CLAUDE.md"])
def test_publish_include_ignores_a_moved_local_backlog_dir(
    guarded, fake_gh, capsys, include
):
    write_work(guarded, ".solo/config.toml", '[project]\nbacklog_dir = "ops"\n')
    write_work(guarded, "CLAUDE.md")
    write_work(guarded, "ops/run.sh")
    assert_refused(guarded, fake_gh, capsys, include)


def test_publish_include_refuses_a_named_always_carried_protected_path(
    tmp_path, fake_gh, monkeypatch, capsys
):
    repo = make_repo(tmp_path, '[security]\nprotected_paths = ["docs/backlog/"]\n')
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    assert_refused(repo, fake_gh, capsys, "docs/backlog")


def test_publish_include_reads_the_list_of_a_freshly_fetched_origin(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    commit_on_origin(repo, {".solo/config.toml": PROTECTED})
    write_work(repo, "Taskfile.yml")
    assert_refused(repo, fake_gh, capsys, "Taskfile.yml")


def test_publish_include_refuses_when_the_origin_config_is_invalid(
    repo, fake_gh, monkeypatch, capsys
):
    monkeypatch.chdir(repo.work)
    commit_on_origin(repo, {".solo/config.toml": "[security\n"})
    write_work(repo, "CLAUDE.md")
    assert solo.main(["publish", "--include", "CLAUDE.md"]) == 1
    assert "cannot read .solo/config.toml of origin/main" in capsys.readouterr().err
    assert origin_branches(repo) == ["main"]
    assert fake_gh.calls() == []


def test_publish_include_without_a_config_on_origin(repo, fake_gh, monkeypatch):
    monkeypatch.chdir(repo.work)
    git(repo.seed, "rm", "-q", ".solo/config.toml")
    git(repo.seed, "commit", "-qm", "no config")
    git(repo.seed, "push", "-q", "origin", "main")
    git(repo.work, "pull", "-q")
    write_work(repo, ".solo/config.toml", "")  # as `init` leaves it
    write_work(repo, "CLAUDE.md")
    assert solo.main(["publish", "--include", "CLAUDE.md"]) == 0
    assert origin_file(repo, "CLAUDE.md") == "changed\n"


def test_publish_include_carries_an_unprotected_path(guarded, fake_gh):
    write_work(guarded, "CLAUDE.md")
    assert solo.main(["publish", "--include", "CLAUDE.md"]) == 0
    assert origin_file(guarded, "CLAUDE.md") == "changed\n"


def test_publish_include_leaves_the_always_carried_paths_alone(
    tmp_path, fake_gh, monkeypatch
):
    repo = make_repo(tmp_path, '[security]\nprotected_paths = ["docs/backlog/"]\n')
    monkeypatch.chdir(repo.work)
    add_local_item(repo)
    write_work(repo, "CLAUDE.md")
    assert solo.main(["publish", "--include", "CLAUDE.md"]) == 0
    assert origin_file(repo, "docs/backlog/B-002.md") == ITEM


# --- the settings of the config that publish refuses to change (B-252, B-254) ---

GUARDS = """\
[security]
sensitive_paths = ["src/"]
protected_paths = ["Taskfile.yml"]

[security.patterns.python]
extensions = [".py"]
strong = ["eval\\\\("]

[modules.api]
path = "api"
sensitive_paths = ["auth/"]

[modules.web]
path = "web"
"""


def add_setting(table: str, line: str) -> tuple[str, str]:
    """An `edit_config` pair that puts `[table]` with `line` in front of `[security]`."""
    return "[security]\n", f"[{table}]\n{line}\n\n[security]\n"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    made = make_repo(tmp_path, GUARDS)
    monkeypatch.chdir(made.work)
    return made


def edit_config(repo, old: str, new: str) -> None:
    path = repo.work / ".solo/config.toml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def assert_config_refused(repo, fake_gh, capsys, key: str, *args: str) -> None:
    assert solo.main(["publish", *args]) == 1
    err = capsys.readouterr().err
    assert key in err
    assert "pull request made by hand" in err
    assert origin_branches(repo) == ["main"]
    assert worktree_dirs(repo) == []
    assert fake_gh.calls() == []


CONFIG_CHANGES = [
    ('["src/"]', "[]", "security.sensitive_paths"),
    ('["src/"]', '["src/", "docs/"]', "security.sensitive_paths"),
    ('["Taskfile.yml"]', "[]", "security.protected_paths"),
    ('[".py"]', '[".pyi"]', "security.patterns"),
    ('["auth/"]', "[]", "modules.api"),
    ('path = "api"', 'path = "old-api"', "modules.api"),
    ('[modules.api]\npath = "api"\nsensitive_paths = ["auth/"]\n', "", "modules.api"),
    ('path = "web"', 'path = "web"\nsensitive_paths = ["x/"]', "modules.web"),
    ("[security]\n", '[loop]\nmerge = "never"\n\n[security]\n', "loop.merge"),
    (
        "[security]\n",
        '[project]\nbacklog_dir = "ops"\n\n[security]\n',
        "project.backlog_dir",
    ),
    (*add_setting("loop", 'require_ci = "never"'), "loop.require_ci"),
    (
        *add_setting("loop", "allow_workflow_changes = true"),
        "loop.allow_workflow_changes",
    ),
    (*add_setting("loop", "review_min_lines = 1000000"), "loop.review_min_lines"),
    (*add_setting("commands", 'build = "true"'), "commands.build"),
    (*add_setting("commands", 'test = "true"'), "commands.test"),
    (*add_setting("commands", 'lint = "true"'), "commands.lint"),
    ('path = "web"', 'path = "web"\ntest = "true"', "modules.web"),
    ('path = "web"', 'path = "web"\nlint = "true"', "modules.web"),
    ('path = "web"', 'path = "web2"', "modules.web"),
]


@pytest.mark.parametrize(("old", "new", "key"), CONFIG_CHANGES)
def test_publish_refuses_a_change_of_a_protection_setting(
    configured, fake_gh, capsys, old, new, key
):
    edit_config(configured, old, new)
    add_local_item(configured)
    assert_config_refused(configured, fake_gh, capsys, key)


@pytest.mark.parametrize(("old", "new", "key"), CONFIG_CHANGES)
def test_publish_include_refuses_a_change_of_a_protection_setting(
    configured, fake_gh, capsys, old, new, key
):
    edit_config(configured, old, new)
    write_work(configured, "CLAUDE.md")
    assert_config_refused(configured, fake_gh, capsys, key, "--include", "CLAUDE.md")


def test_publish_refuses_a_committed_local_backlog_dir(configured, fake_gh, capsys):
    edit_config(
        configured,
        "[security]\n",
        '[project]\nbacklog_dir = "ops"\n\n[security]\n',
    )
    git(configured.work, "commit", "-qam", "move the backlog")
    write_work(configured, "ops/run.sh")
    assert_config_refused(configured, fake_gh, capsys, "project.backlog_dir")


def test_publish_refuses_when_the_origin_config_is_invalid(configured, fake_gh, capsys):
    commit_on_origin(configured, {".solo/config.toml": "[security\n"})
    add_local_item(configured)
    assert solo.main(["publish"]) == 1
    assert "cannot read .solo/config.toml of origin/main" in capsys.readouterr().err
    assert origin_branches(configured) == ["main"]
    assert fake_gh.calls() == []


def test_publish_backlog_only_when_origin_config_moved_on(configured, fake_gh):
    newer = '[loop]\nmerge = "never"\n\n[security]\nprotected_paths = ["src/"]\n'
    commit_on_origin(configured, {".solo/config.toml": newer})
    add_local_item(configured)
    assert solo.main(["publish"]) == 0
    assert origin_file(configured, ".solo/config.toml") == newer
    assert origin_file(configured, "docs/backlog/B-002.md") == ITEM


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("[security]\n", "# a comment\n[security]\n"),
        ('sensitive_paths = ["src/"]', "sensitive_paths = [\n  'src/',\n]"),
        ('["Taskfile.yml"]', '["./Taskfile.yml"]'),
        add_setting("loop", 'merge = "auto"'),
        add_setting("loop", 'require_ci = "auto"\nallow_workflow_changes = false'),
        add_setting("loop", "review_min_lines = 200\ngit_timeout = 120"),
        add_setting("docs", 'language = "ja"'),
        add_setting("env", "prefix = []"),
        add_setting("wiki", 'remote = ""'),
        add_setting("project", 'id_prefix = "B"\nbacklog_dir = "docs/backlog/"'),
        ('path = "web"', 'path = "web/"\nsensitive_paths = []'),
        ('["auth/"]', '["./auth/"]'),
        # the allowed keys
        add_setting("docs", 'language = "en"'),
        add_setting("categories", 'names = ["chore"]'),
        add_setting("project", "default_parallel = true"),
        add_setting("loop", "max_items = 1"),
        add_setting("loop", "max_open_prs = 1"),
        add_setting("loop", "parallel = 2"),
        add_setting("loop", "max_consecutive_failures = 1"),
        add_setting("loop", "min_remaining_5h = 0"),
        add_setting("loop", "min_remaining_weekly = 0"),
    ],
)
def test_publish_carries_other_config_changes(configured, fake_gh, old, new):
    edit_config(configured, old, new)
    assert solo.main(["publish"]) == 0
    assert new in origin_file(configured, ".solo/config.toml")


def test_publish_without_a_config_on_origin(repo, fake_gh, monkeypatch):
    monkeypatch.chdir(repo.work)
    git(repo.seed, "rm", "-q", ".solo/config.toml")
    git(repo.seed, "commit", "-qm", "no config")
    git(repo.seed, "push", "-q", "origin", "main")
    git(repo.work, "pull", "-q")
    write_work(repo, ".solo/config.toml", GUARDS)  # as `init` leaves it
    assert solo.main(["publish"]) == 0
    assert origin_file(repo, ".solo/config.toml") == GUARDS


def test_publish_keeps_the_local_git_timeout(configured, fake_gh):
    edit_config(configured, *add_setting("loop", "git_timeout = 600"))
    git(configured.work, "commit", "-qam", "local timeout")  # not carried
    add_local_item(configured)
    assert solo.main(["publish"]) == 0
    assert sc.current_git_timeout() == 600


def test_publish_refuses_to_remove_the_config_from_origin(configured, fake_gh, capsys):
    # the file stays on disk (so it still loads), but git sees only its removal
    git(configured.work, "rm", "-q", "--cached", ".solo/config.toml")
    exclude = configured.work / ".git/info/exclude"
    exclude.write_text(".solo/config.toml\n", encoding="utf-8")
    assert_config_refused(configured, fake_gh, capsys, "removed")


# What `publish` may change. Written out here so that widening the list needs a test change too.
ALLOWED_SETTINGS = {
    "docs.language",
    "categories.names",
    "project.default_parallel",
    "loop.max_items",
    "loop.max_open_prs",
    "loop.parallel",
    "loop.max_consecutive_failures",
    "loop.min_remaining_5h",
    "loop.min_remaining_weekly",
}

# One non-default value of every setting; `modules.*` keys go into a module that exists.
SETTING_SAMPLES = {
    "project.id_prefix": '"X"',
    "project.backlog_dir": '"ops"',
    "project.default_parallel": "true",
    "docs.language": '"en"',
    "env.image": '"alpine"',
    "env.prefix": '["nice"]',
    "commands.build": '"true"',
    "commands.test": '{ run = "true", image = "alpine" }',
    "commands.lint": '"true"',
    "loop.max_items": "1",
    "loop.max_open_prs": "1",
    "loop.parallel": "2",
    "loop.max_consecutive_failures": "1",
    "loop.min_remaining_5h": "0",
    "loop.min_remaining_weekly": "0",
    "loop.merge_method": '"rebase"',
    "loop.merge": '"never"',
    "loop.allow_merge_override": "true",
    "loop.update_wiki": "true",
    "loop.state_dir": '"/tmp/runs"',
    "loop.ci_appear_timeout": "0",
    "loop.ci_timeout": "0",
    "loop.local_check_timeout": "1",
    "loop.git_timeout": "1",
    "loop.review_min_lines": "0",
    "loop.require_ci": '"never"',
    "loop.allow_workflow_changes": "true",
    "loop.max_cost_usd": "1",
    "wiki.remote": '"https://example.com/x.wiki.git"',
    "security.sensitive_paths": '["x/"]',
    "security.protected_paths": '["x/"]',
    "security.patterns": '{ python = { strong = ["x"] } }',
    "categories.names": '["chore"]',
    "skills": '{ plan = { prompt_append = "x" } }',
    "modules.path": '"b"',
    "modules.test": '"true"',
    "modules.lint": '"true"',
    "modules.sensitive_paths": '["x/"]',
}


def setting_names() -> set[str]:
    """Every setting the config file accepts."""
    names = {"skills", *(f"modules.{key}" for key in sc.MODULE_KEYS)}
    for section, keys in sc.KNOWN_KEYS.items():
        if section not in ("skills", "modules"):
            names |= {f"{section}.{key}" for key in keys}
    return names


def test_every_setting_has_a_sample():
    assert set(SETTING_SAMPLES) == setting_names()
    assert ALLOWED_SETTINGS <= setting_names()


@pytest.mark.parametrize("name", sorted(SETTING_SAMPLES))
def test_publish_refuses_every_setting_that_is_not_allowed(tmp_path, name):
    section, _, key = name.partition(".")
    value = SETTING_SAMPLES[name]
    before, expected = "", name
    if section == "modules":
        before = '[modules.a]\npath = "a"\n'
        kept = "" if key == "path" else 'path = "a"\n'
        after = f"[modules.a]\n{kept}{key} = {value}\n"
        expected = "modules.a"
    elif section == "skills":
        after = f"[skills]\nimpl = {value}\n"
    else:
        after = f"[{section}]\n{key} = {value}\n"
    origin = sc.load_config_text(tmp_path, before)
    local = sc.load_config_text(tmp_path, after)
    changes = [sp.Change(".solo/config.toml", "modify")]
    if name in ALLOWED_SETTINGS:
        sp._refuse_config_change(local, origin, changes, "origin/main")
        return
    with pytest.raises(sc.SoloError, match="pull request made by hand") as exc:
        sp._refuse_config_change(local, origin, changes, "origin/main")
    assert f"in {expected};" in str(exc.value)


def test_publish_takes_both_spellings_of_a_command_as_the_same(tmp_path):
    origin = sc.load_config_text(tmp_path, '[commands]\ntest = "x"\n')
    local = sc.load_config_text(tmp_path, '[commands]\ntest = { run = "x" }\n')
    changes = [sp.Change(".solo/config.toml", "modify")]
    sp._refuse_config_change(local, origin, changes, "origin/main")
