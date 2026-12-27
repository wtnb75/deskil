"""`solo wiki`: the wiki clone, the baseline, and what changed since."""

import dataclasses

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


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("clean", "yes"),
        ("modified", "no: uncommitted changes (src/x.py)"),
        ("untracked", "no: uncommitted changes (private.txt)"),
        ("ahead", "no: HEAD is not origin/main"),
        ("behind", "no: HEAD is not origin/main"),
    ],
)
def test_cli_enabled_only_for_a_clean_copy_of_origin(
    repo, tmp_path, monkeypatch, capsys, state, expected
):
    wiki = make_wiki(tmp_path)
    wiki_cfg(repo, wiki.bare, "[loop]\nupdate_wiki = true\n")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "config")
    git(repo.work, "push", "-q", "origin", "main")
    if state == "modified":
        (repo.work / "src/x.py").write_text("wip\n", encoding="utf-8")
    elif state == "untracked":
        (repo.work / "private.txt").write_text("wip\n", encoding="utf-8")
    elif state == "ahead":
        git(repo.work, "commit", "-q", "--allow-empty", "-m", "local")
    elif state == "behind":
        git(repo.seed, "pull", "-q", "origin", "main")
        push_to_main(repo, {"src/new.py": "new\n"})
    monkeypatch.chdir(repo.work)
    assert solo.main(["wiki", "enabled"]) == 0
    assert capsys.readouterr().out.strip() == expected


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


# --- checking pages, committing, diff, push ---


@pytest.fixture
def ready(repo, tmp_path):
    """A synced wiki clone with a hand-written Home and a managed Usage-Basics."""
    wiki = make_wiki(tmp_path)
    (wiki.seed / "Usage-Basics.md").write_text(
        f"{MARK}\nold basics\n", encoding="utf-8"
    )
    git(wiki.seed, "add", "-A")
    git(wiki.seed, "commit", "-qm", "managed page")
    git(wiki.seed, "push", "-q", "origin", "master")
    cfg = wiki_cfg(repo, wiki.bare)
    sw.sync(cfg)
    return type(
        "Ready", (), {"cfg": cfg, "wiki": wiki, "repo": repo, "dir": sw.wiki_dir(cfg)}
    )


def write_page(ready, name, text):
    (ready.dir / f"{name}.md").write_text(text, encoding="utf-8")


def message(ready, text="docs: update the wiki\n"):
    path = ready.repo.work / ".solo" / "cache" / "wiki-message.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_commit_rewrites_links_records_the_baseline_and_commits(ready):
    write_page(
        ready, "Usage-Basics", f"{MARK}\nsee [the reference](wiki:Reference-Cli)\n"
    )
    write_page(ready, "Reference-Cli", f"{MARK}\nback to [basics](wiki:Usage-Basics)\n")
    sha = sw.commit(ready.cfg, message(ready))
    assert sha == git(ready.dir, "rev-parse", "--short", "HEAD").strip()[: len(sha)]
    base = sw.wiki_link_base(ready.cfg)
    page = (ready.dir / "Usage-Basics.md").read_text(encoding="utf-8")
    assert f"[the reference]({base}Reference-Cli)" in page and "wiki:" not in page
    source_head = git(ready.repo.work, "rev-parse", "origin/main").strip()
    assert (ready.dir / ".solo-baseline").read_text(
        encoding="utf-8"
    ).strip() == source_head
    assert git(ready.dir, "rev-list", "--count", "origin/master..HEAD").strip() == "1"
    assert git(ready.dir, "status", "--porcelain").strip() == ""


