"""`solo wiki`: the wiki clone, the baseline, and what changed since."""

import pytest
import solo
import solo_config as sc
import solo_wiki as sw
from solo_helpers import git, item_text, make_repo, make_wiki, push_to_main, wiki_cfg

MARK = "<!-- solo:managed -->"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


# --- the wiki's address ---


@pytest.mark.parametrize(
    ("origin", "remote", "web"),
    [
        (
            "https://github.com/o/r.git",
            "https://github.com/o/r.wiki.git",
            "https://github.com/o/r/wiki",
        ),
        (
            "https://github.com/o/r",
            "https://github.com/o/r.wiki.git",
            "https://github.com/o/r/wiki",
        ),
        (
            "git@github.com:o/r.git",
            "git@github.com:o/r.wiki.git",
            "https://github.com/o/r/wiki",
        ),
        (
            "ssh://git@ghe.example.com/o/r.git",
            "ssh://git@ghe.example.com/o/r.wiki.git",
            "https://ghe.example.com/o/r/wiki",
        ),
    ],
)
def test_wiki_remote_and_web_url_from_origin(repo, origin, remote, web):
    git(repo.work, "remote", "set-url", "origin", origin)
    cfg = sc.load_config(repo.work)
    assert sw.wiki_remote(cfg) == remote
    assert sw.wiki_web_url(cfg) == web
    assert sw.wiki_link_base(cfg) == web + "/"


def test_the_configured_remote_wins(repo):
    cfg = wiki_cfg(repo, "https://git.example.com/team/proj.wiki.git")
    assert sw.wiki_remote(cfg) == "https://git.example.com/team/proj.wiki.git"
    assert sw.wiki_web_url(cfg) == "https://git.example.com/team/proj/wiki"


def test_the_wiki_remote_setting_must_be_a_string(repo):
    (repo.work / ".solo/config.toml").write_text(
        "[wiki]\nremote = 3\n", encoding="utf-8"
    )
    assert any("wiki.remote" in p for p in sc.config_problems(repo.work))


# --- sync ---


@pytest.mark.parametrize("branch", ["master", "main"])
def test_sync_clones_and_finds_the_default_branch(repo, tmp_path, branch):
    wiki = make_wiki(tmp_path, branch)
    cfg = wiki_cfg(repo, wiki.bare)
    state = sw.sync(cfg)
    assert state == sw.WikiState(branch=branch, baseline=None)
    assert (sw.wiki_dir(cfg) / "Home.md").is_file()


def test_sync_reads_the_baseline(repo, tmp_path):
    wiki = make_wiki(tmp_path)
    (wiki.seed / ".solo-baseline").write_text("abc1234\n", encoding="utf-8")
    git(wiki.seed, "add", "-A")
    git(wiki.seed, "commit", "-qm", "baseline")
    git(wiki.seed, "push", "-q", "origin", "master")
    assert sw.sync(wiki_cfg(repo, wiki.bare)).baseline == "abc1234"


def test_sync_catches_up_with_new_commits(repo, tmp_path):
    wiki = make_wiki(tmp_path)
    cfg = wiki_cfg(repo, wiki.bare)
    sw.sync(cfg)
    (wiki.seed / "Usage-Basics.md").write_text(MARK + "\nhi\n", encoding="utf-8")
    git(wiki.seed, "add", "-A")
    git(wiki.seed, "commit", "-qm", "more")
    git(wiki.seed, "push", "-q", "origin", "master")
    sw.sync(cfg)
    assert (sw.wiki_dir(cfg) / "Usage-Basics.md").is_file()


