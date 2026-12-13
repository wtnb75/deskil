"""`solo push`: the CLI checks the branch and builds the push itself."""

import pytest
import solo
import solo_branch as sb
import solo_config as sc
from solo_helpers import git, make_repo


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
