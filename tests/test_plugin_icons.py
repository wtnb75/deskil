"""Each published plugin has an icon that the plugin directory accepts."""

import struct
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


@pytest.mark.parametrize("plugin", ["deskil", "solo", "deskil-panel"])
def test_plugin_icon_is_a_square_png_within_the_limits(plugin):
    data = (PLUGINS / plugin / ".claude-plugin" / "icon.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    assert width == height
    assert 512 <= width <= 2048
    assert len(data) < 2 * 1024 * 1024
