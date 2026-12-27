"""Atomic file writes shared by flow.py, solo*.py and usage.py (stdlib only).

backlog.py keeps its own copy: it must run as a single file without the other modules."""

from __future__ import annotations

import contextlib
import errno
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: no locking
    fcntl = None


def write_atomic(path: Path, text: str, *, follow_symlinks: bool = True) -> None:
    """Write `text` to a temp file next to the real target, then os.replace it into place.

    A symlink is resolved first so the link itself is kept and its target is replaced. The
    permission bits of an existing file are carried over to the new one; a new file gets the
    temp file's mode (0600). Line endings are written exactly as given.

    With `follow_symlinks=False` a `path` that is a symlink is refused (OSError, ELOOP) and
    nothing is written. Only the last path component is checked: a symlinked parent directory
    is still followed, and the check and the write are not atomic (a small race window)."""
    if not follow_symlinks and path.is_symlink():
        raise OSError(errno.ELOOP, "refusing to write through a symlink", str(path))
    target = Path(os.path.realpath(path))
    try:
        mode: int | None = target.stat().st_mode & 0o7777
    except FileNotFoundError:
        mode = None
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def file_lock(path: Path, timeout: float) -> Iterator[None]:
    """Hold an exclusive `flock` on `path`; TimeoutError when it stays taken for `timeout` s.

    Not reentrant. The OS drops the lock when the process dies. Without `fcntl` there is none.
    """
    if fcntl is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:  # taken; any other error is not worth a retry
                if time.monotonic() >= end:
                    # no directory: the message can reach a pull request comment
                    raise TimeoutError(
                        f"timed out waiting for the lock {path.name}"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock
