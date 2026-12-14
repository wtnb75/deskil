#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""deskil: the entry point of the deskil command.

It only picks a subcommand and hands the rest of the arguments to it, so that more tools
can be added as `deskil <name> ...` later.
"""

from __future__ import annotations

import sys
from pathlib import Path

# subcommand -> one-line description. Add a tool here and in `_run`.
SUBCOMMANDS: dict[str, str] = {
    "flow": "step-by-step flow runner",
    "solo": "solo-development backlog and loop",
}


def _usage() -> str:
    lines = ["usage: deskil [--version] [-h] <command> [<args>]", "", "commands:"]
    lines += [f"  {name:<8}{desc}" for name, desc in SUBCOMMANDS.items()]
    return "\n".join(lines) + "\n"


def solo_state_dir() -> Path | None:
    """Where `deskil flow` keeps its runs in a solo project: the solo state dir.

    That is $SOLO_STATE_DIR, `[loop] state_dir`, or the default place, so the runs are where the
    `solo` commands look for them. None outside a solo project (no `.solo/config.toml`): the
    flow engine then keeps `.flow/runs`. A config that cannot be used gives a warning on stderr
    (the runs then go to `.flow/runs`, not to the place `solo` expects) and None.
    """
    import solo_config
    import solo_loop

    try:
        root = solo_config.find_root(Path.cwd())
    except solo_config.SoloError:
        return None
    try:
        return solo_loop.state_dir(solo_config.load_config(root))
    except (solo_config.SoloError, OSError) as exc:
        sys.stderr.write(
            f"deskil: warning: cannot use {root / solo_config.CONFIG_PATH}: {exc}; "
            "keeping the flow runs in .flow/runs, not in the solo state directory\n"
        )
        return None


def skill_overlay(raw: dict, path: Path) -> tuple[dict, str, list[str]]:
    """The flow engine's overlay: the overrides of `[skills]` in the project's config.

    It changes only the flows of the solo plugin, and only in a solo project. Overrides that
    cannot be used stop the command (a flow is not run with half of what the project asked for).
    """
    import flow
    import solo_config
    import solo_skills

    if not solo_skills.is_solo_skill_flow(path):
        return raw, "", []
    try:
        root = solo_config.find_root(Path.cwd())
    except solo_config.SoloError:
        return raw, "", []
    try:
        return solo_skills.make_overlay(lambda: solo_config.read_skills(root))(
            raw, path
        )
    except ValueError as exc:
        raise flow.FlowError(
            f"{root / solo_config.CONFIG_PATH}: {exc} (see `deskil solo lint`)"
        ) from exc


def _run(command: str, args: list[str]) -> int:
    # Imported here so that --version and the usage do not load a tool they do not use.
    if command == "flow":
        import flow

        return flow.main(
            args,
            prog="deskil flow",
            cmd="deskil flow",
            default_state_dir=solo_state_dir,
            overlay=skill_overlay,
        )
    if command == "solo":
        import solo

        return solo.main(args, prog="deskil solo")
    raise AssertionError(command)  # SUBCOMMANDS and _run are out of step


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        sys.stderr.write(_usage())
        return 2
    first, rest = argv[0], argv[1:]
    if first == "--version":
        import flow

        print(f"deskil {flow.__version__}")
        return 0
    if first in ("-h", "--help"):
        sys.stdout.write(_usage())
        return 0
    if first not in SUBCOMMANDS:
        sys.stderr.write(f"deskil: unknown command: {first}\n\n{_usage()}")
        return 2
    return _run(first, rest)


if __name__ == "__main__":
    raise SystemExit(main())
