"""Open ordinary files without blocking on FIFO or device targets."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import BinaryIO, Literal


class NonRegularFileError(OSError):
    """The opened object is not supported by ordinary file operations."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(errno.EINVAL, "Expected a regular file", os.fspath(path))


def open_regular_file(
    path: str | Path,
    mode: Literal["rb", "ab", "r+b"] = "rb",
) -> BinaryIO:
    flags = {
        "rb": os.O_RDONLY,
        "ab": os.O_WRONLY | os.O_APPEND | os.O_CREAT,
        "r+b": os.O_RDWR,
    }.get(mode)
    if flags is None:
        raise ValueError("Regular file mode must be rb, ab or r+b")
    descriptor = os.open(
        path, flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0), 0o666,
    )
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise NonRegularFileError(path)
        return os.fdopen(descriptor, mode)
    except BaseException:
        os.close(descriptor)
        raise
