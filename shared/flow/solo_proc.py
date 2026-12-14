"""solo_proc: the one place where solo runs `git` and `gh`.

An unattended loop must never wait forever on an external command. Every call here has no stdin,
cannot prompt for credentials (`GIT_TERMINAL_PROMPT=0`, `GH_PROMPT_DISABLED=1`), and has a time
limit. A command that runs over is killed together with its children (its own process group).
"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path
from typing import IO

from solo_config import SoloError, current_git_timeout

SLOW_FACTOR = 5  # network commands may take this many times `git_timeout`
SLOW_GIT = {"push", "clone", "fetch", "pull", "ls-remote"}
NO_PROMPT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}


class ProcError(SoloError):
    """The command could not run, or ran over its time limit and was killed."""


def kill_group(proc: subprocess.Popen) -> None:
    """Kill the process group of `proc` (started with `start_new_session=True`)."""
    if proc.poll() is not None:
        return  # already reaped: its pid may be reused
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass


def run(
    argv: list[str],
    *,
    cwd: Path,
    timeout: float,
    input: bytes | None = None,
    env: dict[str, str] | None = None,
    text: bool = False,
) -> subprocess.CompletedProcess:
    """Run a command with no terminal input and a time limit; raise ProcError when it cannot.

    The output is bytes, or decoded text with `text=True`.
    """
    name = argv[0]
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, **NO_PROMPT_ENV, **(env or {})},
            start_new_session=True,
        )
    except OSError as exc:
        raise ProcError(f"cannot run {name}: {exc}") from exc
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass  # a child that left the group still holds the pipes: give up on the output
        raise ProcError(f"{' '.join(argv[:2])} timed out after {timeout:g}s") from None
    except BaseException:
        kill_group(proc)
        raise
    if text:
        return subprocess.CompletedProcess(
            argv,
            proc.returncode,
            out.decode(errors="replace"),
            err.decode(errors="replace"),
        )
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def run_git(
    cwd: Path,
    *args: str,
    input: bytes | None = None,
    env: dict[str, str] | None = None,
    text: bool = False,
) -> subprocess.CompletedProcess:
    """`git <args>` with the configured time limit (longer for commands that use the network)."""
    limit = current_git_timeout() * (SLOW_FACTOR if args and args[0] in SLOW_GIT else 1)
    return run(["git", *args], cwd=cwd, timeout=limit, input=input, env=env, text=text)


def run_gh(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`gh <args>` with the configured time limit; the output is text."""
    return run(["gh", *args], cwd=cwd, timeout=current_git_timeout(), text=True)


def read_tail(stream: IO[bytes], limit: int) -> bytes:
    """Read the stream to its end and keep only the last `limit` bytes (bounded memory)."""
    buf = b""
    while True:
        chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
        if not chunk:
            return buf[-limit:]
        buf = (buf + chunk)[-limit:]
