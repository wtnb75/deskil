"""`solo list --origin` and `solo show --origin`."""

import json

import pytest
import solo
from solo_helpers import git, item_text, make_repo


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.chdir(repo.work)
    return repo


def commit_on_origin(repo, files):
    """Push `files` to origin's main without fetching in `work` (a stale checkout)."""
    for rel, text in files.items():
        path = repo.seed / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo.seed, "add", "-A")
    git(repo.seed, "commit", "-qm", "x")
    git(repo.seed, "push", "-q", "origin", "main")


def stale_item(repo, item_id, local, remote):
    """`local` is committed in the checkout; origin has moved on to `remote`."""
    rel = f"docs/backlog/{item_id}.md"
    commit_on_origin(repo, {rel: local})
    git(repo.work, "pull", "-q")
    commit_on_origin(repo, {rel: remote})


def write_local(repo, item_id, text):
    path = repo.work / "docs/backlog" / f"{item_id}.md"
    path.write_text(text, encoding="utf-8")


def open_prs(fake_gh, *item_ids):
    prs = [
        {
            "number": n,
            "headRefName": f"solo/{item_id}",
            "isDraft": False,
            "url": f"https://github.com/o/r/pull/{n}",
            "title": "t",
        }
        for n, item_id in enumerate(item_ids, start=1)
    ]
    fake_gh.on("pr list", stdout=json.dumps(prs))


def run(capsys, *args):
    code = solo.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def listed(capsys, *args):
    code, out, err = run(capsys, "list", "--origin", "--quiet", *args)
    assert code == 0, err
    return [line.split("\t")[0] for line in out.splitlines()]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_an_item_closed_on_origin_is_not_listed_as_ready(repo, fake_gh, capsys, status):
    open_prs(fake_gh)
    stale_item(
        repo,
        "B-010",
        item_text(status="ready"),
        item_text(status=status, closed="2026-12-16"),
    )
    assert listed(capsys, "--status", "ready") == []


def test_closed_on_origin_wins_over_an_uncommitted_change(repo, fake_gh, capsys):
    open_prs(fake_gh)
    stale_item(
        repo,
        "B-010",
        item_text(status="ready"),
        item_text(status="done", closed="2026-12-16"),
    )
    write_local(repo, "B-010", item_text(title="local", status="ready"))
    assert listed(capsys, "--status", "ready") == []
    code, out, _ = run(capsys, "show", "--origin", "B-010")
    assert code == 0 and 'status = "done"' in out and "local" not in out


def test_a_pr_merged_while_listing_does_not_bring_the_item_back(
    repo, capsys, monkeypatch
):
    commit_on_origin(repo, {"docs/backlog/B-010.md": item_text(status="ready")})

    def merged_just_now(cfg):
        """The pull request of B-010 is merged, so gh no longer lists it as open."""
        done = item_text(status="done", closed="2026-12-16")
        commit_on_origin(repo, {"docs/backlog/B-010.md": done})
        return []

    monkeypatch.setattr(solo.solo_gh, "open_impl_prs", merged_just_now)
    assert listed(capsys, "--status", "ready") == []


def test_an_item_with_an_open_pr_is_hidden_and_show_prints_the_url(
    repo, fake_gh, capsys
):
    commit_on_origin(repo, {"docs/backlog/B-010.md": item_text(status="ready")})
    open_prs(fake_gh, "B-010")
    assert "B-010" not in listed(capsys)
    assert "B-010" not in listed(capsys, "--all")
    code, out, _ = run(capsys, "show", "--origin", "B-010")
    assert code == 0 and "https://github.com/o/r/pull/1" in out
    code, out, _ = run(capsys, "show", "--origin", "B-001")
    assert code == 0 and "pull" not in out


def test_uncommitted_changes_are_laid_over_origin(repo, fake_gh, capsys):
    open_prs(fake_gh)
    write_local(repo, "B-001", item_text(title="made ready", status="ready"))
    write_local(repo, "B-020", item_text(title="brand new", status="ready"))
    assert listed(capsys, "--status", "ready") == ["B-001", "B-020"]
    for item_id, title in (("B-001", "made ready"), ("B-020", "brand new")):
        code, out, _ = run(capsys, "show", "--origin", item_id)
        assert code == 0 and title in out


