"""`solo adopt-run`: move a flow run from .flow/runs to the solo state directory."""

from pathlib import Path

import deskil
import flow
import pytest
import solo

DEFINITION = """\
schema = 1
start = "a"

[states.a]
prompt = "go"
goto = "b"

[states.b]
prompt = "done"
end = true
"""


def init_project(root: Path) -> Path:
    """A project that has no `.solo/config.toml` yet, with a flow run started in it."""
    definition = root / "flow.toml"
    definition.write_text(DEFINITION, encoding="utf-8")
    return definition


def write_config(root: Path) -> None:
    (root / ".solo").mkdir()
    (root / ".solo" / "config.toml").write_text("", encoding="utf-8")


def start_run(monkeypatch, capsys, definition: Path) -> str:
    code = deskil.main(["flow", "start", str(definition)])
    assert code == 0
    out = capsys.readouterr().out
    return out.split("(run: ", 1)[1].split(")", 1)[0]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FLOW_STATE_DIR", raising=False)
    monkeypatch.setenv("SOLO_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def test_run_is_moved_and_flow_continues(env, monkeypatch, capsys):
    definition = init_project(env)
    run_id = start_run(monkeypatch, capsys, definition)
    assert (env / ".flow" / "runs" / f"{run_id}.json").is_file()
    write_config(env)
    # Before the move, the run is lost: this is the bug.
    with pytest.raises(flow.FlowError):
        flow.load_run(env / "state", run_id)
    assert deskil.main(["flow", "status", run_id]) != 0
    capsys.readouterr()

    assert solo.main(["adopt-run", run_id]) == 0
    capsys.readouterr()
    assert (env / "state" / f"{run_id}.json").is_file()
    assert not (env / ".flow" / "runs" / f"{run_id}.json").exists()
    assert deskil.main(["flow", "next", run_id]) == 0
    assert "Flow complete." in capsys.readouterr().out


def test_output_directory_is_moved_too(env, monkeypatch, capsys):
    definition = init_project(env)
    run_id = start_run(monkeypatch, capsys, definition)
    source = env / ".flow" / "runs"
    (source / run_id).mkdir()
    (source / run_id / "out.txt").write_text("x", encoding="utf-8")
    write_config(env)
    assert solo.main(["adopt-run", run_id]) == 0
    assert (env / "state" / run_id / "out.txt").read_text(encoding="utf-8") == "x"
    assert not (source / run_id).exists()


def test_missing_run_fails(env, capsys):
    write_config(env)
    assert solo.main(["adopt-run", "20260101-0000-abc"]) == 1
    assert "not found" in capsys.readouterr().err


def test_existing_destination_is_never_overwritten(env, monkeypatch, capsys):
    definition = init_project(env)
    run_id = start_run(monkeypatch, capsys, definition)
    write_config(env)
    (env / "state").mkdir()
    (env / "state" / f"{run_id}.json").write_text("keep", encoding="utf-8")
    assert solo.main(["adopt-run", run_id]) == 1
    assert "already exists" in capsys.readouterr().err
    assert (env / "state" / f"{run_id}.json").read_text(encoding="utf-8") == "keep"
    assert (env / ".flow" / "runs" / f"{run_id}.json").is_file()


@pytest.mark.parametrize("bad", ["../x", "a/b", ".", ".."])
def test_run_id_cannot_leave_the_state_directory(env, capsys, bad):
    write_config(env)
    assert solo.main(["adopt-run", bad]) == 1
    assert "run id" in capsys.readouterr().err
