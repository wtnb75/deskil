"""`solo run <build|test|lint>`."""

from pathlib import Path

import solo
import solo_config as sc


def cfg(tmp_path: Path, text: str) -> sc.Config:
    (tmp_path / ".solo").mkdir(exist_ok=True)
    (tmp_path / ".solo" / "config.toml").write_text(text, encoding="utf-8")
    return sc.load_config(tmp_path)


def test_argv_host(tmp_path):
    c = cfg(tmp_path, '[commands]\nbuild = "go build ./..."\n')
    assert solo.build_argv(c, "build") == ["sh", "-c", "go build ./..."]


def test_argv_unconfigured_is_none(tmp_path):
    assert solo.build_argv(cfg(tmp_path, ""), "test") is None


def test_argv_env_image(tmp_path):
    c = cfg(tmp_path, '[env]\nimage = "golang:1.25"\n[commands]\ntest = "go test"\n')
    assert solo.build_argv(c, "test") == [
        "docker", "run", "--rm", "-v", f"{tmp_path}:/work", "-w", "/work",
        "golang:1.25", "sh", "-c", "go test",
    ]  # fmt: skip


def test_argv_env_prefix(tmp_path):
    c = cfg(
        tmp_path,
        '[env]\nprefix = ["docker", "compose", "run", "--rm", "app"]\n'
        '[commands]\ntest = "t"\n',
    )
    assert solo.build_argv(c, "test") == [
        "docker", "compose", "run", "--rm", "app", "sh", "-c", "t",
    ]  # fmt: skip


def test_argv_command_image_wins_over_env(tmp_path):
    c = cfg(
        tmp_path,
        '[env]\nimage = "a"\n[commands]\nlint = { run = "l", image = "b" }\n',
    )
    argv = solo.build_argv(c, "lint")
    assert argv[argv.index("-w") + 2] == "b"


def test_run_unconfigured_skips_with_zero(tmp_path, monkeypatch, capsys):
    cfg(tmp_path, "")
    monkeypatch.chdir(tmp_path)
    assert solo.main(["run", "test"]) == 0
    assert "is not configured, skipped" in capsys.readouterr().err


def test_run_propagates_exit_code(tmp_path, monkeypatch):
    cfg(tmp_path, '[commands]\ntest = "exit 3"\n')
    monkeypatch.chdir(tmp_path)
    assert solo.main(["run", "test"]) == 3


def test_run_executes_in_root(tmp_path, monkeypatch, capfd):
    cfg(tmp_path, '[commands]\nbuild = "pwd"\n')
    sub = tmp_path / "a"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert solo.main(["run", "build"]) == 0
    assert Path(capfd.readouterr().out.strip()).resolve() == tmp_path.resolve()


def test_run_rejects_unknown_name():
    assert solo.main(["run", "deploy"]) == 2
