"""`task lint-solo` is what CI runs to check the backlog and the solo config."""

import shlex
import subprocess
from pathlib import Path

import pytest
from solo_helpers import ITEM

ROOT = Path(__file__).resolve().parent.parent
COMMAND = "uv run shared/flow/deskil.py solo lint"


def test_the_task_runs_the_lint_of_the_working_tree():
    taskfile = (ROOT / "Taskfile.yml").read_text()
    task = taskfile.split("\n  lint-solo:\n", 1)[1].split("\n\n", 1)[0]
    assert f"\n      - {COMMAND}" in task


def test_ci_runs_the_task():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "run: task lint-solo\n" in ci


@pytest.mark.parametrize(("status", "code"), [("todo", 0), ("nope", 1)])
def test_the_command_fails_on_an_invalid_item(tmp_path, status, code):
    (tmp_path / ".solo").mkdir()
    (tmp_path / ".solo" / "config.toml").write_text(
        '[project]\nid_prefix = "B"\nbacklog_dir = "docs/backlog"\n'
    )
    backlog_dir = tmp_path / "docs" / "backlog"
    backlog_dir.mkdir(parents=True)
    item = ITEM.replace('status = "todo"', f'status = "{status}"')
    (backlog_dir / "B-001.md").write_text(item)

    argv = shlex.split(COMMAND)
    argv[2] = str(ROOT / argv[2])  # the project under test is not this repository
    res = subprocess.run(
        argv, cwd=tmp_path, capture_output=True, text=True, check=False
    )

    assert res.returncode == code, res.stdout + res.stderr
    if code:
        assert "status" in res.stdout + res.stderr
