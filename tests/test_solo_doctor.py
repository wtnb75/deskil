"""`deskil solo doctor`: versions of gh and git, and the OS."""

import pytest
import solo
import solo_doctor
from solo_proc import ProcError
from test_solo_skills import flow_path, path_of, run_flow


def fake(outputs):
    """A tool runner that answers `<name> --version` from `outputs` (a ProcError value raises)."""

    def runner(argv):
        out = outputs[argv[0]]
        if isinstance(out, Exception):
            raise out
        return out

    return runner


GOOD = {
    "gh": (0, "gh version 2.50.0 (2024-05-29)\n"),
    "git": (0, "git version 2.23.0\n"),
}


def patch(monkeypatch, outputs, platform="linux"):
    monkeypatch.setattr(solo_doctor, "run_tool", fake(outputs))
    monkeypatch.setattr(solo_doctor.sys, "platform", platform)


def test_minimum_versions_are_one_table():
    assert solo_doctor.MIN_VERSIONS == {"gh": (2, 50, 0), "git": (2, 23, 0)}


def test_parse_version():
    assert solo_doctor.parse_version("git version 2.39.5 (Apple Git-154)") == (2, 39, 5)
    assert solo_doctor.parse_version("git version 2.45") == (2, 45, 0)
    assert solo_doctor.parse_version("nothing") is None


def test_minimum_versions_pass(monkeypatch, capsys):
    patch(monkeypatch, GOOD)
    assert solo.main(["doctor"]) == 0
    assert capsys.readouterr().out == ""


def test_newer_versions_pass(monkeypatch):
    patch(
        monkeypatch,
        {"gh": (0, "gh version 2.100.1\n"), "git": (0, "git version 3.0.0\n")},
    )
    assert solo.main(["doctor"]) == 0


def test_old_gh_fails_with_update_hint(monkeypatch, capsys):
    patch(monkeypatch, {**GOOD, "gh": (0, "gh version 2.49.9 (2024-05-01)\n")})
    assert solo.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "gh: version 2.49.9 is too old; need 2.50.0 or newer" in out
    assert "brew upgrade gh" in out


def test_old_git_fails_with_update_hint(monkeypatch, capsys):
    patch(monkeypatch, {**GOOD, "git": (0, "git version 2.22.9\n")})
    assert solo.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "git: version 2.22.9 is too old; need 2.23.0 or newer" in out
    assert "brew upgrade git" in out


@pytest.mark.parametrize("tool", ["gh", "git"])
def test_missing_tool_fails(monkeypatch, capsys, tool):
    patch(monkeypatch, {**GOOD, tool: ProcError(f"cannot run {tool}: not found")})
    assert solo.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert f"{tool}: not found" in out and "install" in out


def test_unreadable_version_fails(monkeypatch, capsys):
    patch(monkeypatch, {**GOOD, "gh": (0, "unexpected\n")})
    assert solo.main(["doctor"]) == 1
    assert "cannot read the version" in capsys.readouterr().out


def test_failing_version_command_fails(monkeypatch):
    patch(monkeypatch, {**GOOD, "git": (1, "git version 2.40.0\n")})
    assert solo.main(["doctor"]) == 1


@pytest.mark.parametrize("platform", ["win32", "freebsd14", "cygwin"])
def test_unsupported_os_warns_and_exits_zero(monkeypatch, capsys, platform):
    patch(monkeypatch, GOOD, platform=platform)
    assert solo.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("warning:") and platform in out
    assert "lock" in out and "killpg" in out


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_supported_os_has_no_warning(monkeypatch, capsys, platform):
    patch(monkeypatch, GOOD, platform=platform)
    assert solo.main(["doctor"]) == 0
    assert "warning" not in capsys.readouterr().out


def test_warning_and_failure_together(monkeypatch, capsys):
    patch(monkeypatch, {**GOOD, "gh": ProcError("gone")}, platform="win32")
    assert solo.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "warning:" in out and "gh: not found" in out


# --- the init flow -----------------------------------------------------------


def test_init_flow_lints_clean(tmp_path):
    res = run_flow("lint", flow_path("init"), cwd=tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr


def test_init_flow_runs_doctor_first(tmp_path):
    text = flow_path("init").read_text(encoding="utf-8")
    assert 'start = "doctor"' in text and "`deskil solo doctor`" in text
    assert path_of("init", ["ok", "approved", "none"], tmp_path)[:2] == [
        "doctor",
        "survey",
    ]


def test_init_flow_stops_when_doctor_fails(tmp_path):
    assert path_of("init", ["failed"], tmp_path) == [
        "doctor",
        "report_doctor_failed",
    ]
