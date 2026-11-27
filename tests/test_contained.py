from __future__ import annotations

import os
from pathlib import Path

import pytest

from triptych.contained import SourceRoot, UnsafePathError, open_contained


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.jpg").write_bytes(b"inside")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.jpg").write_bytes(b"SECRET")
    return root, outside


def test_reads_regular_files_by_fd(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    with open_contained(SourceRoot.at(root), "sub/a.jpg") as opened:
        assert opened.size == 6
        assert opened.pread(100, 0) == b"inside"
        with opened.reader() as fh:
            assert fh.read() == b"inside"
        assert opened.pread(3, 3) == b"ide"


@pytest.mark.parametrize("rel", ["../outside/secret.jpg", "/etc/passwd", "sub/../sub/a.jpg", ""])
def test_rejects_escaping_paths(tmp_path: Path, rel: str) -> None:
    root, _ = _tree(tmp_path)
    with pytest.raises(UnsafePathError):
        open_contained(SourceRoot.at(root), rel).__enter__()


def test_rejects_symlinked_file_and_folder(tmp_path: Path) -> None:
    root, outside = _tree(tmp_path)
    (root / "link.jpg").symlink_to(outside / "secret.jpg")
    (root / "linkdir").symlink_to(outside, target_is_directory=True)
    (root / "inner.jpg").symlink_to(root / "sub" / "a.jpg")
    for rel in ("link.jpg", "linkdir/secret.jpg", "inner.jpg"):
        with pytest.raises(UnsafePathError):
            open_contained(SourceRoot.at(root), rel).__enter__()


def test_rejects_special_files_without_blocking(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    os.mkfifo(root / "pipe.jpg")
    with pytest.raises(UnsafePathError):
        open_contained(SourceRoot.at(root), "pipe.jpg").__enter__()
    with pytest.raises(UnsafePathError):
        open_contained(SourceRoot.at(root), "sub").__enter__()


def test_missing_files_raise_file_not_found(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    with pytest.raises(FileNotFoundError):
        open_contained(SourceRoot.at(root), "sub/nope.jpg").__enter__()


def test_closes_fd_after_use(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    with open_contained(SourceRoot.at(root), "sub/a.jpg") as opened:
        fd = opened.fd
    with pytest.raises(OSError):
        os.fstat(fd)
