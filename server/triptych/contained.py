from __future__ import annotations

import errno
import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

_REFUSED = (errno.ELOOP, errno.ENOTDIR, errno.EMLINK)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class UnsafePathError(Exception):
    pass


@dataclass
class OpenedFile:
    fd: int
    size: int
    mtime_ms: int

    def reader(self) -> BinaryIO:
        handle = os.fdopen(os.dup(self.fd), "rb")
        handle.seek(0)
        return handle

    def pread(self, length: int, offset: int) -> bytes:
        return os.pread(self.fd, length, offset)

    @property
    def proc_path(self) -> str:
        return f"/dev/fd/{self.fd}"


def _parts(rel: str) -> tuple[str, ...]:
    path = PurePosixPath(rel)
    parts = path.parts
    if not parts or path.is_absolute() or any(p in ("..", ".") for p in parts):
        raise UnsafePathError("path escapes its folder")
    return parts


def _open_at(name: str, flags: int, dir_fd: int) -> int:
    try:
        return os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in _REFUSED:
            raise UnsafePathError("symbolic links and special files are not followed") from exc
        raise


def open_contained_fd(root: Path, rel: str) -> OpenedFile:
    parts = _parts(rel)
    current = os.open(root.resolve(strict=True), _DIR_FLAGS)
    try:
        for part in parts[:-1]:
            child = _open_at(part, _DIR_FLAGS, current)
            os.close(current)
            current = child
        fd = _open_at(parts[-1], _FILE_FLAGS, current)
    finally:
        os.close(current)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise UnsafePathError("not a regular file")
    os.set_blocking(fd, True)
    return OpenedFile(fd=fd, size=info.st_size, mtime_ms=int(info.st_mtime * 1000))


@contextmanager
def open_contained(root: Path, rel: str) -> Generator[OpenedFile]:
    opened = open_contained_fd(root, rel)
    try:
        yield opened
    finally:
        os.close(opened.fd)
