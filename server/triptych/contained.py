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


def _parts(rel: str, allow_empty: bool = False) -> tuple[str, ...]:
    path = PurePosixPath(rel)
    parts = path.parts
    if (not parts and not allow_empty) or path.is_absolute() or any(p in ("..", ".") for p in parts):
        raise UnsafePathError("path escapes its folder")
    return parts


@dataclass(frozen=True)
class SourceRoot:
    base: Path
    parts: tuple[str, ...]

    @staticmethod
    def under(base: str | Path, rel: str) -> SourceRoot:
        return SourceRoot(Path(base), _parts(rel, allow_empty=True))

    @staticmethod
    def at(path: str | Path) -> SourceRoot:
        absolute = PurePosixPath(path)
        if not absolute.is_absolute():
            raise UnsafePathError("source folders must be absolute paths")
        return SourceRoot.under("/", str(absolute.relative_to("/")))

    @property
    def path(self) -> Path:
        return self.base.joinpath(*self.parts)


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


def _open_at(name: str, flags: int, dir_fd: int) -> int:
    try:
        return os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in _REFUSED:
            raise UnsafePathError("symbolic links and special files are not followed") from exc
        raise


def _walk_dirs(start: int, names: tuple[str, ...]) -> int:
    current = start
    try:
        for name in names:
            child = _open_at(name, _DIR_FLAGS, current)
            os.close(current)
            current = child
    except BaseException:
        os.close(current)
        raise
    return current


def open_contained_dir(root: SourceRoot, rel: str = "") -> int:
    start = os.open(root.base, os.O_RDONLY | os.O_DIRECTORY)
    return _walk_dirs(start, root.parts + _parts(rel, allow_empty=True))


def open_contained_fd(root: SourceRoot, rel: str) -> OpenedFile:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        fd = _open_at(name, _FILE_FLAGS, current)
    finally:
        os.close(current)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        os.close(fd)
        raise UnsafePathError("not a regular file")
    os.set_blocking(fd, True)
    return OpenedFile(fd=fd, size=info.st_size, mtime_ms=int(info.st_mtime * 1000))


@contextmanager
def open_contained(root: SourceRoot, rel: str) -> Generator[OpenedFile]:
    opened = open_contained_fd(root, rel)
    try:
        yield opened
    finally:
        os.close(opened.fd)