def test_sync_refuses_a_clone_with_uncommitted_changes(repo, tmp_path):
    wiki = make_wiki(tmp_path)
    cfg = wiki_cfg(repo, wiki.bare)
    sw.sync(cfg)
    (sw.wiki_dir(cfg) / "Home.md").write_text("edited\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match="uncommitted"):
        sw.sync(cfg)
    assert (sw.wiki_dir(cfg) / "Home.md").read_text(encoding="utf-8") == "edited\n"


def test_sync_reports_a_missing_wiki(repo, tmp_path):
    cfg = wiki_cfg(repo, tmp_path / "no-such-wiki.git")
    assert sw.sync(cfg) is None


def test_sync_reports_an_empty_wiki_as_missing(repo, tmp_path):
    empty = tmp_path / "empty.git"
    empty.mkdir()
    git(empty, "init", "--bare", "-b", "master")
    assert sw.sync(wiki_cfg(repo, empty)) is None


def test_sync_other_clone_failures_are_errors(repo, tmp_path):
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "x").write_text("not a repository\n", encoding="utf-8")
    cfg = wiki_cfg(repo, "https://127.0.0.1:1/o/r.wiki.git")
    with pytest.raises(sc.SoloError, match="clone"):
        sw.sync(cfg)


# --- changed sources ---


def test_changed_sources_since_the_baseline_without_the_backlog(repo):
    base = git(repo.work, "rev-parse", "origin/main").strip()
    push_to_main(
        repo,
        {
            "src/new.py": "x = 1\n",
            "docs/backlog/B-050.md": item_text(),
            ".solo/other.toml": "x = 1\n",
        },
    )
    assert sw.changed_sources(repo.cfg, base) == ["src/new.py"]


def test_changed_sources_without_a_known_baseline_lists_everything(repo):
    everything = [
        "src/x.py"
    ]  # the seed's files, without the backlog, .solo and .gitignore? see below
    got = sw.changed_sources(repo.cfg, None)
    assert "src/x.py" in got and not any(
        p.startswith(("docs/backlog/", ".solo/")) for p in got
    )
    assert sw.changed_sources(repo.cfg, "0" * 40) == got
    assert set(everything) <= set(got)


# --- pages ---


def test_pages_marks_managed_and_manual(repo, tmp_path):
    wiki = make_wiki(tmp_path)
    (wiki.seed / "Usage-Basics.md").write_text(MARK + "\nhi\n", encoding="utf-8")
    git(wiki.seed, "add", "-A")
    git(wiki.seed, "commit", "-qm", "managed")
    git(wiki.seed, "push", "-q", "origin", "master")
    cfg = wiki_cfg(repo, wiki.bare)
    sw.sync(cfg)
    assert sw.list_pages(cfg) == [("Home", False), ("Usage-Basics", True)]


def test_enabled_follows_the_loop_setting(repo, tmp_path):
    wiki = make_wiki(tmp_path)
    assert sw.wiki_enabled(wiki_cfg(repo, wiki.bare)) is False
    assert (
        sw.wiki_enabled(wiki_cfg(repo, wiki.bare, "[loop]\nupdate_wiki = true\n"))
        is True
    )


# --- CLI ---


def test_cli_sync_changed_pages_enabled(repo, tmp_path, monkeypatch, capsys):
    wiki = make_wiki(tmp_path)
    wiki_cfg(repo, wiki.bare)
    monkeypatch.chdir(repo.work)
    assert solo.main(["wiki", "sync"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "wiki ready master baseline=none"
    assert solo.main(["wiki", "pages"]) == 0
    assert capsys.readouterr().out == "Home\tmanual\n"
    assert solo.main(["wiki", "changed"]) == 0
    assert "src/x.py" in capsys.readouterr().out
    assert solo.main(["wiki", "enabled"]) == 0
    assert capsys.readouterr().out.strip() == "no"


def test_cli_sync_missing_wiki_says_where_to_create_it(
    repo, tmp_path, monkeypatch, capsys
):
    (repo.work / ".solo/config.toml").write_text(
        f'[wiki]\nremote = "{tmp_path}/gone.wiki.git"\n', encoding="utf-8"
    )
    git(repo.work, "remote", "set-url", "origin", "https://github.com/o/r.git")
    monkeypatch.chdir(repo.work)
    assert solo.main(["wiki", "sync"]) == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("wiki missing ")
