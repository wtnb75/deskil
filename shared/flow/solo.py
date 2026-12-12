"""solo: backlog and development-loop commands (`deskil solo ...`).

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from solo_config import SoloError

VERSION = 1

# command name -> handler. Later tasks register their commands here and in `_build_parser`.
COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {}


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="solo development tools")
    parser.add_argument("--version", action="version", version=f"solo {VERSION}")
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def main(argv: list[str] | None = None, prog: str = "deskil solo") -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _build_parser(prog)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse exits on --version, -h and usage errors
        return exc.code if isinstance(exc.code, int) else 2
    if args.command is None:
        parser.print_usage(sys.stderr)
        return 2
    try:
        return COMMANDS[args.command](args)
    except SoloError as exc:
        sys.stderr.write(f"solo: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
