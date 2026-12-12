"""solo: backlog and development-loop commands (`deskil solo ...`).

Standard library only (Python 3.11+).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from pathlib import Path

import solo_gitids
import solo_items
from solo_config import Config, SoloError, find_root, load_config

VERSION = 1

# command name -> handler. Later tasks register their commands here and in `_build_parser`.
COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {}


def _config() -> Config:
    return load_config(find_root(Path.cwd()))


def cmd_next_id(args: argparse.Namespace) -> int:
    cfg = _config()
    numbers = {
        int(i.id.rsplit("-", 1)[1])
        for i in solo_items.load_items(cfg.backlog_dir, cfg.id_prefix)
    }
    rejected = cfg.backlog_dir / "rejected"
    for item in solo_items.load_items(rejected, cfg.id_prefix):
        numbers.add(int(item.id.rsplit("-", 1)[1]))
    numbers |= solo_gitids.remote_numbers(cfg.root, cfg.backlog_dir, cfg.id_prefix)
    print(f"{cfg.id_prefix}-{max(numbers, default=0) + 1:03d}")
    return 0


COMMANDS["next-id"] = cmd_next_id


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description="solo development tools")
    parser.add_argument("--version", action="version", version=f"solo {VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.add_parser("next-id", help="print the next free item id")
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
