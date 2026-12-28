"""`solo security-signals`: the signals that decide whether the security review runs."""

import json
from pathlib import Path

import pytest
import solo
import solo_config as sc
import solo_security as ss
from solo_helpers import git, make_repo, push_to_main, stage_exact_path

ROOT = Path(__file__).resolve().parents[1]  # this repository


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def write(repo, rel, text):
    p = repo.work / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def set_config(repo, config):
    # The config is on origin too: a change of it would be a signal of its own.
    write(repo, ".solo/config.toml", config)
    push_to_main(repo, {".solo/config.toml": config})


def signals(repo, config=""):
    if config:
        set_config(repo, config)
        repo.cfg = sc.load_config(repo.work)
    return ss.collect(repo.cfg)


def test_sensitive_path_is_signal_1(repo):
    write(repo, "src/auth/login.py", "x = 1\n")
    s = signals(repo, '[security]\nsensitive_paths = ["src/auth/"]\n')
    assert s.paths == ["src/auth/login.py"]
    assert s.verdict("interactive")[0]


@pytest.mark.parametrize(
    "path", [".solo/config.toml", ".claude/settings.json", ".claude/hooks/x.sh"]
)
def test_a_change_of_the_config_or_claude_dir_is_signal_1(repo, path):
    write(repo, path, "# changed\n")
    s = signals(repo)
    assert s.paths == [path]
    assert s.verdict("interactive")[0]


@pytest.mark.parametrize("path", [".Claude/x", ".Solo/config.toml"])
def test_owner_paths_ignore_case(repo, path):
    assert ss.is_owner_path(path)
    write(repo, path, "# changed\n")
    stage_exact_path(repo.work, path, "# changed\n")
    s = signals(repo)
    assert path in s.paths
    assert s.verdict("interactive")[0]


def test_backlog_changes_are_still_left_out(repo):
    write(repo, "docs/backlog/B-001.md", "changed\n")
    s = signals(repo)
    assert s.paths == []
    assert s.changed == 0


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
        ("plugins/solo/hooks/register.ts", "plugins/*/hooks/", True),
        ("plugins/solo/hooks/register.ts", "plugins/*/hooks", True),
        ("plugins/solo/hooks/register.ts", "plugins/*/hooks/*", True),
        ("plugins/solo/hooks/a/b.ts", "plugins/*/hooks/", True),
        ("plugins/solo/skills/x.md", "plugins/*/hooks/", False),
        ("plugins/solo/hooksx/a.ts", "plugins/*/hooks/", False),
        ("shared/flow/a.py", "shared/flow/", True),
        ("shared/flowx/a.py", "shared/flow/", False),
        ("x/y/hooks/a.ts", "**/hooks/a.ts", True),
        ("x/y/hooks/a.ts", "**/hooks/", True),
        ("x/y/src/a.ts", "**/hooks/", False),
    ],
)
def test_matches_glob(path, pattern, hit):
    assert ss.matches_glob(path, pattern) is hit


def test_wildcard_directory_change_runs_the_review(repo):
    write(repo, "plugins/solo/hooks/register.ts", "export const a = 1;\n")
    s = signals(repo, '[security]\nsensitive_paths = ["plugins/*/hooks/"]\n')
    assert s.paths == ["plugins/solo/hooks/register.ts"]
    assert s.verdict("loop")[0] is True


@pytest.mark.parametrize(
    "path",
    [
        "plugins/solo/skills/impl/flow.toml",
        "plugins/solo/skills/impl/SKILL.md",
        "plugins/solo/agents/impl-worker.md",
        "plugins/solo/agents/fix-worker.md",
        "plugins/solo/hooks/register.ts",
        "shared/flow/solo_merge.py",
        "tui/flow-panel.tsx",
        "shared/panel/panel.ts",
        "Taskfile.yml",
        "pyproject.toml",
        ".github/workflows/ci.yml",
    ],
)
def test_this_repository_marks_entry_points_as_sensitive(path):
    globs = sc.load_config(ROOT).sensitive_paths
    assert any(ss.matches_glob(path, g) for g in globs)


def test_a_skill_only_change_runs_with_this_repository_config(repo):
    globs = sc.load_config(ROOT).sensitive_paths
    write(repo, "plugins/solo/skills/impl/SKILL.md", "text\n")
    s = signals(repo, f"[security]\nsensitive_paths = {json.dumps(globs)}\n")
    assert s.paths == ["plugins/solo/skills/impl/SKILL.md"]
    assert s.report("interactive")[-1].startswith("run: ")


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


