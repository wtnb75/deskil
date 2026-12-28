"""`solo push`: the CLI checks the branch and builds the push itself."""

import json
import subprocess

import pytest
import solo
import solo_branch as sb
import solo_config as sc
from solo_helpers import git, item_text, make_repo, push_to_main


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def work_branch(repo, name="solo/B-012", commit=True):
    git(repo.work, "switch", "-qc", name)
    if commit:
        (repo.work / "src/new.py").write_text("y = 1\n", encoding="utf-8")
        git(repo.work, "add", "-A")
        git(repo.work, "commit", "-qm", "implement")


def origin_has(repo, name) -> bool:
    out = git(repo.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return name in out.split()


def test_pushes_the_current_item_branch_and_sets_upstream(repo):
    work_branch(repo)
    assert sb.push_current_branch(repo.cfg) == "solo/B-012"
    assert origin_has(repo, "solo/B-012")
    upstream = git(repo.work, "rev-parse", "--abbrev-ref", "solo/B-012@{upstream}")
    assert upstream.strip() == "origin/solo/B-012"


def test_pushes_a_numbered_retry_branch(repo):
    work_branch(repo, "solo/B-012-2")
    assert sb.push_current_branch(repo.cfg) == "solo/B-012-2"


@pytest.mark.parametrize(
    "name",
    [
        "main",
        "feature/x",
        "solo/backlog-20261213-090000",
        "solo/B-12",
        "solo/X-012",
        "solo/B-012x",
    ],
)
def test_refuses_branches_that_are_not_item_branches(repo, name):
    if name != "main":
        work_branch(repo, name)
    with pytest.raises(sc.SoloError, match="not an item branch|default branch"):
        sb.push_current_branch(repo.cfg)
    assert not origin_has(repo, name) or name == "main"


def test_refuses_a_detached_head(repo):
    git(repo.work, "switch", "-q", "--detach")
    with pytest.raises(sc.SoloError, match="no branch"):
        sb.push_current_branch(repo.cfg)


def test_never_forces(repo):
    work_branch(repo)
    sb.push_current_branch(repo.cfg)
    before = git(repo.origin, "rev-parse", "solo/B-012")
    git(
        repo.work, "commit", "-q", "--amend", "-m", "rewritten"
    )  # now not a fast-forward
    with pytest.raises(sc.SoloError, match="push failed"):
        sb.push_current_branch(repo.cfg)
    assert git(repo.origin, "rev-parse", "solo/B-012") == before


def test_cli_exit_codes(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    assert solo.main(["push"]) == 1
    assert "default branch" in capsys.readouterr().err
    work_branch(repo)
    assert solo.main(["push"]) == 0
    assert capsys.readouterr().out.strip() == "pushed: solo/B-012"


# --- branch ---


def head_sha(root) -> str:
    return git(root, "rev-parse", "HEAD").strip()


def test_branch_is_cut_from_the_fetched_default_branch_without_tracking(repo):
    push_to_main(repo, {"docs/backlog/B-050.md": item_text()})
    git(
        repo.work, "reset", "-q", "--hard", "HEAD~0"
    )  # origin/main moved, local main did not
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012"
    assert git(repo.work, "branch", "--show-current").strip() == "solo/B-012"
    assert head_sha(repo.work) == git(repo.work, "rev-parse", "origin/main").strip()
    assert (repo.work / "docs/backlog/B-050.md").is_file()
    res = subprocess.run(
        ["git", "config", "--get", "branch.solo/B-012.remote"],
        cwd=repo.work,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.stdout.strip() == ""  # --no-track


def test_branch_numbers_a_retry_after_existing_local_and_remote_branches(repo):
    git(repo.work, "branch", "solo/B-012")
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012-2"
    git(repo.work, "switch", "-q", "main")
    git(repo.seed, "push", "-q", "origin", "HEAD:refs/heads/solo/B-012-5")
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012-6"


def test_branch_keeps_uncommitted_changes(repo):
    (repo.work / "docs/backlog/B-001.md").write_text("changed\n", encoding="utf-8")
    sb.create_branch(repo.cfg, "B-012")
    assert (repo.work / "docs/backlog/B-001.md").read_text(
        encoding="utf-8"
    ) == "changed\n"


def modify_tracked(root):
    (root / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    return "src/x.py"


def stage_change(root):
    modify_tracked(root)
    git(root, "add", "src/x.py")
    return "src/x.py"


def delete_tracked(root):
    (root / "src/x.py").unlink()
    return "src/x.py"


def add_untracked(root):
    (root / "secret.txt").write_text("secret\n", encoding="utf-8")
    return "secret.txt"


def change_attack_surface(root):
    (root / "docs/attack-surface.md").write_text("memo\n", encoding="utf-8")
    return "docs/attack-surface.md"


@pytest.mark.parametrize(
    "dirty",
    [
        modify_tracked,
        stage_change,
        delete_tracked,
        add_untracked,
        change_attack_surface,
    ],
)
def test_branch_refuses_changes_outside_the_backlog(repo, dirty):
    path = dirty(repo.work)
    before = git(repo.work, "status", "--porcelain")
    with pytest.raises(sc.SoloError) as info:
        sb.create_branch(repo.cfg, "B-012")
    message = str(info.value)
    assert path in message and "git stash push -u -- <files>" in message
    assert ("deskil solo publish" in message) == (path == "docs/attack-surface.md")
    assert git(repo.work, "branch", "--show-current").strip() == "main"
    assert git(repo.work, "branch", "--list", "solo/*") == ""
    assert git(repo.work, "status", "--porcelain") == before


def test_branch_refusal_shortens_a_long_list_of_files(repo):
    for n in range(12):
        (repo.work / f"f{n:02}.txt").write_text("x\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match=r"f00\.txt.*and 2 more"):
        sb.create_branch(repo.cfg, "B-012")


def test_branch_refusal_hints_publish_for_a_file_beyond_the_list(repo):
    for n in range(12):
        (repo.work / f"a{n:02}.txt").write_text("x\n", encoding="utf-8")
    change_attack_surface(repo.work)
    with pytest.raises(sc.SoloError, match=r"and 3 more.*deskil solo publish"):
        sb.create_branch(repo.cfg, "B-012")


def test_branch_cli_fails_on_changes_outside_the_backlog(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.work)
    add_untracked(repo.work)
    assert solo.main(["branch", "B-012"]) == 1
    assert "secret.txt" in capsys.readouterr().err


def test_branch_carries_the_backlog_and_the_config(repo):
    (repo.work / "docs/backlog/B-077.md").write_text(item_text(), encoding="utf-8")
    (repo.work / ".solo/config.toml").write_text("# mine\n", encoding="utf-8")
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012"
    assert (repo.work / "docs/backlog/B-077.md").is_file()


def test_branch_is_not_stopped_by_ignored_files_and_tool_state(repo):
    ignored_file(repo)
    for rel in (".flow/runs/r1.json", ".solo/cache/pr-body.md"):
        (repo.work / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo.work / rel).write_text("x", encoding="utf-8")
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012"


@pytest.mark.parametrize("bad", ["B-12", "../x", "b-012", "B-012; rm", "X-012", ""])
def test_branch_refuses_bad_ids(repo, bad):
    with pytest.raises(sc.SoloError, match="item id"):
        sb.create_branch(repo.cfg, bad)
    assert git(repo.work, "branch", "--show-current").strip() == "main"


# --- commit ---


def cache_file(root, name, text):
    """A file where the CLI accepts texts from: inside .solo/cache/ of the project."""
    path = root / ".solo" / "cache" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_message(root, text="B-012: add it\n\nBody line.\n"):
    return cache_file(root, "msg.txt", text)


def test_commit_squashes_commits_and_uncommitted_changes_into_one(repo, tmp_path):
    work_branch(repo)  # one commit on solo/B-012
    (repo.work / "src/second.py").write_text("z = 3\n", encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "second")
    (repo.work / "src/third.py").write_text("w = 4\n", encoding="utf-8")  # untracked
    (repo.work / "src/x.py").write_text("x = 9\n", encoding="utf-8")  # modified
    sha = sb.squash_commit(repo.cfg, write_message(repo.work))
    assert git(repo.work, "rev-list", "--count", "origin/main..HEAD").strip() == "1"
    assert git(repo.work, "status", "--porcelain").strip() == ""
    files = git(repo.work, "show", "--name-only", "--format=", "HEAD").split()
    assert {"src/new.py", "src/second.py", "src/third.py", "src/x.py"} <= set(files)
    assert (
        git(repo.work, "log", "-1", "--format=%B").strip()
        == "B-012: add it\n\nBody line."
    )
    assert sha == head_sha(repo.work)


@pytest.mark.parametrize("name", ["main", "feature/x", "solo/backlog-20261213-090000"])
def test_commit_refuses_branches_that_are_not_item_branches(repo, tmp_path, name):
    if name != "main":
        work_branch(repo, name)
    with pytest.raises(sc.SoloError, match="not an item branch|default branch"):
        sb.squash_commit(repo.cfg, write_message(repo.work))


def test_commit_refuses_when_there_is_nothing_to_commit(repo, tmp_path):
    work_branch(repo, commit=False)
    with pytest.raises(sc.SoloError, match="nothing to commit"):
        sb.squash_commit(repo.cfg, write_message(repo.work))


def test_commit_refuses_an_empty_message_and_changes_nothing(repo, tmp_path):
    work_branch(repo)
    before = head_sha(repo.work)
    with pytest.raises(sc.SoloError, match="empty"):
        sb.squash_commit(repo.cfg, write_message(repo.work, "  \n"))
    assert head_sha(repo.work) == before


# --- pr ---


def test_pr_pushes_and_creates_the_pull_request_without_merging(
    repo, fake_gh, tmp_path
):
    work_branch(repo)
    title = cache_file(
        repo.work, "title.txt", "B-012: add it\nsecond line is ignored\n"
    )
    body = cache_file(repo.work, "body.md", "What\n\n$(touch pwned) `x`\n")
    url = sb.create_pr(repo.cfg, "B-012", title, body)
    assert url == "https://github.com/o/r/pull/7"
    assert origin_has(repo, "solo/B-012")
    calls = fake_gh.calls()
    assert [c[:2] for c in calls] == [["pr", "create"]]  # nothing else, never a merge
    c = calls[0]
    assert c[c.index("--base") + 1] == "main"
    assert c[c.index("--head") + 1] == "solo/B-012"
    assert c[c.index("--title") + 1] == "B-012: add it"
    assert c[c.index("--body") + 1] == "What\n\n$(touch pwned) `x`\n"
    assert not (repo.work / "pwned").exists()


def test_pr_refuses_another_items_branch(repo, fake_gh, tmp_path):
    work_branch(repo)
    path = write_message(repo.work)
    with pytest.raises(sc.SoloError, match="B-013"):
        sb.create_pr(repo.cfg, "B-013", path, path)
    assert fake_gh.calls() == [] and not origin_has(repo, "solo/B-012")


def test_pr_refuses_a_branch_without_commits(repo, fake_gh, tmp_path):
    work_branch(repo, commit=False)
    path = write_message(repo.work)
    with pytest.raises(sc.SoloError, match="no commits"):
        sb.create_pr(repo.cfg, "B-012", path, path)
    assert fake_gh.calls() == []


def test_pr_refuses_a_branch_already_squash_merged(repo, fake_gh, tmp_path):
    work_branch(repo)
    push_to_main(repo, {"src/new.py": "y = 1\n"})
    path = write_message(repo.work)
    with pytest.raises(sc.SoloError, match="no commits"):
        sb.create_pr(repo.cfg, "B-012", path, path)
    assert fake_gh.calls() == []


def test_pr_reports_a_gh_failure(repo, fake_gh, tmp_path):
    work_branch(repo)
    fake_gh.on("pr create", stderr="HTTP 422", rc=1)
    path = write_message(repo.work)
    with pytest.raises(sc.SoloError, match="gh pr create failed"):
        sb.create_pr(repo.cfg, "B-012", path, path)


# --- prs ---


def pr_json(number, head, draft=False, title="t"):
    return {
        "number": number,
        "headRefName": head,
        "isDraft": draft,
        "url": f"https://github.com/o/r/pull/{number}",
        "title": title,
    }


def test_prs_lists_only_the_items_implementation_prs(repo, fake_gh):
    fake_gh.on(
        "pr list",
        stdout=json.dumps(
            [
                pr_json(5, "solo/B-012", title="first"),
                pr_json(6, "solo/B-012-2", draft=True, title="retry"),
                pr_json(7, "solo/B-013"),
                pr_json(8, "solo/backlog-20261213-090000"),
            ]
        ),
    )
    lines = sb.list_prs(repo.cfg, "B-012")
    assert lines == [
        "#5 open https://github.com/o/r/pull/5 first",
        "#6 draft https://github.com/o/r/pull/6 retry",
    ]


def test_prs_close_only_closes_a_listed_pr(repo, fake_gh):
    fake_gh.on("pr close")
    fake_gh.on(
        "pr list",
        stdout=json.dumps([pr_json(5, "solo/B-012"), pr_json(7, "solo/B-013")]),
    )
    sb.close_pr(repo.cfg, "B-012", 5)
    assert ["pr", "close", "5"] in fake_gh.calls()
    for number in (7, 99):  # another item's PR, and one that does not exist
        with pytest.raises(sc.SoloError, match="not an open pull request of B-012"):
            sb.close_pr(repo.cfg, "B-012", number)
    assert [c for c in fake_gh.calls() if c[:2] == ["pr", "close"]] == [
        ["pr", "close", "5"]
    ]


# --- rejected remove ---


def rejected_dir(repo):
    d = repo.work / "docs/backlog/rejected"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_rejected_remove_removes_tracked_and_untracked_files(repo):
    d = rejected_dir(repo)
    (d / "B-020.md").write_text("x\n", encoding="utf-8")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "tracked")
    (d / "B-021.md").write_text("y\n", encoding="utf-8")  # untracked
    assert sb.remove_rejected(repo.cfg, ["B-020", "B-021"]) == ["B-020", "B-021"]
    assert not (d / "B-020.md").exists() and not (d / "B-021.md").exists()
    assert (
        repo.work / "docs/backlog/B-001.md"
    ).is_file()  # the item itself is never touched


@pytest.mark.parametrize(
    "bad", ["../B-001", "B-1", "docs/backlog/B-001", "/etc/passwd", "B-001.md", "*"]
)
def test_rejected_remove_refuses_anything_but_an_item_id(repo, bad):
    rejected_dir(repo)
    with pytest.raises(sc.SoloError, match="item id"):
        sb.remove_rejected(repo.cfg, [bad])
    assert (repo.work / "docs/backlog/B-001.md").is_file()


def test_rejected_remove_checks_everything_before_removing(repo):
    d = rejected_dir(repo)
    (d / "B-020.md").write_text("x\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match="B-099"):
        sb.remove_rejected(repo.cfg, ["B-020", "B-099"])
    assert (d / "B-020.md").is_file()


def test_rejected_remove_refuses_a_symlink(repo, tmp_path):
    d = rejected_dir(repo)
    target = tmp_path / "keep.txt"
    target.write_text("keep\n", encoding="utf-8")
    (d / "B-020.md").symlink_to(target)
    with pytest.raises(sc.SoloError, match="symlink"):
        sb.remove_rejected(repo.cfg, ["B-020"])
    assert target.read_text(encoding="utf-8") == "keep\n"


# --- status ---


def test_status_is_clean_for_a_clean_tree(repo):
    assert sb.status_lines(repo.cfg) == ["clean"]


def test_status_splits_backlog_changes_from_the_rest(repo):
    (repo.work / "docs/backlog/B-001.md").write_text("changed\n", encoding="utf-8")
    (repo.work / "docs/backlog/B-077.md").write_text(item_text(), encoding="utf-8")
    (repo.work / "src/x.py").write_text("x = 2\n", encoding="utf-8")
    (repo.work / ".solo/cache").mkdir()
    (repo.work / ".solo/cache/x").write_text("x", encoding="utf-8")  # ignored
    assert sb.status_lines(repo.cfg) == [
        "backlog M docs/backlog/B-001.md",
        "backlog ? docs/backlog/B-077.md",
        "other M src/x.py",
    ]


# --- CLI ---


def test_cli_new_commands(repo, fake_gh, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(repo.work)
    assert solo.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "clean"
    assert solo.main(["branch", "B-012"]) == 0
    assert capsys.readouterr().out.strip() == "branch: solo/B-012"
    (repo.work / "src/new.py").write_text("y = 1\n", encoding="utf-8")
    msg = write_message(repo.work)
    assert solo.main(["commit", "--message-file", str(msg)]) == 0
    assert capsys.readouterr().out.startswith("committed: ")
    assert (
        solo.main(["pr", "B-012", "--title-file", str(msg), "--body-file", str(msg)])
        == 0
    )
    assert capsys.readouterr().out.strip() == "https://github.com/o/r/pull/7"
    fake_gh.on("pr list", stdout=json.dumps([pr_json(5, "solo/B-012", title="first")]))
    assert solo.main(["prs", "B-012"]) == 0
    assert (
        capsys.readouterr().out.strip() == "#5 open https://github.com/o/r/pull/5 first"
    )
    fake_gh.on("pr close")
    assert solo.main(["prs", "B-012", "--close", "5"]) == 0
    rejected_dir(repo)
    (repo.work / "docs/backlog/rejected/B-020.md").write_text("x\n", encoding="utf-8")
    assert solo.main(["rejected", "remove", "B-020"]) == 0
    assert solo.main(["rejected", "remove", "../x"]) == 1


# --- the files given to the CLI must come from .solo/cache/ ---


def test_text_files_outside_the_cache_are_refused(repo, fake_gh, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    work_branch(repo)
    with pytest.raises(sc.SoloError, match=r"inside \.solo/cache"):
        sb.squash_commit(repo.cfg, secret)
    with pytest.raises(sc.SoloError, match=r"inside \.solo/cache"):
        sb.create_pr(repo.cfg, "B-012", secret, secret)
    assert fake_gh.calls() == []
    assert not origin_has(repo, "solo/B-012")


def test_a_path_that_climbs_out_of_the_cache_is_refused(repo, tmp_path):
    secret = repo.work / "src" / "x.py"
    work_branch(repo)
    climbing = repo.work / ".solo" / "cache" / ".." / ".." / "src" / "x.py"
    (repo.work / ".solo" / "cache").mkdir(parents=True, exist_ok=True)
    assert secret.exists()
    with pytest.raises(sc.SoloError, match=r"inside \.solo/cache"):
        sb.squash_commit(repo.cfg, climbing)


def test_a_symlink_in_the_cache_is_refused(repo, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    cache = repo.work / ".solo" / "cache"
    cache.mkdir(parents=True)
    (cache / "msg.txt").symlink_to(secret)
    work_branch(repo)
    with pytest.raises(sc.SoloError, match="symlink"):
        sb.squash_commit(repo.cfg, cache / "msg.txt")


def test_a_symlinked_cache_directory_is_refused(repo, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "msg.txt").write_text("B-012: x\n", encoding="utf-8")
    (repo.work / ".solo" / "cache").symlink_to(elsewhere, target_is_directory=True)
    work_branch(repo)
    with pytest.raises(sc.SoloError, match="symlink"):
        sb.squash_commit(repo.cfg, repo.work / ".solo" / "cache" / "msg.txt")


def test_the_commit_message_is_the_text_that_was_checked(repo):
    work_branch(repo)
    msg = write_message(repo.work, "B-012: checked text\n")
    sb.squash_commit(repo.cfg, msg)
    assert git(repo.work, "log", "-1", "--format=%s").strip() == "B-012: checked text"


def test_rejected_remove_refuses_a_symlinked_rejected_directory(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "B-020.md").write_text("keep me\n", encoding="utf-8")
    (repo.work / "docs/backlog/rejected").symlink_to(outside, target_is_directory=True)
    with pytest.raises(sc.SoloError, match="symlink"):
        sb.remove_rejected(repo.cfg, ["B-020"])
    assert (outside / "B-020.md").read_text(encoding="utf-8") == "keep me\n"


def test_rejected_remove_refuses_a_symlinked_backlog_directory(repo, tmp_path):
    outside = tmp_path / "outside"
    (outside / "rejected").mkdir(parents=True)
    (outside / "rejected" / "B-020.md").write_text("keep me\n", encoding="utf-8")
    import shutil

    shutil.rmtree(repo.work / "docs/backlog")
    (repo.work / "docs/backlog").symlink_to(outside, target_is_directory=True)
    with pytest.raises(sc.SoloError, match="symlink"):
        sb.remove_rejected(repo.cfg, ["B-020"])
    assert (outside / "rejected" / "B-020.md").is_file()


# --- state files of the tools must never end up in a commit (found in a real run) ---


def test_commit_leaves_flow_run_state_and_the_cache_out(repo, tmp_path):
    work_branch(repo)
    (repo.work / ".flow/runs").mkdir(parents=True)
    (repo.work / ".flow/runs/r1.json").write_text("{}", encoding="utf-8")
    (repo.work / ".solo/cache").mkdir(parents=True, exist_ok=True)
    (repo.work / ".solo/cache/pr-body.md").write_text("body", encoding="utf-8")
    (repo.work / ".gitignore").write_text("", encoding="utf-8")  # nothing ignores them
    sb.squash_commit(repo.cfg, write_message(repo.work))
    files = git(repo.work, "show", "--name-only", "--format=", "HEAD").split()
    assert ".flow/runs/r1.json" not in files and ".solo/cache/pr-body.md" not in files
    assert "src/new.py" in files


def test_status_ignores_flow_run_state(repo):
    (repo.work / ".flow/runs").mkdir(parents=True)
    (repo.work / ".flow/runs/r1.json").write_text("{}", encoding="utf-8")
    assert sb.status_lines(repo.cfg) == ["clean"]


def test_texts_that_get_published_are_scanned_for_secrets(repo, fake_gh):
    work_branch(repo)
    token = "ghp_" + "a" * 36
    body = cache_file(repo.work, "body.md", f"leaked {token}\n")
    title = cache_file(repo.work, "title.txt", "B-012: add it\n")
    with pytest.raises(sc.SoloError, match="secret"):
        sb.create_pr(repo.cfg, "B-012", title, body)
    with pytest.raises(sc.SoloError, match="secret"):
        sb.squash_commit(repo.cfg, body)
    assert fake_gh.calls() == []


def test_cache_files_must_sit_directly_in_the_cache(repo):
    work_branch(repo)
    nested = repo.work / ".solo" / "cache" / "wiki" / ".git" / "config"
    nested.parent.mkdir(parents=True)
    nested.write_text(
        "[remote]\n\turl = https://x:y@example.com/o/r\n", encoding="utf-8"
    )
    with pytest.raises(sc.SoloError, match=r"directly in \.solo/cache"):
        sb.squash_commit(repo.cfg, nested)


def test_follow_up_commit_keeps_the_history_and_adds_one_commit(repo):
    work_branch(repo)
    (repo.work / "src/fix.py").write_text("f = 1\n", encoding="utf-8")
    before = head_sha(repo.work)
    sb.squash_commit(repo.cfg, write_message(repo.work), follow_up=True)
    assert git(repo.work, "rev-parse", "HEAD~1").strip() == before
    assert git(repo.work, "rev-list", "--count", "origin/main..HEAD").strip() == "2"
    assert git(repo.work, "status", "--porcelain").strip() == ""
    with pytest.raises(sc.SoloError, match="nothing to commit"):
        sb.squash_commit(repo.cfg, write_message(repo.work), follow_up=True)


def ignored_file(repo, rel="local.txt"):
    (repo.work / ".git/info/exclude").write_text(rel + "\n", encoding="utf-8")
    (repo.work / rel).write_text("local data\n", encoding="utf-8")


def test_branch_does_not_overwrite_an_ignored_file(repo):
    ignored_file(repo)
    push_to_main(repo, {"local.txt": "origin\n"})
    head = head_sha(repo.work)
    with pytest.raises(sc.SoloError, match=r"local\.txt"):
        sb.create_branch(repo.cfg, "B-012")
    assert (repo.work / "local.txt").read_text(encoding="utf-8") == "local data\n"
    assert git(repo.work, "branch", "--show-current").strip() == "main"
    assert head_sha(repo.work) == head
    assert git(repo.work, "branch", "--list", "solo/*") == ""


def test_branch_keeps_an_unrelated_ignored_file(repo):
    ignored_file(repo)
    assert sb.create_branch(repo.cfg, "B-012") == "solo/B-012"
    assert (repo.work / "local.txt").read_text(encoding="utf-8") == "local data\n"
