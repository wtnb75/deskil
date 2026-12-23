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
    monkeypatch.delenv("OPENCODE_SESSION_ID", raising=False)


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


def registered():
    # A reply registered with FakeGh.on: the longest matching prefix, in order, last repeated.
    path = os.path.join(state, "responses.json")
    if not os.path.exists(path):
        return None
    rules = json.load(open(path))
    line = " ".join(args)
    best = None
    for r in rules:
        if line == r["prefix"] or line.startswith(r["prefix"] + " "):
            if best is None or len(r["prefix"]) > len(best):
                best = r["prefix"]
    if best is None:
        return None
    mine = [r for r in rules if r["prefix"] == best]
    cpath = os.path.join(state, "counters.json")
    counters = json.load(open(cpath)) if os.path.exists(cpath) else {}
    n = counters.get(best, 0)
    counters[best] = n + 1
    json.dump(counters, open(cpath, "w"))
    return mine[min(n, len(mine) - 1)]


reply = registered()
if reply is not None:
    sys.stdout.write(reply["stdout"])
    sys.stderr.write(reply["stderr"])
    sys.exit(reply["rc"])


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

    def on(
        self,
        prefix: str,
        stdout: str = "",
        stderr: str = "",
        rc: int = 0,
        replace: bool = False,
    ) -> None:
        """Answer calls that start with `prefix` (for example "pr list").

        Several answers for one prefix are given in order, the last one repeating.
        `replace=True` first forgets the answers given so far for that prefix.
        """
        path = self.state / "responses.json"
        rules = json.loads(path.read_text()) if path.exists() else []
        if replace:
            rules = [r for r in rules if r["prefix"] != prefix]
            counters = self.state / "counters.json"
            if counters.exists():
                data = json.loads(counters.read_text())
                data.pop(prefix, None)
                counters.write_text(json.dumps(data))
        rules.append({"prefix": prefix, "stdout": stdout, "stderr": stderr, "rc": rc})
        path.write_text(json.dumps(rules))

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
    gh.write_text(FAKE_GH.replace("{python}", sys.executable), encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_DIR", str(state))
    monkeypatch.setenv("FAKE_GH_ORIGIN", str(tmp_path / "origin.git"))
    monkeypatch.delenv("FAKE_GH_MERGE", raising=False)
    return FakeGh(state)