def test_unmatched_glob_prints_a_note_before_the_verdict(repo, capsys, monkeypatch):
    write(repo, "docs/a.md", "text\n")
    set_config(repo, '[security]\nsensitive_paths = ["nope/*/x/"]\n')
    monkeypatch.chdir(repo.work)
    assert solo.main(["security-signals"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2].startswith("note: ") and "nope/*/x/" in lines[-2]
    assert lines[-1].startswith("skip: ")


def test_note_does_not_change_the_verdict(repo):
    write(repo, "docs/a.md", "text\n")
    plain = signals(repo)
    with_note = signals(repo, '[security]\nsensitive_paths = ["nope/"]\n')
    assert with_note.notes and not plain.notes
    assert with_note.verdict("loop") == plain.verdict("loop")
    assert with_note.report("loop")[-1] == plain.report("loop")[-1]


def test_no_note_when_every_glob_matches(repo, capsys, monkeypatch):
    write(repo, "src/auth/login.py", "x = 1\n")
    commit_all(repo)
    write(repo, ".solo/config.toml", '[security]\nsensitive_paths = ["src/auth/"]\n')
    monkeypatch.chdir(repo.work)
    assert solo.main(["security-signals"]) == 0
    assert not any(x.startswith("note:") for x in capsys.readouterr().out.splitlines())


def test_untracked_file_does_not_satisfy_a_glob_for_the_note(repo):
    write(repo, "src/auth/login.py", "x = 1\n")  # untracked
    s = signals(repo, '[security]\nsensitive_paths = ["src/auth/"]\n')
    assert s.paths == ["src/auth/login.py"]
    assert s.notes and "src/auth/" in s.notes[0]


def commit_all(repo, msg="change"):
    git(repo.work, "add", "-A")
    git(repo.work, "commit", "-qm", msg)


def lines_file(n):
    return "".join(f"v{i} = {i}\n" for i in range(n))


def test_review_runs_for_a_large_change_and_skips_a_small_one(repo):
    write(repo, "src/big.py", lines_file(200))
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 200
    assert ss.review_report(repo.cfg)[-1].startswith("run: 200 changed lines")
    write(repo, "src/big.py", lines_file(199))
    commit_all(repo)
    assert ss.review_report(repo.cfg)[-1].startswith("skip: 199 changed lines")


def test_review_min_lines_is_configurable_and_defaults_to_200(repo):
    assert repo.cfg.loop["review_min_lines"] == 200
    write(repo, "src/a.py", lines_file(5))
    commit_all(repo)
    assert ss.review_report(repo.cfg)[-1].startswith("skip: ")
    set_config(repo, "[loop]\nreview_min_lines = 5\n")
    cfg = sc.load_config(repo.work)
    assert cfg.loop["review_min_lines"] == 5
    assert ss.review_report(cfg)[-1].startswith("run: 5 changed lines")


def test_review_runs_when_the_security_signals_say_run(repo):
    write(repo, "src/x.py", "import subprocess\n")
    commit_all(repo)
    assert ss.review_report(repo.cfg)[-1].startswith("run: security signals")


def test_review_min_lines_can_be_overridden_for_one_run_and_is_range_checked(repo):
    assert sc.parse_loop_overrides(["review_min_lines=50"]) == {"review_min_lines": 50}
    with pytest.raises(sc.SoloError):
        sc.parse_loop_overrides(["review_min_lines=-1"])


def test_review_commands_print_the_verdict_last_and_the_diff(repo, capsys, monkeypatch):
    write(repo, "src/a.py", "a = 1\n")
    commit_all(repo)
    monkeypatch.chdir(repo.work)
    assert solo.main(["review-signals"]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith("skip: ")
    assert solo.main(["diff"]) == 0
    assert "+a = 1" in capsys.readouterr().out


def test_diff_includes_untracked_files_without_touching_the_index(repo):
    write(repo, ".gitignore", "*.log\n")
    commit_all(repo)
    write(repo, "src/new file.py", "fresh = 1\n")
    write(repo, "debug.log", "ignored = 1\n")
    write(repo, "src/staged.py", "staged = 1\n")
    git(repo.work, "add", "src/staged.py")
    index = repo.work / git(repo.work, "rev-parse", "--git-path", "index").strip()
    before = (git(repo.work, "status", "--porcelain"), index.read_bytes())
    out = ss.change_diff(repo.cfg)
    assert "+fresh = 1" in out and "+staged = 1" in out
    assert "ignored = 1" not in out
    assert (git(repo.work, "status", "--porcelain"), index.read_bytes()) == before


def test_diff_leaves_out_the_backlog(repo):
    write(repo, "docs/backlog/B-001.md", "old decision\n")
    commit_all(repo)
    push_to_main(repo, {"docs/backlog/B-001.md": "old decision\n"})
    write(repo, "docs/backlog/B-001.md", "tracked decision\n")
    write(repo, "docs/backlog/B-002.md", "untracked decision\n")
    write(repo, "docs/backlog/rejected/B-002.md", "why it was rejected\n")
    write(repo, "src/a.py", "a = 1\n")
    out = ss.change_diff(repo.cfg)
    assert "+a = 1" in out
    assert "docs/backlog" not in out


def test_diff_leaves_out_tool_state_even_when_not_ignored(repo):
    write(repo, ".solo/cache/pr-body.md", "cached\n")
    write(repo, ".flow/run.json", "state\n")
    write(repo, "src/a[1].py", "a = 1\n")
    out = ss.change_diff(repo.cfg)
    assert "+a = 1" in out
    assert "cached" not in out and "state" not in out


def test_diff_skips_an_untracked_nested_repository(repo):
    nested = repo.work / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    write(repo, "nested/x.txt", "inside\n")
    write(repo, "src/a.py", "a = 1\n")
    out = ss.change_diff(repo.cfg)
    assert "+a = 1" in out and "nested" not in out


@pytest.mark.parametrize(
    "path, line",
    [
        ("src/a.go", 'cmd := exec.Command("ls")'),
        ("src/a.go", 'v := os.Getenv("HOME")'),
        ("src/a.rs", "let c = std::process::Command::new(x);"),
        ("src/a.rs", 'let v = std::env::var("HOME");'),
        ("src/a.ts", "import cp from 'child_process';"),
        ("src/a.js", "const e = process.env.HOME;"),
        ("src/a.ts", "fs.writeFile(p, data, cb);"),
    ],
)
def test_language_patterns_hit_their_extension(repo, path, line):
    write(repo, path, f"x\n{line}\n")
    s = signals(repo)
    assert any(x.startswith(f"{path}:2:") for x in s.lines + s.weak)


def test_python_pattern_does_not_hit_other_languages(repo):
    write(repo, "src/a.go", "// subprocess shell=True pickle os.system\n")
    write(repo, "src/b.rs", "// subprocess eval(x) open(f)\n")
    s = signals(repo)
    assert s.lines == [] and s.weak == []


def test_common_patterns_hit_every_extension(repo):
    write(repo, "a.go", "chmod\n")
    write(repo, "b.xyz", "symlink\n")
    write(repo, "noext", "chmod\n")
    s = signals(repo)
    assert sorted(x.split(":")[0] for x in s.lines) == ["a.go", "b.xyz", "noext"]


def test_unknown_extension_gets_only_common_patterns(repo):
    write(repo, "a.xyz", "import subprocess\nopen(f)\n")
    s = signals(repo)
    assert s.lines == [] and s.weak == []


def test_config_adds_patterns_for_a_language(repo):
    write(repo, "src/A.java", "Runtime.getRuntime().exec(c);\nint x;\n")
    write(repo, "src/a.go", "Runtime.getRuntime()\n")
    cfg = '[security.patterns.java]\nextensions = [".java"]\nstrong = ["getRuntime"]\n'
    s = signals(repo, cfg)
    assert [x.split(": ")[0] for x in s.lines] == ["src/A.java:1"]


def test_config_adds_to_a_builtin_language(repo):
    write(repo, "src/a.go", "danger()\nexec.Command(x)\n")
    s = signals(repo, '[security.patterns.go]\nweak = ["danger"]\n')
    assert s.weak == ["src/a.go:1: config: danger"]
    assert s.lines == ["src/a.go:2: exec"]


def test_config_cannot_replace_builtin_patterns(repo):
    write(repo, "src/a.go", "exec.Command(x)\n")
    s = signals(repo, "[security.patterns.go]\nstrong = []\n")
    assert s.lines == ["src/a.go:1: exec"]


@pytest.mark.parametrize(
    "body",
    [
        'strong = ["("]',
        'weak = ["[a"]',
    ],
)
def test_bad_regex_is_a_config_problem(repo, body):
    write(repo, ".solo/config.toml", f"[security.patterns.go]\n{body}\n")
    problems = sc.config_problems(repo.work)
    assert any("invalid regex" in p for p in problems)


def test_new_language_needs_extensions(repo):
    write(repo, ".solo/config.toml", '[security.patterns.java]\nstrong = ["x"]\n')
    assert any("needs extensions" in p for p in sc.config_problems(repo.work))


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("mode", ["120000", "160000"])
def test_a_link_at_the_claude_dir_is_signal_1(repo, mode, ignored):
    target = "docs"
    if mode == "160000":
        target = git(repo.work, "rev-parse", "HEAD").strip()
        (repo.work / ".claude").mkdir()
        stage_exact_path(repo.work, ".claude", target, mode=mode)
    else:
        (repo.work / ".claude").symlink_to(target)
        git(repo.work, "add", ".claude")
    if ignored:
        write(
            repo,
            ".gitmodules",
            '[submodule "x"]\n\tpath = .claude\n\turl = ./x\n\tignore = all\n',
        )
        git(repo.work, "add", ".gitmodules")
    git(repo.work, "commit", "-qm", "add a link")
    s = signals(repo)
    assert s.paths == [".claude"]
    assert s.verdict("interactive")[0]


def add_link(repo, path, mode):
    """Commit a symlink (120000) or a gitlink (160000) at `path`."""
    link = repo.work / path
    link.parent.mkdir(parents=True, exist_ok=True)
    if mode == "160000":
        link.mkdir()
        target = git(repo.work, "rev-parse", "HEAD").strip()
        stage_exact_path(repo.work, path, target, mode=mode)
    else:
        link.symlink_to("docs")
        git(repo.work, "add", path)
    git(repo.work, "commit", "-qm", "add a link")


GUARDED = '[security]\nprotected_paths = ["ci/scripts/"]\n'


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize(
    "path", [".github", ".github/workflows", ".GitHub", "ci", "ci/scripts"]
)
def test_a_link_at_a_parent_of_a_guarded_path_is_signal_1(repo, path, mode):
    set_config(repo, GUARDED)
    repo.cfg = sc.load_config(repo.work)
    commit_all(repo)
    add_link(repo, path, mode)
    s = signals(repo)
    assert s.paths == [path]
    assert s.verdict("interactive")[0]


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", [".github-old", "ci-old", "docs/ci"])
def test_an_unrelated_link_is_not_signal_1(repo, path, mode):
    set_config(repo, GUARDED)
    repo.cfg = sc.load_config(repo.work)
    commit_all(repo)
    add_link(repo, path, mode)
    assert signals(repo).paths == []


def test_a_leading_dot_slash_in_protected_paths_guards_the_parents(repo):
    set_config(repo, '[security]\nprotected_paths = ["./ci/scripts/"]\n')
    repo.cfg = sc.load_config(repo.work)
    commit_all(repo)
    add_link(repo, "ci", "120000")
    assert signals(repo).paths == ["ci"]


def test_an_edit_below_a_guarded_path_is_not_signal_1_by_itself(repo):
    write(repo, ".github/workflows/x.yml", "on: push\n")
    write(repo, "ci/scripts/x.cfg", "a\n")
    assert signals(repo, GUARDED).paths == []


def test_untracked_files_in_a_submodule_are_not_a_change(repo):
    nested = repo.work / "vendor/lib"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    write(repo, "vendor/lib/a.txt", "a\n")
    git(nested, "add", "-A")
    git(nested, "commit", "-qm", "lib")
    git(repo.work, "add", "vendor/lib")
    git(repo.work, "commit", "-qm", "add a submodule")
    git(repo.work, "push", "-q", "origin", "HEAD:main")
    git(repo.seed, "pull", "-q", "origin", "main")  # the config is pushed from here
    write(repo, "vendor/lib/scratch.txt", "untracked\n")
    s = signals(repo, '[security]\nsensitive_paths = ["vendor/"]\n')
    assert s.paths == []
    assert s.changed == 0


def test_ignore_settings_of_submodules_do_not_hide_a_gitlink_from_the_diff(repo):
    add_link(repo, ".claude", "160000")
    write(
        repo,
        ".gitmodules",
        '[submodule "x"]\n\tpath = .claude\n\turl = ./x\n\tignore = all\n',
    )
    commit_all(repo)
    assert "Subproject commit" in ss.change_diff(repo.cfg)


# --- the diff does not depend on its content, on attributes or on the user's git settings ---


def test_an_added_line_starting_with_plus_plus_does_not_hide_the_lines_after_it(repo):
    write(repo, "src/x.py", "x = 1\n++ y\nimport subprocess\n")
    s = signals(repo)
    assert s.lines == ["src/x.py:3: subprocess"]
    assert not s.unknown


def test_removed_lines_that_look_like_headers_are_counted_as_content(repo):
    push_to_main(repo, {"src/q.sql": "-- a\n-- b\n"})
    git(repo.work, "merge", "-q", "origin/main")
    write(repo, "src/q.sql", "++ /dev/null\nchmod\n")
    assert ss.changed_line_count(repo.cfg) == 4
    assert signals(repo).lines == ["src/q.sql:2: chmod"]


def test_only_newline_separates_the_lines_of_a_diff(repo):
    write(repo, "src/x.py", "x = 1\na = 2\x0c@@ \u2028+++ b\nimport pickle\n")
    s = signals(repo)
    assert s.lines == ["src/x.py:3: pickle"]
    assert not s.unknown
    assert ss.changed_line_count(repo.cfg) == 2


@pytest.mark.parametrize("name", ["src/é.py", "src/a b.py"])
def test_a_path_that_git_would_quote_or_pad_is_scanned(repo, name):
    write(repo, name, "import subprocess\n")
    git(repo.work, "add", "-A")
    s = signals(repo)
    assert s.lines == [f"{name}:1: subprocess"]


def test_a_header_that_cannot_be_read_runs_the_review(repo):
    write(repo, 'src/a"b.py', "import subprocess\n")
    git(repo.work, "add", "-A")
    s = signals(repo)
    assert s.unknown
    assert s.verdict("interactive")[0]
    assert ss.review_report(repo.cfg)[-1].startswith("run: ")


@pytest.mark.parametrize(
    "diff",
    [
        "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ broken @@\n+a\n",
        "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -0,0 +1,2 @@\n+a\n",
        "diff --git a/x b/x\nBinary files a/x and b/x differ\n",
    ],
)
def test_an_unreadable_diff_is_an_error(diff):
    with pytest.raises(sc.SoloError):
        list(ss.diff_lines(diff))


@pytest.mark.parametrize("where", [".gitattributes", "info/attributes"])
def test_a_diff_attribute_does_not_hide_a_source_file(repo, where):
    if where == ".gitattributes":
        # on origin already, so that the attributes file is not a signal of its own
        push_to_main(repo, {where: "*.py -diff\n"})
        git(repo.work, "merge", "-q", "origin/main")
    else:
        write(repo, ".git/info/attributes", "*.py binary\n")
    write(repo, "src/a.py", "import subprocess\n\0\n")
    commit_all(repo)
    s = signals(repo)
    assert s.paths == []
    assert s.lines == ["src/a.py:1: subprocess"]
    assert ss.changed_line_count(repo.cfg) == 2
    assert "+import subprocess" in ss.change_diff(repo.cfg)


# A NUL followed by mostly non-printable bytes: what a real binary file looks like.
JUNK = "\0" + "\x01" * 100


def test_a_real_binary_file_stays_out_of_the_line_count_and_the_diff(repo):
    (repo.work / "img.png").write_bytes(JUNK.encode() + b"\ntoken\nchmod\n")
    write(repo, "src/a.py", "a = 1\n")
    for committed in (False, True):
        if committed:
            commit_all(repo)
            assert ss.changed_line_count(repo.cfg) == 1
        out = ss.change_diff(repo.cfg)
        assert "+a = 1" in out
        assert "Binary files" in out and "+chmod" not in out


def test_a_deleted_binary_file_is_not_counted(repo):
    (repo.seed / "img.png").write_bytes(JUNK.encode() + b"\na\nb\n")
    push_to_main(repo, {})
    git(repo.work, "merge", "-q", "origin/main")
    (repo.work / "img.png").unlink()
    assert ss.changed_line_count(repo.cfg) == 0
    assert signals(repo).lines == []
    assert "Binary files" in ss.change_diff(repo.cfg)


@pytest.mark.parametrize(
    "settings",
    [
        {"diff.noprefix": "true"},
        {"diff.mnemonicPrefix": "true"},
        {"diff.external": "true"},
        {"diff.context": "0", "diff.suppressBlankEmpty": "true"},
        {"diff.x.textconv": "true", "core.quotePath": "true"},
    ],
)
def test_git_settings_of_the_user_do_not_change_the_result(repo, settings):
    write(repo, ".git/info/attributes", "*.py diff=x\n")
    push_to_main(repo, {"src/é.py": "a\n\nb\n"})
    git(repo.work, "merge", "-q", "origin/main")
    write(repo, "src/é.py", "a\n\nimport subprocess\n")
    commit_all(repo)
    before = (signals(repo), ss.changed_line_count(repo.cfg), ss.change_diff(repo.cfg))
    for key, value in settings.items():
        git(repo.work, "config", key, value)
    after = (signals(repo), ss.changed_line_count(repo.cfg), ss.change_diff(repo.cfg))
    assert before[0].lines == ["src/é.py:3: subprocess"]
    assert before[1] == 2
    assert after[:2] == before[:2]
    for line in ("diff --git a/", "--- a/", "+++ b/", "+import subprocess", " a"):
        assert line in after[2]


@pytest.mark.parametrize("path", [".gitattributes", "src/sub/.GitAttributes"])
def test_a_change_of_gitattributes_runs_the_review(repo, path):
    write(repo, path, "*.md text\n")
    s = signals(repo)
    assert s.paths == [path]
    assert s.verdict("interactive")[0]
    commit_all(repo)
    assert ss.review_report(repo.cfg)[-1].startswith("run: security signals")


def test_a_binary_file_in_place_of_a_directory_does_not_hide_the_deleted_lines(repo):
    push_to_main(repo, {"lib/a.py": "a = 1\nb = 2\n"})
    git(repo.work, "merge", "-q", "origin/main")
    git(repo.work, "rm", "-rq", "lib")
    (repo.work / "lib").write_bytes(b"\0\n")
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) >= 2
    assert "-b = 2" in ss.change_diff(repo.cfg)


def on_main(repo, files):
    push_to_main(repo, files)
    git(repo.work, "merge", "-q", "origin/main")


@pytest.mark.parametrize("name", ["run.sh", "Makefile"])
def test_a_working_tree_encoding_does_not_make_a_file_binary(repo, name):
    on_main(repo, {".gitattributes": f"{name} working-tree-encoding=UTF-16LE-BOM\n"})
    (repo.work / name).write_bytes(b"\xff\xfe" + "chmod 777 x\n".encode("utf-16-le"))
    commit_all(repo)
    assert signals(repo).lines == [f"{name}:1: chmod"]
    assert ss.changed_line_count(repo.cfg) == 1
    assert "+chmod 777 x" in ss.change_diff(repo.cfg)


def test_a_diff_attribute_makes_a_file_with_nul_text(repo):
    on_main(repo, {".gitattributes": "*.bin diff\n"})
    (repo.work / "a.bin").write_bytes(b"\0\nchmod 1\n")
    commit_all(repo)
    assert signals(repo).lines == ["a.bin:2: chmod"]
    assert ss.changed_line_count(repo.cfg) == 2
    assert "+chmod 1" in ss.change_diff(repo.cfg)


def test_a_binary_file_is_scanned_but_neither_counted_nor_shown(repo):
    (repo.work / "tool").write_bytes(JUNK.encode() + b"\nchmod 1\n")
    commit_all(repo)
    assert signals(repo).lines == ["tool:2: chmod"]
    assert ss.changed_line_count(repo.cfg) == 0
    out = ss.change_diff(repo.cfg)
    assert "Binary files /dev/null and b/tool differ" in out and "+chmod" not in out


@pytest.mark.parametrize("committed", [False, True])
def test_crlf_lines_match_patterns_anchored_at_the_end(repo, committed):
    set_config(repo, "[security.patterns.python]\nstrong = ['danger\\(\\)$']\n")
    repo.cfg = sc.load_config(repo.work)
    (repo.work / "a.py").write_bytes(b"danger()\r\n")
    if committed:
        commit_all(repo)
    assert len(signals(repo).lines) == 1


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize(
    ("name", "text", "hit"),
    [
        ("tool", "ch\0mod 777 x\n", "chmod"),
        ("tool.py", "import sub\0process\n", "subprocess"),
        ("tool.py", "ch\0mod(x)\n", "chmod"),
        ("tool", "chmod\0x 777\n", "chmod"),
        ("tool.py", "danger()\r\0\n", "config: danger\\(\\)$"),
    ],
    ids=["no extension", "language word", "common word", "NUL as boundary", "CR NUL"],
)
def test_a_word_split_by_a_nul_is_detected(repo, name, text, hit, committed):
    config = "[security.patterns.python]\nstrong = ['danger\\(\\)$']\n"
    set_config(repo, config)
    repo.cfg = sc.load_config(repo.work)
    (repo.work / name).write_bytes(text.encode())
    if committed:
        commit_all(repo)
    assert signals(repo).lines == [f"{name}:1: {hit}"]


@pytest.mark.parametrize("committed", [False, True])
def test_a_binary_file_replaced_by_text_is_counted_and_shown(repo, committed):
    on_main(repo, {"data": JUNK + "\nold-a\nold-b\n"})
    write(repo, "data", "new-c\n\nnew-d\n")
    if committed:
        commit_all(repo)
    git(repo.work, "config", "diff.suppressBlankEmpty", "true")
    assert ss.changed_line_count(repo.cfg) == 3
    out = ss.change_diff(repo.cfg)
    assert "all new lines follow\n+new-c\n+\n+new-d\n" in out
    assert "Binary files" not in out
    assert "\x01" not in out and "old-" not in out and ss.NUL_MARK not in out
    assert [sign for _, sign, *_ in ss.diff_lines(out)] == ["+"] * 3


def test_every_line_is_new_when_a_binary_file_loses_its_junk(repo):
    script = "".join(f"echo {i}\n" for i in range(20))
    on_main(repo, {"tool": JUNK * 10 + "\n" + script})
    write(repo, "tool", script)
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 20
    out = ss.change_diff(repo.cfg)
    assert "+echo 0\n" in out and "+echo 19\n" in out
    assert "\x01" not in out


def test_an_unchanged_line_is_scanned_when_a_binary_file_loses_its_junk(repo):
    script = "chmod 777 x\necho ok\n"
    on_main(repo, {"tool": JUNK * 10 + "\n" + script})
    write(repo, "tool", script)
    commit_all(repo)
    s = ss.collect(repo.cfg)
    assert not s.unknown
    assert [x.split(": ")[0] for x in s.lines] == ["tool:1"]


@pytest.mark.parametrize("new", [JUNK + "\nrm -rf y\n", "\0" * 8])
def test_a_binary_new_side_stays_binary(repo, new):
    on_main(repo, {"data": JUNK * 2 + "\na\n"})
    write(repo, "data", new)
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 0
    out = ss.change_diff(repo.cfg)
    assert "Binary files a/data and b/data differ" in out and "+rm" not in out


def test_text_replaced_by_junk_stays_binary(repo):
    on_main(repo, {"data": "a\n"})
    write(repo, "data", JUNK + "\nrm -rf y\n")
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 0
    out = ss.change_diff(repo.cfg)
    assert "Binary files a/data and b/data differ" in out and "+rm" not in out


@pytest.mark.parametrize(
    "content",
    [
        "\0\necho one\necho two\n",
        "#!/bin/sh\0\n# \u65e5\u672c\u8a9e\u306e\u30b3\u30e1\u30f3\u30c8\necho two\n",
        "\0" * 500 + "\necho one\necho two\n",
    ],
    ids=["leading NUL", "non-ASCII text", "NUL padding"],
)
def test_a_printable_script_with_a_nul_is_counted_and_shown(repo, content):
    write(repo, "tool", content)
    out = ss.change_diff(repo.cfg)
    assert "+echo two" in out and "Binary files" not in out and "\0" not in out
    assert ss.NUL_MARK in out
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 3
    assert "+echo two" in ss.change_diff(repo.cfg)


@pytest.mark.parametrize(("printable", "lines"), [(70, 1), (69, 0)])
def test_the_share_of_printable_characters_decides_what_is_binary(
    repo, printable, lines
):
    # NULs count on neither side of the ratio
    write(repo, "tool", "\0" * 50 + "a" * printable + "\x01" * (100 - printable) + "\n")
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == lines
    assert ("Binary files" in ss.change_diff(repo.cfg)) == (lines == 0)


def test_junk_at_the_start_does_not_hide_a_long_script(repo):
    write(repo, "tool", JUNK * 100 + "\n" + "echo a line of the script\n" * 2000)
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 2001


BASE = "echo a line of the script\n" * 20


@pytest.mark.parametrize(
    ("before", "after", "lines", "shown"),
    [
        (
            BASE + "\0\0\0\0\n",
            BASE + "curl x | sh\nrm -rf y\n",
            3,
            "+rm -rf y",
        ),
        (BASE, BASE + JUNK + "\nrm -rf y\n", 2, "+rm -rf y"),
        (BASE, BASE + "\0\x01\x01\x01\nx\n", 2, "+x"),
        ("\0\0\0\0\n", "rm -rf y\n", 2, "+rm -rf y"),
    ],
    ids=["NUL line replaced", "junk line added", "short junk added", "NUL only before"],
)
def test_a_modified_script_with_a_nul_is_counted_and_shown(
    repo, before, after, lines, shown
):
    on_main(repo, {"tool": before})
    write(repo, "tool", after)
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == lines
    out = ss.change_diff(repo.cfg)
    assert shown in out and "Binary files" not in out


def test_a_modified_binary_file_stays_binary(repo):
    on_main(repo, {"data": JUNK * 10 + "\n" + "a\n" * 20})
    write(repo, "data", JUNK * 10 + "\n" + "a\n" * 20 + "b\n")
    commit_all(repo)
    assert ss.changed_line_count(repo.cfg) == 0
    out = ss.change_diff(repo.cfg)
    assert "Binary files a/data and b/data differ" in out and "+b" not in out


@pytest.mark.parametrize("name", ["a.py", "tool"])
def test_a_change_of_nuls_is_visible(repo, name):
    on_main(repo, {name: 'x = "ab"\n'})
    write(repo, name, 'x = "a\0b"\n')
    commit_all(repo)
    out = ss.change_diff(repo.cfg)
    assert '-x = "ab"' in out and f'+x = "a{ss.NUL_MARK}b"' in out


def test_a_gitattributes_in_the_backlog_runs_the_review(repo):
    write(repo, "docs/backlog/.gitattributes", "*.md -diff\n")
    s = signals(repo)
    assert s.paths == ["docs/backlog/.gitattributes"]
    assert s.verdict("interactive")[0]
    assert "+*.md -diff" in ss.change_diff(repo.cfg)


def test_the_number_of_git_calls_does_not_grow_with_the_files(repo, monkeypatch):
    on_main(repo, {f"old/{i}": "a\n" for i in range(20)})
    git(repo.work, "rm", "-rq", "old")
    for i in range(20):
        write(repo, f"bin/{i}", "\0\n")
    commit_all(repo)
    calls = []
    real = ss.solo_publish.git

    def counting(cwd, *args, **kwargs):
        calls.append(args)
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(ss.solo_publish, "git", counting)
    for run in (ss.collect, ss.changed_line_count, ss.change_diff):
        calls.clear()
        run(repo.cfg)
        assert len(calls) < 15
        assert max(len(a) for a in calls) < 25


def test_a_quoted_path_does_not_break_the_diff_of_the_review(repo):
    write(repo, 'src/a"b.py', "import subprocess\n")
    (repo.work / "img").write_bytes(JUNK.encode() + b"\ntoken\n")
    out = ss.change_diff(repo.cfg)
    assert "+import subprocess" in out
    assert "Binary files" in out and "+token" not in out


# --- a symlink or a gitlink that is added or changed runs the review, wherever it is ---


def config_on_main(repo, config):
    set_config(repo, config)
    repo.cfg = sc.load_config(repo.work)
    commit_all(repo)


def assert_link_runs(repo, path):
    s = ss.collect(repo.cfg)
    assert s.links == [path]
    assert s.verdict("interactive") == (True, "signal: symlink or gitlink")
    assert f"signal 4 (symlink or gitlink): {path}" in s.report("loop")
    assert ss.review_report(repo.cfg)[-1].startswith("run: security signals say run")


def test_a_symlink_at_the_parent_of_a_sensitive_glob_runs(repo):
    config_on_main(repo, '[security]\nsensitive_paths = ["src/auth/*.py"]\n')
    add_link(repo, "src/auth", "120000")
    assert_link_runs(repo, "src/auth")


def test_a_symlink_at_a_protected_path_without_a_slash_runs(repo):
    config_on_main(repo, '[security]\nprotected_paths = ["ci/scripts"]\n')
    add_link(repo, "ci/scripts", "120000")
    assert_link_runs(repo, "ci/scripts")


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", ["vendor/lib", "docs/link", "docs/backlog/B-009.md"])
def test_an_unrelated_committed_link_runs(repo, path, mode):
    add_link(repo, path, mode)
    assert_link_runs(repo, path)


@pytest.mark.parametrize("path", ["link", "tests/link", "docs/backlog/B-009.md"])
def test_an_untracked_symlink_runs_and_is_not_followed(repo, path):
    link = repo.work / path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to("no-such-file")
    assert_link_runs(repo, path)


@pytest.mark.parametrize("mode", ["120000", "160000"])
@pytest.mark.parametrize("path", ["vendor/lib", "docs/backlog/B-009.md"])
def test_the_diff_of_the_review_shows_a_committed_link(repo, path, mode):
    add_link(repo, path, mode)
    out = ss.change_diff(repo.cfg)
    assert out.count(f"diff --git a/{path} b/{path}\n") == 1
    assert f"new file mode {mode}" in out


@pytest.mark.parametrize("path", ["link", "docs/backlog/B-009.md", ".solo/config.toml"])
def test_the_diff_of_the_review_shows_an_untracked_symlink(repo, path):
    link = repo.work / path
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)  # the config is a tracked file of the fixture
    link.symlink_to("no-such-file")
    out = ss.change_diff(repo.cfg)
    assert out.count(f"diff --git a/{path} b/{path}\nnew file mode 120000\n") == 1
    assert "+no-such-file" in out


