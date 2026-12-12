"""Shared fixtures for the flow engine tests."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "flow"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "backlog"))

import backlog as _backlog
import flow as _flow


@pytest.fixture(autouse=True)
def _no_ambient_session(monkeypatch):
    """Keep the real Claude Code session out of tests (runs would record its id)."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch):
    """Commits made by the code under test need an identity, whatever the machine has."""
    for k, v in (("NAME", "t"), ("EMAIL", "t@e")):
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)


@pytest.fixture
def flow():
    """The flow module under test."""
    return _flow


@pytest.fixture
def backlog():
    """The backlog module under test."""
    return _backlog


@pytest.fixture
def write_def():
    """Write a definition file and return its path."""

    def _write(tmp_path: Path, text: str, name: str = "flow.toml") -> Path:
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path

    return _write


FAKE_GH = """#!{python}
import json, os, subprocess, sys

args = sys.argv[1:]
state = os.environ["FAKE_GH_DIR"]
with open(os.path.join(state, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\\n")


def git_origin(*a):
    subprocess.run(["git", "--git-dir", os.environ["FAKE_GH_ORIGIN"], *a], check=True)


if args[:2] == ["pr", "create"]:
    head = args[args.index("--head") + 1]
    with open(os.path.join(state, "head"), "w") as f:
        f.write(head)
    print("https://github.com/o/r/pull/7")
elif args[:2] == ["pr", "merge"]:
    mode = os.environ.get("FAKE_GH_MERGE", "ok")
    if mode == "conflict":
        sys.stderr.write("Pull request is not mergeable: merge conflict\\n")
        sys.exit(1)
    if mode == "protected":
        sys.stderr.write("base branch policy prohibits the merge\\n")
        sys.exit(1)
    head = open(os.path.join(state, "head")).read()
    git_origin("update-ref", "refs/heads/main", "refs/heads/" + head)
    git_origin("update-ref", "-d", "refs/heads/" + head)
elif args[:2] == ["pr", "close"]:
    head = open(os.path.join(state, "head")).read()
    git_origin("update-ref", "-d", "refs/heads/" + head)
"""


class FakeGh:
    """The recorded calls of the fake `gh` (see the `fake_gh` fixture)."""

    def __init__(self, state: Path) -> None:
        self.state = state

    def calls(self) -> list[list[str]]:
        path = self.state / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """A `gh` that records its calls and fast-forwards the bare origin on `pr merge`."""
    bindir = tmp_path / "fake-bin"
    state = tmp_path / "fake-gh-state"
    bindir.mkdir()
    state.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable), encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_DIR", str(state))
    monkeypatch.setenv("FAKE_GH_ORIGIN", str(tmp_path / "origin.git"))
    monkeypatch.delenv("FAKE_GH_MERGE", raising=False)
    return FakeGh(state)