def test_an_uncommitted_deletion_and_archive_move_are_followed(repo, fake_gh, capsys):
    open_prs(fake_gh)
    (repo.work / "docs/backlog/B-001.md").unlink()
    archive = repo.work / "docs/backlog/archive"
    archive.mkdir()
    (repo.work / "docs/backlog/B-003.md").rename(archive / "B-003.md")
    assert listed(capsys) == []
    assert listed(capsys, "--archived") == ["B-003"]


def test_a_change_only_committed_locally_is_not_read(repo, fake_gh, capsys):
    open_prs(fake_gh)
    write_local(repo, "B-001", item_text(title="committed only", status="ready"))
    git(repo.work, "commit", "-qam", "local")
    assert listed(capsys, "--status", "ready") == []
    code, out, _ = run(capsys, "show", "--origin", "B-001")
    assert code == 0 and "committed only" not in out


def test_origin_changes_show_without_touching_the_checkout(repo, fake_gh, capsys):
    open_prs(fake_gh)
    commit_on_origin(
        repo,
        {
            "docs/backlog/B-001.md": item_text(title="updated", status="ready"),
            "docs/backlog/B-030.md": item_text(title="added", status="ready"),
        },
    )
    head = git(repo.work, "rev-parse", "HEAD")
    tree = git(repo.work, "status", "--porcelain", "--untracked-files=all")
    assert listed(capsys, "--status", "ready") == ["B-001", "B-030"]
    for item_id, title in (("B-001", "updated"), ("B-030", "added")):
        code, out, _ = run(capsys, "show", "--origin", item_id)
        assert code == 0 and title in out
    assert git(repo.work, "rev-parse", "HEAD") == head
    assert git(repo.work, "status", "--porcelain", "--untracked-files=all") == tree
    assert not (repo.work / "docs/backlog/B-030.md").exists()


def test_a_non_ascii_backlog_dir_is_read_from_origin(repo, fake_gh, capsys):
    open_prs(fake_gh)
    (repo.work / ".solo/config.toml").write_text(
        '[project]\nbacklog_dir = "docs/課題"\n', encoding="utf-8"
    )
    commit_on_origin(repo, {"docs/課題/B-010.md": item_text(status="ready")})
    assert listed(capsys, "--status", "ready") == ["B-010"]


def test_the_other_filters_use_the_merged_items(repo, fake_gh, capsys):
    (repo.work / ".solo/config.toml").write_text(
        '[modules.api]\npath = "api"\n', encoding="utf-8"
    )
    commit_on_origin(
        repo,
        {
            "docs/backlog/B-010.md": item_text(status="ready", modules=["api"]),
            "docs/backlog/B-011.md": item_text(status="ready", modules=["api"]),
            "docs/backlog/B-012.md": item_text(status="ready", depends=["B-013"]),
            "docs/backlog/B-013.md": item_text(status="done"),
        },
    )
    open_prs(fake_gh, "B-010")
    got = listed(capsys, "--status", "ready", "--unblocked", "--avoid-open-modules")
    assert got == ["B-012"]
    assert len([c for c in fake_gh.calls() if c[:2] == ["pr", "list"]]) == 1


@pytest.mark.parametrize("command", [["list"], ["show", "B-001"]])
@pytest.mark.parametrize("broken", ["fetch", "gh"])
def test_a_failed_fetch_or_gh_prints_nothing(
    repo, fake_gh, capsys, tmp_path, command, broken
):
    if broken == "fetch":
        open_prs(fake_gh)
        git(repo.work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    else:
        fake_gh.on("pr list", stderr="boom", rc=1)
    code, out, err = run(capsys, *command, "--origin")
    assert code != 0
    assert out == ""
    assert ("fetch" if broken == "fetch" else "boom") in err
