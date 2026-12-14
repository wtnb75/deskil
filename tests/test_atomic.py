"""Tests for the shared atomic write."""

import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "flow"))

from atomic import write_atomic


def test_new_file_is_private(tmp_path):
    p = tmp_path / "a.txt"
    write_atomic(p, "hello\r\n")
    assert p.read_bytes() == b"hello\r\n"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_keeps_existing_mode(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("old")
    p.chmod(0o644)
    write_atomic(p, "new")
    assert p.read_text() == "new"
    assert stat.S_IMODE(p.stat().st_mode) == 0o644


def test_follows_symlink(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("old")
    real.chmod(0o640)
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    write_atomic(link, "new")
    assert link.is_symlink()
    assert real.read_text() == "new"
    assert stat.S_IMODE(real.stat().st_mode) == 0o640


def test_leaves_no_temp_file_on_error(tmp_path):
    p = tmp_path / "a.txt"
    try:
        write_atomic(p, 123)  # type: ignore[arg-type]
    except TypeError:
        pass
    assert os.listdir(tmp_path) == []


def test_refuses_symlink_when_not_following(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("old")
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    with pytest.raises(OSError):
        write_atomic(link, "new", follow_symlinks=False)
    assert link.is_symlink()
    assert real.read_text() == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.txt", "real.txt"]


def test_not_following_still_writes_a_regular_or_new_file(tmp_path):
    p = tmp_path / "a.txt"
    write_atomic(p, "one", follow_symlinks=False)
    write_atomic(p, "two", follow_symlinks=False)
    assert p.read_text() == "two"
