"""solo_doctor: check the external tools and the OS that solo relies on (`deskil solo doctor`).

The minimum versions live in `MIN_VERSIONS`, the one place to change them. A missing tool or an
old version is a failure (exit code 1) with a hint how to update; an OS that is not supported only
gets a warning (exit code 0).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

from solo_proc import ProcError, run

# Minimum versions, as tuples.
# - gh 2.50.0: `gh pr checks --json name,bucket` (used by `merge` to wait for CI) needs it.
# - git 2.39.0: `git patch-id --verbatim` (2.39), used to tell merged commits apart, is the
#   newest feature in use. The other commands and options are older:
#   `switch -c <name> <start> --no-track` and `switch --detach` (2.23),
#   `worktree add --detach` (2.5), `worktree remove` and `worktree prune` (2.17),
#   `rev-parse --git-common-dir` (2.5), `merge-base --is-ancestor` (1.8), `ls-files -z`,
#   `status --porcelain=v1 -z` and `symbolic-ref --short` (1.8 or older).
MIN_VERSIONS: dict[str, tuple[int, int, int]] = {
    "gh": (2, 50, 0),
    "git": (2, 39, 0),
}

UPDATE_HINTS = {
    "gh": "update gh: `brew upgrade gh`, your package manager, or https://cli.github.com/",
    "git": "update git: `brew upgrade git`, your package manager, or https://git-scm.com/downloads",
}

SUPPORTED_PLATFORMS = ("darwin", "linux")

PLATFORM_WARNING = (
    "warning: solo is only checked on macOS and Linux (this is {platform}); "
    "known limits: the lock of the flow state is not held (flow.py needs fcntl), "
    "and `merge` may not be able to stop the child processes of a command that timed out "
    "(os.killpg is missing)"
)

ITEM_WORKTREE_RE = re.compile(
    r"[/\\]\.solo[/\\]cache[/\\]loop[/\\][^/\\]+[/\\][^/\\]+$"
)

VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")

# (argv) -> (exit code, stdout); raises ProcError when the tool cannot run.
ToolRunner = Callable[[list[str]], tuple[int, str]]


def run_tool(argv: list[str]) -> tuple[int, str]:
    """Run `argv` (a quick read-only call) with a short time limit."""
    done = run(argv, cwd=Path.cwd(), timeout=15, text=True)
    return done.returncode, done.stdout


def parse_version(text: str) -> tuple[int, int, int] | None:
    """The first `X.Y[.Z]` in the output of `--version`, or None."""
    m = VERSION_RE.search(text)
    if m is None:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def _fmt(version: tuple[int, ...]) -> str:
    return ".".join(str(n) for n in version)


def check_tool(name: str, runner: ToolRunner) -> str | None:
    """None when `name` is installed and new enough, otherwise the problem with a hint."""
    minimum = MIN_VERSIONS[name]
    hint = UPDATE_HINTS[name]
    try:
        code, out = runner([name, "--version"])
    except ProcError as exc:
        return f"{name}: not found or not runnable ({exc}); install {name} {_fmt(minimum)} or newer; {hint}"
    found = parse_version(out) if code == 0 else None
    if found is None:
        return f"{name}: cannot read the version from `{name} --version`; need {_fmt(minimum)} or newer; {hint}"
    if found < minimum:
        return f"{name}: version {_fmt(found)} is too old; need {_fmt(minimum)} or newer; {hint}"
    return None


def item_worktrees(runner: ToolRunner) -> list[str]:
    """Item worktrees of the loop that exist now (none outside a repository or without git)."""
    try:
        code, out = runner(["git", "worktree", "list", "--porcelain"])
    except ProcError:
        return []
    if code != 0:
        return []
    paths = [
        line.removeprefix("worktree ")
        for line in out.splitlines()
        if line.startswith("worktree ")
    ]
    return [p for p in paths if ITEM_WORKTREE_RE.search(p) and Path(p).is_dir()]


def check(
    runner: ToolRunner | None = None, platform: str | None = None
) -> tuple[list[str], list[str]]:
    """(problems, warnings). Problems fail the check; warnings do not."""
    runner = run_tool if runner is None else runner
    problems = [p for name in MIN_VERSIONS if (p := check_tool(name, runner))]
    platform = sys.platform if platform is None else platform
    warnings = []
    if not platform.startswith(SUPPORTED_PLATFORMS):
        warnings.append(PLATFORM_WARNING.format(platform=platform))
    warnings += [
        f"warning: item worktree (left over, or a loop is running): {path}"
        for path in item_worktrees(runner)
    ]
    return problems, warnings
