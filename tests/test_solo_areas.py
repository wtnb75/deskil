"""`solo areas`: the review areas of full-review (kinds by path pattern, one area at a time)."""

import tomllib

import pytest
import solo
import solo_areas as sa
import solo_config as sc
from solo_helpers import git, make_repo


@pytest.mark.parametrize(
    "path, kind",
    [
        ("shared/flow/flow.py", "code"),
        ("tests/test_x.py", "code"),
        ("scripts/run.sh", "code"),
        (".github/workflows/ci.yml", "ci-build"),
        ("Taskfile.yml", "ci-build"),
        ("pyproject.toml", "ci-build"),
        ("plugins/solo/.claude-plugin/plugin.json", "ci-build"),
        (".claude-plugin/marketplace.json", "ci-build"),
        ("plugins/solo/skills/impl/SKILL.md", "flow-skill"),
        ("plugins/solo/skills/impl/flow.toml", "flow-skill"),
        ("plugins/solo/skills/full-review/prompts/review-points.md", "flow-skill"),
        ("plugins/solo/agents/reviewer.md", "flow-skill"),
        ("plugins/solo/hooks/hooks.json", "flow-skill"),
        ("README.md", "docs"),
        ("docs/backlog/B-001.md", "docs"),
        ("docs/superpowers/specs/x.md", "docs"),
        (".solo/config.toml", "config-data"),
        (".gitignore", "config-data"),
        ("data/table.json", "config-data"),
        ("assets/logo.png", "unclassified"),
        ("LICENSE", "unclassified"),
    ],
)
def test_kind_comes_from_the_path_table(path, kind):
    assert sa.classify(path) == kind


def test_split_puts_every_file_in_one_area_and_cuts_big_directories():
    files = [f"src/f{i:02d}.py" for i in range(25)] + ["README.md", "LICENSE"]
    areas = sa.split_areas(files)
    assert sorted(f for a in areas for f in a.files) == sorted(files)
    src = [a for a in areas if a.path == "src"]
    assert [len(a.files) for a in src] == [10, 10, 5]
    assert [a.part for a in src] == ["1/3", "2/3", "3/3"]
    assert [a.kind for a in areas if a.files == ["LICENSE"]] == ["unclassified"]


def test_render_round_trips_through_toml():
    data = sa.Areas(
        paths=['a "b"'],
        areas=[
            sa.Area("d\\x", "code", ['d\\x/q"1.py'], status="skipped", reason="r\n")
        ],
    )
    raw = tomllib.loads(sa.render(data))
    assert raw["paths"] == ['a "b"']
    assert raw["area"][0]["files"] == ['d\\x/q"1.py']
    assert raw["area"][0]["reason"] == "r\n"


@pytest.fixture
def repo(tmp_path):
    r = make_repo(tmp_path)
    (r.work / "README.md").write_text("hi\n", encoding="utf-8")
    (r.work / "LICENSE").write_text("mit\n", encoding="utf-8")
    git(r.work, "add", "-A")
    r.cfg = sc.load_config(r.work)
    return r


def run(repo, monkeypatch, *argv):
    monkeypatch.chdir(repo.work)
    return solo.main(["areas", *argv])


def test_build_covers_every_tracked_file(repo, monkeypatch, capsys):
    assert run(repo, monkeypatch, "build") == 0
    out = capsys.readouterr().out
    assert out.startswith("areas: ")
    data = sa.load(repo.cfg)
    tracked = git(repo.work, "ls-files").split()
    assert sorted(f for a in data.areas for f in a.files) == sorted(tracked)
    assert (repo.work / ".solo/cache/full-review-areas.toml").is_file()
    assert any(a.kind == "unclassified" and a.files == ["LICENSE"] for a in data.areas)


def test_build_with_paths_keeps_only_those_files(repo, monkeypatch):
    assert run(repo, monkeypatch, "build", "src") == 0
    data = sa.load(repo.cfg)
    assert [f for a in data.areas for f in a.files] == ["src/x.py"]
    assert data.paths == ["src"]


@pytest.mark.parametrize("bad", ["/etc", "../x", "nothing-here"])
def test_build_refuses_bad_paths(repo, monkeypatch, capsys, bad):
    assert run(repo, monkeypatch, "build", bad) == 1
    assert "solo:" in capsys.readouterr().err


def test_build_empties_the_notes_of_an_earlier_run(repo, monkeypatch):
    notes = repo.work / ".solo/cache/full-review-notes.md"
    assert run(repo, monkeypatch, "build") == 0
    assert notes.read_text(encoding="utf-8") == sa.NOTES_HEADING
    notes.write_text("an earlier run\n", encoding="utf-8")
    assert run(repo, monkeypatch, "build") == 0
    assert notes.read_text(encoding="utf-8") == sa.NOTES_HEADING


