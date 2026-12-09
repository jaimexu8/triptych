from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from triptych.contained import (
    SourceRoot,
    UnsafePathError,
    copy_contained,
    mkdir_contained,
    move_contained,
    open_contained,
    rename_contained,
    restore_trash_contained,
    rmdir_contained,
    trash_contained,
    unlink_contained,
)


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


def test_mkdir_and_rmdir_contained(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    sroot = SourceRoot.at(root)
    mkdir_contained(sroot, "sub/newdir")
    assert (root / "sub" / "newdir").is_dir()
    rmdir_contained(sroot, "sub/newdir")
    assert not (root / "sub" / "newdir").exists()


def test_rename_and_unlink_contained(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    sroot = SourceRoot.at(root)
    rename_contained(sroot, "sub/a.jpg", "sub/b.jpg")
    assert not (root / "sub" / "a.jpg").exists()
    assert (root / "sub" / "b.jpg").read_bytes() == b"inside"
    unlink_contained(sroot, "sub/b.jpg")
    assert not (root / "sub" / "b.jpg").exists()


def test_move_contained_same_and_different_roots(tmp_path: Path) -> None:
    root1 = tmp_path / "root1"
    root2 = tmp_path / "root2"
    root1.mkdir()
    root2.mkdir()
    (root1 / "item.txt").write_bytes(b"data1")
    sroot1 = SourceRoot.at(root1)
    sroot2 = SourceRoot.at(root2)
    move_contained(sroot1, "item.txt", sroot2, "moved.txt")
    assert not (root1 / "item.txt").exists()
    assert (root2 / "moved.txt").read_bytes() == b"data1"


def test_trash_and_restore_contained(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    sroot = SourceRoot.at(root)
    trash_dir = tmp_path / "trash"
    trash_name = trash_contained(sroot, "sub/a.jpg", trash_dir)
    assert not (root / "sub" / "a.jpg").exists()
    assert (trash_dir / trash_name).read_bytes() == b"inside"
    assert "a.jpg" not in trash_name
    restore_trash_contained(trash_dir, trash_name, sroot, "sub/a.jpg")
    assert (root / "sub" / "a.jpg").read_bytes() == b"inside"
    assert not (trash_dir / trash_name).exists()


def test_copy_tree_skips_symlinks_and_refuses_existing(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "album/inner").mkdir(parents=True)
    (root / "album/a.jpg").write_bytes(b"a")
    (root / "album/inner/b.jpg").write_bytes(b"b")
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"secret")
    (root / "album/link.txt").symlink_to(outside)
    sroot = SourceRoot.at(root)

    copy_contained(sroot, "album", sroot, "album copy")
    assert (root / "album copy/a.jpg").read_bytes() == b"a"
    assert (root / "album copy/inner/b.jpg").read_bytes() == b"b"
    assert not (root / "album copy/link.txt").exists()
    with pytest.raises(FileExistsError):
        copy_contained(sroot, "album/a.jpg", sroot, "album copy/a.jpg")


@pytest.mark.parametrize("kernel_copy", [True, False])
def test_copy_keeps_every_byte_with_or_without_kernel_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kernel_copy: bool
) -> None:
    if not kernel_copy:

        def refuse(*_args: object) -> int:
            raise OSError(errno.EXDEV, "cross-device")

        monkeypatch.setattr(os, "copy_file_range", refuse, raising=False)
    data = os.urandom(3 * (1 << 20) + 17)
    (tmp_path / "big.bin").write_bytes(data)
    sroot = SourceRoot.at(tmp_path)
    copy_contained(sroot, "big.bin", sroot, "big copy.bin")
    assert (tmp_path / "big copy.bin").read_bytes() == data
