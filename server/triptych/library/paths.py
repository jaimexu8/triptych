from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath


class UnsafePathError(Exception):
    pass


def contained_file(root: Path, rel: str) -> Path:
    parts = PurePosixPath(rel).parts
    if not parts or PurePosixPath(rel).is_absolute() or any(p in ("..", ".") for p in parts):
        raise UnsafePathError("path escapes its folder")
    base = root.resolve(strict=True)
    current = base
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise UnsafePathError(f"cannot inspect path ({type(exc).__name__})") from exc
        if stat.S_ISLNK(info.st_mode):
            raise UnsafePathError("symbolic links are not followed")
        last = index == len(parts) - 1
        if last and not stat.S_ISREG(info.st_mode):
            raise UnsafePathError("not a regular file")
        if not last and not stat.S_ISDIR(info.st_mode):
            raise UnsafePathError("not a folder")
    if not Path(os.path.realpath(current)).is_relative_to(base):
        raise UnsafePathError("path escapes its folder")
    return current