def test_build_refuses_a_symlinked_notes_file(repo, monkeypatch, capsys, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    cache = repo.work / ".solo/cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "full-review-notes.md").symlink_to(outside)
    assert run(repo, monkeypatch, "build") == 1
    assert "symlink" in capsys.readouterr().err
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert not (cache / "full-review-areas.toml").exists()


def test_areas_before_build_say_so(repo, monkeypatch, capsys):
    assert run(repo, monkeypatch, "next") == 1
    assert "areas build" in capsys.readouterr().err


def test_check_fails_until_every_area_is_closed(repo, monkeypatch, capsys):
    run(repo, monkeypatch, "build")
    total = len(sa.load(repo.cfg).areas)
    capsys.readouterr()
    for n in range(total):
        assert run(repo, monkeypatch, "check") == 1
        assert f"remaining: {total - n}" in capsys.readouterr().out
        assert run(repo, monkeypatch, "next") == 0
        assert f"area {n + 1}/{total}" in capsys.readouterr().out
        assert run(repo, monkeypatch, "check") == 1  # an open area is not closed
        capsys.readouterr()
        assert run(repo, monkeypatch, "done") == 0
        assert f"remaining: {total - n - 1}" in capsys.readouterr().out
    assert run(repo, monkeypatch, "check") == 0
    assert "remaining: 0" in capsys.readouterr().out
    assert run(repo, monkeypatch, "next") == 0
    assert "no area is left" in capsys.readouterr().out


def test_next_shows_the_open_area_again_and_done_needs_an_open_area(
    repo, monkeypatch, capsys
):
    run(repo, monkeypatch, "build")
    assert run(repo, monkeypatch, "done") == 1  # nothing opened yet
    assert "areas next" in capsys.readouterr().err
    run(repo, monkeypatch, "next")
    first = capsys.readouterr().out
    run(repo, monkeypatch, "next")
    again = capsys.readouterr().out
    assert first.splitlines()[:2] == again.splitlines()[:2]
    assert sum(a.status == "active" for a in sa.load(repo.cfg).areas) == 1


def cache_file(repo, text):
    path = repo.work / ".solo" / "cache" / "skip-reason.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_skip_reads_the_reason_from_a_cache_file_as_data(repo, monkeypatch, capsys):
    run(repo, monkeypatch, "build")
    run(repo, monkeypatch, "next")
    cache_file(repo, """$(touch pwned) `id` "q" 'a'\nsecond line\n""")
    capsys.readouterr()
    assert (
        run(repo, monkeypatch, "skip", "--reason-file", ".solo/cache/skip-reason.txt")
        == 0
    )
    capsys.readouterr()
    assert run(repo, monkeypatch, "report") == 0
    out = capsys.readouterr().out
    assert """skipped: $(touch pwned) `id` "q" 'a' second line""" in out
    assert not (repo.work / "pwned").exists()


@pytest.mark.parametrize(
    "where, text, error",
    [
        ("outside", "binary file", "must be inside .solo/cache/"),
        ("cache", "token ghp_" + "a" * 36, "looks like it holds a secret"),
    ],
)
def test_skip_refuses_a_reason_file_it_must_not_read(
    repo, monkeypatch, capsys, tmp_path, where, text, error
):
    run(repo, monkeypatch, "build")
    run(repo, monkeypatch, "next")
    if where == "outside":
        path = tmp_path / "reason.txt"
        path.write_text(text, encoding="utf-8")
    else:
        path = cache_file(repo, text)
    capsys.readouterr()
    assert run(repo, monkeypatch, "skip", "--reason-file", str(path)) == 1
    captured = capsys.readouterr()
    assert error in captured.err
    assert text not in captured.out + captured.err
    areas = sa.load(repo.cfg).areas
    assert [a.status for a in areas if a.status != "pending"] == ["active"]
    assert not any(a.reason for a in areas)


@pytest.mark.parametrize(
    "options", [[], ["--reason", "x", "--reason-file", ".solo/cache/r.txt"]]
)
def test_skip_takes_exactly_one_of_reason_and_reason_file(repo, monkeypatch, options):
    assert run(repo, monkeypatch, "skip", *options) == 2


def test_skip_needs_a_reason_and_report_lists_it(repo, monkeypatch, capsys):
    run(repo, monkeypatch, "build")
    run(repo, monkeypatch, "next")
    capsys.readouterr()
    assert run(repo, monkeypatch, "skip", "--reason", " ") == 1
    assert "needs a reason (--reason-file)" in capsys.readouterr().err
    assert run(repo, monkeypatch, "skip", "--reason", "binary file") == 0
    run(repo, monkeypatch, "next")
    run(repo, monkeypatch, "done")
    capsys.readouterr()
    assert run(repo, monkeypatch, "report") == 0
    out = capsys.readouterr().out
    assert "read: 1 of " in out
    assert "skipped: binary file" in out
    assert "not reached" in out  # the areas that were never opened
    assert "unclassified files: 1" in out and "LICENSE" in out