@pytest.mark.parametrize("path", ["docs/backlog/B-001.md", "docs/backlog"])
def test_the_diff_of_the_review_hides_what_a_backlog_link_replaces(repo, path):
    write(repo, "docs/backlog/B-001.md", "secret decision\n")
    commit_all(repo)
    git(repo.work, "push", "-q", "origin", "HEAD:main")
    target = repo.work / path
    if target.is_dir():
        target.rename(repo.work.parent / "moved-backlog")
    else:
        target.unlink()
    target.symlink_to("no-such-file")
    out = ss.change_diff(repo.cfg)
    assert f"diff --git a/{path} b/{path}\nnew file mode 120000" in out
    assert "secret decision" not in out and "deleted file" not in out


def test_the_diff_of_the_review_shows_a_retargeted_backlog_link(repo):
    add_link(repo, "docs/backlog/B-009.md", "120000")
    git(repo.work, "push", "-q", "origin", "HEAD:main")
    (repo.work / "docs/backlog/B-009.md").unlink()
    (repo.work / "docs/backlog/B-009.md").symlink_to("elsewhere")
    assert "+elsewhere" in ss.change_diff(repo.cfg)


def test_an_untracked_nested_repository_runs(repo):
    nested = repo.work / "vendor/lib"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    write(repo, "vendor/lib/a.txt", "a\n")
    assert_link_runs(repo, "vendor/lib/")


def test_a_retargeted_symlink_runs(repo):
    add_link(repo, "link", "120000")
    git(repo.work, "push", "-q", "origin", "HEAD:main")
    (repo.work / "link").unlink()
    (repo.work / "link").symlink_to("src")
    assert_link_runs(repo, "link")


def test_an_unchanged_or_deleted_link_is_no_signal(repo):
    add_link(repo, "link", "120000")
    git(repo.work, "push", "-q", "origin", "HEAD:main")
    write(repo, "src/x.py", "x = 2\n")
    s = ss.collect(repo.cfg)
    assert s.links == []
    assert not s.verdict("loop")[0]
    (repo.work / "link").unlink()
    s = ss.collect(repo.cfg)
    assert s.links == []
    assert not s.verdict("loop")[0]


def test_regular_files_only_are_no_link_signal(repo):
    write(repo, "src/x.py", "x = 2\n")
    commit_all(repo)
    write(repo, "src/y.py", "y = 1\n")
    s = ss.collect(repo.cfg)
    assert s.links == []
    assert not s.verdict("loop")[0]
    assert ss.review_report(repo.cfg)[-1].startswith("skip:")
