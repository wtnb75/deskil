"""solo_config: locate and read .solo/config.toml."""

from __future__ import annotations


class SoloError(Exception):
    """A user-facing error. The CLI prints it as `solo: <message>` without a traceback."""
