"""`solo list --grep` and `solo browse --grep`: filter items by title and body."""

from pathlib import Path

import pytest
import solo
from test_solo_browse import Fake, install

SKILLS = Path(__file__).parents[1] / "plugins" / "solo" / "skills"


def item(status, title, body, category="feature"):
    closed = "closed = 2026-12-09\n" if status in ("done", "dropped") else ""
    return (
        f'+++\ntitle = "{title}"\nstatus = "{status}"\npriority = "P2"\n'
        f'category = "{category}"\ncreated = 2026-12-08\n{closed}+++\n\n{body}\n'
    )


def make(tmp_path, monkeypatch):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text("", encoding="utf-8")
    d = tmp_path / "docs" / "backlog"
    (d / "archive").mkdir(parents=True)
    files = {
        "B-001": item("todo", "Alpha title", "nothing here"),
        "B-002": item("ready", "second", "intro\nthe Needle is here"),
        "B-003": item("todo", "third", "other words", category="zebra"),
        "B-004": item("done", "fourth", "needle again"),
        "archive/B-005": item("done", "fifth", "needle archived"),
    }
    for name, text in files.items():
        (d / f"{name}.md").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def listed(capsys, *args):
    assert solo.main(["list", "--quiet", *args]) == 0
    return [ln.split("\t")[0] for ln in capsys.readouterr().out.splitlines()]


def test_list_grep_matches_title_or_body(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert listed(capsys, "--grep", "alpha") == ["B-001"]
    assert solo.main(["list", "--quiet", "--grep", "needle"]) == 0
    assert capsys.readouterr().out == "B-002\tready\tP2\tsecond\n"


def test_list_grep_is_a_case_insensitive_regex_per_line(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert listed(capsys, "--grep", "NEEDLE") == ["B-002"]
    assert listed(capsys, "--grep", "alpha|needle") == ["B-002", "B-001"]
    assert listed(capsys, "--grep", "^the needle is here$") == ["B-002"]
    assert listed(capsys, "--grep", "intro.the") == []


def test_list_grep_ignores_other_front_matter(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert listed(capsys, "--grep", "zebra") == []
    assert listed(capsys, "--grep", "2026-12-08") == []


def test_list_grep_combines_with_filters(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    assert listed(capsys, "--grep", "needle", "--status", "done") == ["B-004"]
    assert listed(capsys, "--grep", "needle", "--all", "--archived") == [
        "B-002",
        "B-004",
        "B-005",
    ]


@pytest.mark.parametrize(
    "args, message",
    [
        (["--grep", "("], "invalid --grep pattern"),
        # not a re.error: the repetition count overflows
        (["--grep", "a{99999999999}"], "invalid --grep pattern"),
        # not a re.error either: incompatible inline flags
        (["--grep", "(?a)(?u)x"], "invalid --grep pattern"),
        (["--grep", "a", "--grep", "b"], "--grep can be given only once"),
    ],
)
@pytest.mark.parametrize("command", ["list", "browse"])
def test_bad_grep_is_an_error(tmp_path, monkeypatch, capsys, command, args, message):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf", "less"})
    install(monkeypatch, fake)
    assert solo.main([command, *args]) != 0
    captured = capsys.readouterr()
    assert message in captured.err
    assert captured.out == ""
    assert fake.calls == []


def test_browse_grep_narrows_the_candidates(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    fake = Fake({"fzf", "less"})
    install(monkeypatch, fake)
    assert solo.main(["browse", "--grep", "needle|alpha", "--status", "ready"]) == 0
    assert fake.calls[0][1]["input"].splitlines() == ["B-002\tready\tP2\tsecond"]


def test_browse_grep_without_fzf_filters_the_list(tmp_path, monkeypatch, capsys):
    make(tmp_path, monkeypatch)
    install(monkeypatch, Fake(set()))
    assert solo.main(["browse", "--grep", "needle"]) != 0
    assert capsys.readouterr().out.splitlines() == ["B-002\tready\tP2\tsecond"]


@pytest.mark.parametrize(
    "skill, state",
    [
        ("idea", "check_dup"),
        ("design-review", "verify"),
        ("triage", "propose"),
        ("full-review", "dedupe"),
    ],
)
def test_duplicate_checks_search_the_body(skill, state):
    text = (SKILLS / skill / "flow.toml").read_text(encoding="utf-8")
    section = text.split(f"[states.{state}]", 1)[1].split("goto", 1)[0]
    assert "deskil solo list --all --archived --grep='" in section
