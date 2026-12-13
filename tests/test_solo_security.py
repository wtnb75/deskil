"""`solo security-signals`: the signals that decide whether the security review runs."""

import pytest
import solo
import solo_config as sc
import solo_security as ss
from solo_helpers import git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def write(repo, rel, text):
    p = repo.work / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def signals(repo, config=""):
    if config:
        write(repo, ".solo/config.toml", config)
        repo.cfg = sc.load_config(repo.work)
    return ss.collect(repo.cfg)


def test_sensitive_path_is_signal_1(repo):
    write(repo, "src/auth/login.py", "x = 1\n")
    s = signals(repo, '[security]\nsensitive_paths = ["src/auth/"]\n')
    assert s.paths == ["src/auth/login.py"]
    assert s.verdict("interactive")[0]


def test_no_config_means_no_signal_1(repo):
    write(repo, "src/auth/login.py", "x = 1\n")
    s = signals(repo)
    assert s.paths == []
    assert s.verdict("interactive") == (False, s.verdict("interactive")[1])


@pytest.mark.parametrize(
    "line",
    [
        "import subprocess",
        "run(cmd, shell=True)",
        "os.system('ls')",
        "eval(x)",
        "import pickle",
        "yaml.load(f)",
        "os.chmod(p, 0o777)",
    ],
)
def test_risky_added_line_is_signal_2(repo, line):
    write(repo, "src/x.py", f"x = 1\n{line}\n")
    s = signals(repo)
    assert s.lines and s.lines[0].startswith("src/x.py:2:")
    assert s.verdict("interactive")[0]


def test_removed_risky_line_is_no_signal(repo):
    git(repo.seed, "checkout", "-q", "main")
    write(repo, "src/x.py", "import subprocess\nx = 1\n")
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", "risky")
    git(repo.work, "push", "-q", "origin", "main")
    git(repo.work, "fetch", "-q", "origin")
    write(repo, "src/x.py", "x = 1\n")
    s = signals(repo)
    assert s.lines == [] and s.changed == 1
    assert s.verdict("loop")[0] is False


def test_edited_tracked_file_reports_the_new_line_number(repo):
    write(repo, "src/x.py", "x = 1\ny = 2\nimport pickle\n")
    s = signals(repo)
    assert s.lines == ["src/x.py:3: pickle"]


@pytest.mark.parametrize(
    "path", ["pyproject.toml", "uv.lock", "requirements-dev.txt", "package.json"]
)
def test_dependency_file_is_signal_3(repo, path):
    write(repo, path, "a\n")
    s = signals(repo)
    assert s.deps == [path]
    assert s.verdict("interactive")[0]


def test_docs_and_tests_only_do_not_run(repo):
    write(repo, "docs/a.md", "use subprocess and eval(x)\n")
    write(repo, "README.md", "shell=True\n")
    write(repo, "tests/test_a.py", "import subprocess\nos.system('x')\n")
    write(repo, "docs/backlog/B-001.md", "eval(\n")
    s = signals(repo, '[security]\nsensitive_paths = ["src/"]\n')
    run, _ = s.verdict("loop")
    assert run is False and s.changed >= 3 and s.lines == []


def test_unreadable_change_runs(repo):
    git(repo.work, "remote", "set-head", "origin", "-d")
    s = ss.collect(repo.cfg)
    assert s.unknown
    assert s.verdict("interactive")[0] and s.verdict("loop")[0]


def test_weak_signal_runs_only_in_loop_mode(repo):
    write(repo, "src/x.py", "f = open(path)\n")
    s = signals(repo)
    assert s.lines == [] and s.weak
    assert s.verdict("interactive")[0] is False
    assert s.verdict("loop")[0] is True


def test_no_changes_skip(repo):
    s = signals(repo)
    assert s.verdict("loop") == (False, "no changed files")


@pytest.mark.parametrize(
    "path,pattern,hit",
    [
        ("src/a/b.py", "src/a/", True),
        ("src/a/b.py", "src/a", True),
        ("src/ab.py", "src/a", False),
        ("src/a/b.py", "src/*.py", True),
        ("x/src/a.py", "**/a.py", True),
        ("src/a.py", "docs/*", False),
        (".github/w.yml", ".github/", True),
        ("src/a.py", "", False),
    ],
)
def test_matches_glob(path, pattern, hit):
    assert ss.matches_glob(path, pattern) is hit


def test_command_prints_the_verdict_last(repo, capsys, monkeypatch):
    write(repo, "src/x.py", "import subprocess\n")
    monkeypatch.chdir(repo.work)
    assert solo.main(["security-signals", "--mode", "loop"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("signal 2 (added line): src/x.py:1")
    assert lines[-1].startswith("run: ")


def test_command_skips_for_a_docs_change(repo, capsys, monkeypatch):
    write(repo, "docs/a.md", "text\n")
    monkeypatch.chdir(repo.work)
    assert solo.main(["security-signals"]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith("skip: ")
