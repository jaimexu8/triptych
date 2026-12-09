from __future__ import annotations

import errno
import os
import stat
import sys
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

_REFUSED = (errno.ELOOP, errno.ENOTDIR, errno.EMLINK)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_NO_KERNEL_COPY = (errno.EXDEV, errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP)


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


def _open_at(name: str, flags: int, dir_fd: int, mode: int = 0o777) -> int:
    try:
        return os.open(name, flags, mode, dir_fd=dir_fd)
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


def mkdir_contained(root: SourceRoot, rel: str) -> None:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        os.mkdir(name, dir_fd=current)
    finally:
        os.close(current)


def write_contained(root: SourceRoot, rel: str, data: bytes) -> None:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        fd = _open_at(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, current, mode=0o644)
    finally:
        os.close(current)
    with os.fdopen(fd, "wb") as out:
        out.write(data)


def rename_contained(root: SourceRoot, src_rel: str, dst_rel: str) -> None:
    *src_dirs, src_name = _parts(src_rel)
    *dst_dirs, dst_name = _parts(dst_rel)
    src_dir_fd = open_contained_dir(root, "/".join(src_dirs))
    try:
        dst_dir_fd = open_contained_dir(root, "/".join(dst_dirs))
        try:
            try:
                os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
                raise FileExistsError(f"Destination already exists: {dst_rel}")
            except FileNotFoundError:
                pass
            os.rename(src_name, dst_name, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        finally:
            os.close(dst_dir_fd)
    finally:
        os.close(src_dir_fd)


def _copy_fd(src_fd: int, dst_fd: int) -> None:
    if sys.platform == "linux":
        copied = 0
        try:
            while sent := os.copy_file_range(src_fd, dst_fd, 1 << 30):
                copied += sent
            return
        except OSError as exc:
            if copied or exc.errno not in _NO_KERNEL_COPY:
                raise
    while chunk := os.read(src_fd, 1 << 20):
        os.write(dst_fd, chunk)


def _copy_between_fds(src_dir_fd: int, src_name: str, dst_dir_fd: int, dst_name: str) -> None:
    src_fd = _open_at(src_name, _FILE_FLAGS, src_dir_fd)
    try:
        info = os.fstat(src_fd)
        if not stat.S_ISREG(info.st_mode):
            raise UnsafePathError("not a regular file")
        dst_fd = os.open(
            dst_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            info.st_mode & 0o777,
            dir_fd=dst_dir_fd,
        )
        try:
            _copy_fd(src_fd, dst_fd)
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


def move_contained(src_root: SourceRoot, src_rel: str, dst_root: SourceRoot, dst_rel: str) -> None:
    *src_dirs, src_name = _parts(src_rel)
    *dst_dirs, dst_name = _parts(dst_rel)
    src_dir_fd = open_contained_dir(src_root, "/".join(src_dirs))
    try:
        dst_dir_fd = open_contained_dir(dst_root, "/".join(dst_dirs))
        try:
            try:
                os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
                raise FileExistsError(f"Destination already exists: {dst_rel}")
            except FileNotFoundError:
                pass
            try:
                os.rename(src_name, dst_name, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    _copy_between_fds(src_dir_fd, src_name, dst_dir_fd, dst_name)
                    os.unlink(src_name, dir_fd=src_dir_fd)
                else:
                    raise
        finally:
            os.close(dst_dir_fd)
    finally:
        os.close(src_dir_fd)


def exists_contained(root: SourceRoot, rel: str) -> bool:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        os.stat(name, dir_fd=current, follow_symlinks=False)
    except FileNotFoundError:
        return False
    finally:
        os.close(current)
    return True


def _copy_tree_fds(src_dir_fd: int, name: str, dst_dir_fd: int, dst_name: str) -> None:
    info = os.stat(name, dir_fd=src_dir_fd, follow_symlinks=False)
    if stat.S_ISREG(info.st_mode):
        _copy_between_fds(src_dir_fd, name, dst_dir_fd, dst_name)
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    os.mkdir(dst_name, info.st_mode & 0o777, dir_fd=dst_dir_fd)
    src_fd = _open_at(name, _DIR_FLAGS, src_dir_fd)
    try:
        dst_fd = _open_at(dst_name, _DIR_FLAGS, dst_dir_fd)
        try:
            with os.scandir(src_fd) as entries:
                names = sorted(e.name for e in entries)
            for entry in names:
                _copy_tree_fds(src_fd, entry, dst_fd, entry)
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


def copy_contained(src_root: SourceRoot, src_rel: str, dst_root: SourceRoot, dst_rel: str) -> None:
    *src_dirs, src_name = _parts(src_rel)
    *dst_dirs, dst_name = _parts(dst_rel)
    src_dir_fd = open_contained_dir(src_root, "/".join(src_dirs))
    try:
        dst_dir_fd = open_contained_dir(dst_root, "/".join(dst_dirs))
        try:
            try:
                os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
                raise FileExistsError(f"Destination already exists: {dst_rel}")
            except FileNotFoundError:
                pass
            _copy_tree_fds(src_dir_fd, src_name, dst_dir_fd, dst_name)
        finally:
            os.close(dst_dir_fd)
    finally:
        os.close(src_dir_fd)


def unlink_contained(root: SourceRoot, rel: str) -> None:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        os.unlink(name, dir_fd=current)
    finally:
        os.close(current)


def rmdir_contained(root: SourceRoot, rel: str) -> None:
    *dirs, name = _parts(rel)
    current = open_contained_dir(root, "/".join(dirs))
    try:
        os.rmdir(name, dir_fd=current)
    finally:
        os.close(current)


def trash_contained(root: SourceRoot, rel: str, trash_dir: Path) -> str:
    trash_dir.mkdir(parents=True, exist_ok=True)
    trash_name = f"{int(time.time() * 1000)}_{uuid.uuid4().hex}"
    *dirs, name = _parts(rel)
    src_dir_fd = open_contained_dir(root, "/".join(dirs))
    try:
        trash_fd = os.open(trash_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                os.rename(name, trash_name, src_dir_fd=src_dir_fd, dst_dir_fd=trash_fd)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    _copy_between_fds(src_dir_fd, name, trash_fd, trash_name)
                    os.unlink(name, dir_fd=src_dir_fd)
                else:
                    raise
        finally:
            os.close(trash_fd)
    finally:
        os.close(src_dir_fd)
    return trash_name


def restore_trash_contained(trash_dir: Path, trash_name: str, dst_root: SourceRoot, dst_rel: str) -> None:
    *dst_dirs, dst_name = _parts(dst_rel)
    dst_dir_fd = open_contained_dir(dst_root, "/".join(dst_dirs))
    try:
        trash_fd = os.open(trash_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
                raise FileExistsError(f"Destination already exists: {dst_rel}")
            except FileNotFoundError:
                pass
            try:
                os.rename(trash_name, dst_name, src_dir_fd=trash_fd, dst_dir_fd=dst_dir_fd)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    _copy_between_fds(trash_fd, trash_name, dst_dir_fd, dst_name)
                    os.unlink(trash_name, dir_fd=trash_fd)
                else:
                    raise
        finally:
            os.close(trash_fd)
    finally:
        os.close(dst_dir_fd)