def test_links_inside_code_fences_are_left_alone(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\n```\n[x](wiki:Nowhere)\n```\n")
    sw.commit(ready.cfg, message(ready))
    assert "(wiki:Nowhere)" in (ready.dir / "Usage-Basics.md").read_text(
        encoding="utf-8"
    )


def head_of(ready):
    return git(ready.dir, "rev-parse", "HEAD").strip()


def refused(ready, match):
    before = head_of(ready)
    with pytest.raises(sc.SoloError, match=match):
        sw.commit(ready.cfg, message(ready))
    assert head_of(ready) == before
    assert not (ready.dir / ".solo-baseline").exists()


def test_refuses_to_change_a_manual_page(ready):
    write_page(ready, "Home", f"{MARK}\nrewritten\n")
    refused(ready, "manual page")


def test_refuses_to_delete_a_manual_page(ready):
    (ready.dir / "Home.md").unlink()
    refused(ready, "manual page")


def test_refuses_a_new_page_without_the_mark(ready):
    write_page(ready, "Usage-New", "no mark here\n")
    refused(ready, "mark")


def test_a_managed_page_must_keep_its_mark(ready):
    write_page(ready, "Usage-Basics", "the mark is gone\n")
    refused(ready, "mark")


@pytest.mark.parametrize(
    "name",
    ["Foo.md", "Usage-.md", "Usage-x/y.md", "Usage_basics.md", "Home.txt", "Notes.md"],
)
def test_refuses_names_outside_the_pattern(ready, name):
    target = ready.dir / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{MARK}\nx\n", encoding="utf-8")
    refused(ready, "not an allowed")


def test_refuses_symlinks(ready, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    (ready.dir / "Usage-Link.md").symlink_to(secret)
    refused(ready, "symlink")


def test_refuses_a_link_to_a_missing_page(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\n[x](wiki:Reference-Nowhere)\n")
    refused(ready, "Reference-Nowhere")


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "a" * 36,
        "github_pat_" + "A" * 30,
        "AKIA" + "B" * 16,
        "-----BEGIN RSA PRIVATE KEY-----",
        "xoxb-" + "1" * 12,
    ],
)
def test_refuses_text_that_looks_like_a_secret(ready, secret):
    write_page(ready, "Usage-Basics", f"{MARK}\ntoken: {secret}\n")
    refused(ready, "secret")


def test_commit_with_nothing_changed_fails(ready):
    with pytest.raises(sc.SoloError, match="nothing to commit"):
        sw.commit(ready.cfg, message(ready))


def test_the_commit_message_must_come_from_the_cache(ready, tmp_path):
    write_page(ready, "Usage-Basics", f"{MARK}\nnew\n")
    outside = tmp_path / "msg.txt"
    outside.write_text("x\n", encoding="utf-8")
    with pytest.raises(sc.SoloError, match=r"inside \.solo/cache"):
        sw.commit(ready.cfg, outside)


def test_adopt_marks_a_manual_page_and_commits_it(ready):
    sw.adopt(ready.cfg, "Home")
    text = (ready.dir / "Home.md").read_text(encoding="utf-8")
    assert text.startswith(MARK + "\n") and "Welcome to the wiki!" in text
    assert git(ready.dir, "log", "-1", "--format=%s").strip() == "solo: adopt Home"
    assert git(ready.dir, "rev-list", "--count", "origin/master..HEAD").strip() == "1"
    assert ("Home", True) in sw.list_pages(ready.cfg)


def test_adopt_refuses_other_names_and_missing_pages(ready):
    for bad in ("Notes", "../Home", "Usage-Missing", ""):
        with pytest.raises(sc.SoloError):
            sw.adopt(ready.cfg, bad)


def test_adopt_is_a_noop_for_a_managed_page(ready):
    before = head_of(ready)
    sw.adopt(ready.cfg, "Usage-Basics")
    assert head_of(ready) == before


def test_adopt_refuses_when_the_clone_has_other_changes(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\nedit\n")
    with pytest.raises(sc.SoloError, match="uncommitted"):
        sw.adopt(ready.cfg, "Home")


def test_diff_shows_the_unpushed_changes_and_truncates(ready):
    assert "no unpushed changes" in sw.diff_text(ready.cfg)
    write_page(ready, "Usage-Basics", f"{MARK}\n" + "line\n" * 5000)
    sw.commit(ready.cfg, message(ready))
    short = sw.diff_text(ready.cfg, limit=500)
    assert "Usage-Basics.md" in short and "truncated" in short and len(short) < 1500


@pytest.mark.parametrize("branch", ["master", "main"])
def test_push_goes_to_the_wiki_default_branch(repo, tmp_path, branch):
    wiki = make_wiki(tmp_path, branch)
    cfg = wiki_cfg(repo, wiki.bare)
    sw.sync(cfg)
    (sw.wiki_dir(cfg) / "Usage-New.md").write_text(f"{MARK}\nhi\n", encoding="utf-8")
    msg = repo.work / ".solo/cache/m.txt"
    msg.parent.mkdir(parents=True, exist_ok=True)
    msg.write_text("add\n", encoding="utf-8")
    sw.commit(cfg, msg)
    sw.push(cfg)
    assert "Usage-New.md" in git(wiki.bare, "ls-tree", "--name-only", branch)


def test_push_without_new_commits_fails(ready):
    with pytest.raises(sc.SoloError, match="nothing to push"):
        sw.push(ready.cfg)


def test_push_never_forces(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\nmine\n")
    sw.commit(ready.cfg, message(ready))
    # somebody else pushed to the wiki in the meantime
    (ready.wiki.seed / "Usage-Other.md").write_text(
        f"{MARK}\ntheirs\n", encoding="utf-8"
    )
    git(ready.wiki.seed, "add", "-A")
    git(ready.wiki.seed, "commit", "-qm", "theirs")
    git(ready.wiki.seed, "push", "-q", "origin", "master")
    before = git(ready.wiki.bare, "rev-parse", "master")
    with pytest.raises(sc.SoloError, match="push failed"):
        sw.push(ready.cfg)
    assert git(ready.wiki.bare, "rev-parse", "master") == before


def test_cli_commit_adopt_diff_push(ready, monkeypatch, capsys):
    monkeypatch.chdir(ready.repo.work)
    assert solo.main(["wiki", "adopt", "Home"]) == 0
    assert capsys.readouterr().out.strip() == "adopted: Home"
    write_page(ready, "Usage-Basics", f"{MARK}\nnew\n")
    msg = message(ready)
    assert solo.main(["wiki", "commit", "--message-file", str(msg)]) == 0
    assert capsys.readouterr().out.startswith("committed: ")
    assert solo.main(["wiki", "diff"]) == 0
    assert "Usage-Basics.md" in capsys.readouterr().out
    assert solo.main(["wiki", "push"]) == 0
    assert capsys.readouterr().out.startswith("pushed: ")
    assert "new" in git(ready.wiki.bare, "show", "master:Usage-Basics.md")


# --- found by the security review of this stage ---


def test_a_renamed_manual_page_cannot_be_deleted_through_a_rename(ready):
    git(ready.dir, "mv", "Home.md", "Usage-Moved.md")  # staged rename of a manual page
    (ready.dir / "Usage-Moved.md").write_text(f"{MARK}\ntaken\n", encoding="utf-8")
    refused(ready, "manual page")


def test_a_symlinked_baseline_file_is_never_written_through(ready, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    (ready.dir / ".solo-baseline").symlink_to(victim)
    write_page(ready, "Usage-Basics", f"{MARK}\nnew\n")
    with pytest.raises(sc.SoloError, match="symlink"):
        sw.commit(ready.cfg, message(ready))
    assert victim.read_text(encoding="utf-8") == "keep me\n"


def commit_directly(ready, files, message_="sneaky"):
    """Commit in the wiki clone without `deskil solo wiki commit` (bypassing its checks)."""
    for name, text in files.items():
        target = ready.dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(ready.dir, "add", "-A")
    git(ready.dir, "commit", "-qm", message_)


def test_push_refuses_commits_that_were_not_checked_by_commit(ready):
    commit_directly(ready, {"Home.md": "taken over without asking\n"})
    with pytest.raises(sc.SoloError, match="manual page"):
        sw.push(ready.cfg)
    assert "taken over" not in git(ready.wiki.bare, "show", "master:Home.md")


@pytest.mark.parametrize(
    ("files", "match"),
    [
        ({"Notes.md": f"{MARK}\nx\n"}, "not an allowed"),
        ({"Usage-New.md": "no mark\n"}, "mark"),
        ({"Usage-New.md": f"{MARK}\ntoken " + "ghp_" + "a" * 36 + "\n"}, "secret"),
    ],
)
def test_push_checks_every_commit_it_would_publish(ready, files, match):
    commit_directly(ready, files)
    with pytest.raises(sc.SoloError, match=match):
        sw.push(ready.cfg)


def test_push_refuses_a_symlink_that_was_committed(ready, tmp_path):
    target = tmp_path / "secret.txt"
    target.write_text("TOP SECRET\n", encoding="utf-8")
    (ready.dir / "Usage-Link.md").symlink_to(target)
    git(ready.dir, "add", "-A")
    git(ready.dir, "commit", "-qm", "link")
    with pytest.raises(sc.SoloError, match="symlink"):
        sw.push(ready.cfg)


def test_push_accepts_what_adopt_and_commit_produced(ready):
    sw.adopt(ready.cfg, "Home")
    write_page(ready, "Home", f"{MARK}\nnew home\n")
    sw.commit(ready.cfg, message(ready))
    sw.push(ready.cfg)
    assert "new home" in git(ready.wiki.bare, "show", "master:Home.md")


def test_the_commit_message_is_checked_for_secrets(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\nnew\n")
    for text in ("ghp_" + "a" * 36 + "\n", "see https://user:pass@example.com/x\n"):
        with pytest.raises(sc.SoloError, match="secret"):
            sw.commit(ready.cfg, message(ready, text))


def test_the_message_file_must_sit_directly_in_the_cache(ready):
    write_page(ready, "Usage-Basics", f"{MARK}\nnew\n")
    inside_wiki = ready.dir / "msg.txt"
    inside_wiki.write_text("x\n", encoding="utf-8")
    nested = ready.repo.work / ".solo/cache/sub/msg.txt"
    nested.parent.mkdir(parents=True)
    nested.write_text("x\n", encoding="utf-8")
    git_config = ready.dir / ".git" / "config"
    for bad in (inside_wiki, nested, git_config):
        with pytest.raises(sc.SoloError, match=r"directly in \.solo/cache"):
            sw.commit(ready.cfg, bad)


def test_push_refuses_a_merge_commit(ready):
    git(ready.dir, "switch", "-q", "-c", "side")
    commit_directly(ready, {"Home.md": "taken over on a side branch\n"})
    git(ready.dir, "switch", "-q", "master")
    write_page(ready, "Usage-Basics", f"{MARK}\nmine\n")
    sw.commit(ready.cfg, message(ready))
    git(ready.dir, "merge", "-q", "--no-ff", "-m", "merge", "side", "-X", "theirs")
    with pytest.raises(sc.SoloError, match="merge commit"):
        sw.push(ready.cfg)
    assert "taken over" not in git(ready.wiki.bare, "show", "master:Home.md")


def test_push_refuses_a_root_commit(ready):
    git(ready.dir, "switch", "-q", "--orphan", "unrelated")
    (ready.dir / "Usage-Other.md").write_text(f"{MARK}\nx\n", encoding="utf-8")
    git(ready.dir, "add", "-A")
    git(ready.dir, "commit", "-qm", "unrelated history")
    with pytest.raises(sc.SoloError, match="root commit"):
        sw.push(ready.cfg)


@pytest.mark.parametrize(
    "content", ["not a commit id\n", "ghp_" + "a" * 36 + "\n", "abc123\n"]
)
def test_push_checks_what_the_baseline_file_holds(ready, content):
    commit_directly(ready, {".solo-baseline": content})
    with pytest.raises(sc.SoloError, match="baseline"):
        sw.push(ready.cfg)


def test_push_refuses_replace_refs_that_could_hide_a_commit(ready):
    clean = git(ready.dir, "rev-parse", "HEAD").strip()
    commit_directly(ready, {"Home.md": "taken over\n"})
    bad = git(ready.dir, "rev-parse", "HEAD").strip()
    git(
        ready.dir, "replace", bad, clean
    )  # with replacements on, the bad commit looks like the clean one
    with pytest.raises(sc.SoloError, match="replace"):
        sw.push(ready.cfg)
    assert "taken over" not in git(ready.wiki.bare, "show", "master:Home.md")


def test_push_refuses_grafts(ready):
    commit_directly(ready, {"Usage-New.md": f"{MARK}\nok\n"})
    (ready.dir / ".git" / "info").mkdir(exist_ok=True)
    (ready.dir / ".git" / "info" / "grafts").write_text("", encoding="utf-8")
    with pytest.raises(sc.SoloError, match="graft"):
        sw.push(ready.cfg)


def test_the_checks_do_not_use_replacements(ready):
    # what is read for the checks is the real history, not what `git replace` shows instead
    commit_directly(ready, {"Home.md": "taken over\n"}, message_="the real commit")
    bad = git(ready.dir, "rev-parse", "HEAD").strip()
    clean = git(ready.dir, "rev-parse", "HEAD~1").strip()
    git(ready.dir, "replace", bad, clean)
    shown = sw._wgit(ready.cfg, "cat-file", "-p", bad).stdout.decode()
    assert "the real commit" in shown


def test_a_wiki_remote_starting_with_a_dash_is_a_config_problem(repo):
    (repo.work / ".solo/config.toml").write_text(
        '[wiki]\nremote = "--upload-pack=touch /tmp/x"\n', encoding="utf-8"
    )
    assert any("wiki.remote" in p for p in sc.config_problems(repo.work))


def test_sync_passes_the_remote_after_dashdash(repo, tmp_path, monkeypatch):
    seen = []
    real = sw.solo_publish.git

    def spy(root, *args, **kwargs):
        seen.append(args)
        return real(root, *args, **kwargs)

    monkeypatch.setattr(sw.solo_publish, "git", spy)
    cfg = dataclasses.replace(
        wiki_cfg(repo, "https://127.0.0.1:1/o/r.wiki.git"),
        wiki_remote="--upload-pack=true",
    )
    assert sw.sync(cfg) is None
    clone = next(a for a in seen if a[0] == "clone")
    assert clone[clone.index("--upload-pack=true") - 1] == "--"
