"""solo_proc: git and gh calls never wait for input and never run without a time limit."""

import pytest
import solo_config as sc
import solo_proc


def test_a_command_over_its_time_is_killed(tmp_path):
    with pytest.raises(solo_proc.ProcError, match="timed out"):
        solo_proc.run(["sleep", "30"], cwd=tmp_path, timeout=0.3)


def test_a_missing_command_is_a_proc_error(tmp_path):
    with pytest.raises(solo_proc.ProcError, match="cannot run"):
        solo_proc.run(["no-such-command-b146"], cwd=tmp_path, timeout=5)


def test_stdin_is_closed_and_prompts_are_off(tmp_path):
    script = 'echo "$GIT_TERMINAL_PROMPT $GH_PROMPT_DISABLED"; cat; echo eof'
    res = solo_proc.run(["sh", "-c", script], cwd=tmp_path, timeout=5, text=True)
    assert res.stdout == "0 1\neof\n"  # `cat` saw no input at once


def test_git_uses_the_configured_time_limit(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(solo_proc, "run", lambda argv, **kw: seen.append(kw["timeout"]))
    monkeypatch.setattr(sc, "_git_timeout", 10)
    solo_proc.run_git(tmp_path, "status")
    solo_proc.run_git(tmp_path, "push", "origin")
    solo_proc.run_gh(tmp_path, "pr", "list")
    assert seen == [10, 50, 10]
