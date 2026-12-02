from __future__ import annotations

import io
import logging
import os
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triptych.catalog.db import Row
from triptych.contained import open_contained_dir, open_contained_fd
from triptych.drive.client import DriveError
from triptych.library import actions
from triptych.library.actions import generate_batch_id
from triptych.media import imaging
from triptych.media.formats import classify, ext_of
from triptych.session import Services

log = logging.getLogger(__name__)


class ZipBombError(Exception):
    pass


class ZipPasswordError(Exception):
    pass


class RangeSeekableFile(io.BufferedIOBase):
    def __init__(
        self,
        size: int,
        read_range: Callable[[int, int], bytes],
        on_close: Callable[[], None] | None = None,
    ) -> None:
        self._size = size
        self._read_range = read_range
        self._on_close = on_close
        self._pos = 0

    def close(self) -> None:
        if not self.closed and self._on_close is not None:
            try:
                self._on_close()
            finally:
                self._on_close = None
        super().close()

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            self._pos = offset
        elif whence == os.SEEK_CUR:
            self._pos += offset
        elif whence == os.SEEK_END:
            self._pos = self._size + offset
        self._pos = max(0, min(self._pos, self._size))
        return self._pos

    def tell(self) -> int:
        return self._pos

    def readinto(self, b: Any) -> int:
        if self._pos >= self._size:
            return 0
        want = len(b)
        length = min(want, self._size - self._pos)
        if length <= 0:
            return 0
        data = self._read_range(self._pos, length)
        actual = len(data)
        b[:actual] = data
        self._pos += actual
        return actual

    def read(self, size: int | None = -1) -> bytes:
        if self._pos >= self._size or size == 0:
            return b""
        want = size if size is not None and size >= 0 else (self._size - self._pos)
        length = min(want, self._size - self._pos)
        data = self._read_range(self._pos, length)
        self._pos += len(data)
        return data


@dataclass(frozen=True)
class ArchiveEntry:
    path: str
    name: str
    type: str
    ext: str
    size_bytes: int
    compressed_bytes: int
    mtime: int
    is_dir: bool
    encrypted: bool


def _decode_filename(info: zipfile.ZipInfo) -> str:
    # 0x800 indicates UTF-8 encoded filename
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("utf-8")
    except UnicodeDecodeError:
        return info.filename


def open_zip_archive(services: Services, media_id: int) -> tuple[zipfile.ZipFile, Row]:
    conn = services.catalog.conn()
    row = conn.execute(
        "SELECT m.*, lf.host_path FROM media m LEFT JOIN local_folder lf ON lf.id = m.local_folder_id WHERE m.id = ?",
        (media_id,),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")

    size = int(row["size_bytes"])
    read_fn: Callable[[int, int], bytes]
    on_close: Callable[[], None] | None = None
    if row["source"] == "drive":
        blob_id = row["blob_id"] if "blob_id" in row.keys() else None  # noqa: SIM118
        if blob_id and services.blobs is not None:
            blobs = services.blobs

            def read_blob(start: int, length: int) -> bytes:
                return blobs.read_range(str(blob_id), int(start), int(length))

            read_fn = read_blob
        else:
            reader = services.drive_reader
            if reader is None:
                raise DriveError("Google Drive reader not available")
            file_id = str(row["drive_file_id"])

            def read_drive(start: int, length: int) -> bytes:
                return b"".join(reader.read(file_id, int(start), int(start + length - 1)))

            read_fn = read_drive
    else:
        root = services.roots.get(int(row["local_folder_id"]))
        if root is None:
            raise FileNotFoundError(f"Local folder for media {media_id} not available")
        opened = open_contained_fd(root, str(row["rel_path"]))

        def read_local(start: int, length: int) -> bytes:
            return opened.pread(int(length), int(start))

        def close_local() -> None:
            os.close(opened.fd)

        read_fn = read_local
        on_close = close_local

    stream = RangeSeekableFile(size, read_fn, on_close=on_close)
    try:
        zf = zipfile.ZipFile(stream)
    except BaseException:
        stream.close()
        raise
    return zf, row


def inspect_zip(zf: zipfile.ZipFile) -> dict[str, Any]:
    n_images = 0
    n_videos = 0
    n_other = 0
    total_bytes = 0
    entries: list[dict[str, Any]] = []
    samples: list[str] = []

    for info in zf.infolist():
        raw_name = _decode_filename(info)
        clean_name = raw_name.rstrip("/")
        name = Path(clean_name).name
        ext = ext_of(name)
        is_dir = info.is_dir() or raw_name.endswith("/")
        mtype = classify(name) or ("folder" if is_dir else "other")
        encrypted = bool(info.flag_bits & 0x1)

        if not is_dir:
            total_bytes += info.file_size
            if mtype == "image":
                n_images += 1
                if len(samples) < 9:
                    samples.append(raw_name)
            elif mtype == "video":
                n_videos += 1
            else:
                n_other += 1

        entries.append(
            {
                "path": raw_name,
                "name": name,
                "type": mtype,
                "ext": ext,
                "size_bytes": info.file_size,
                "compressed_size": info.compress_size,
                "is_dir": is_dir,
                "encrypted": encrypted,
            }
        )

    return {
        "counts": {
            "image": n_images,
            "video": n_videos,
            "other": n_other,
        },
        "total": len(entries),
        "total_bytes": total_bytes,
        "samples": samples,
        "entries": entries,
    }


def read_zip_entry(zf: zipfile.ZipFile, entry_path: str, password: str | None = None) -> bytes:
    # Path traversal protection
    parts = [p for p in entry_path.replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError("Invalid entry path (path traversal refused)")

    info = next((i for i in zf.infolist() if _decode_filename(i) == entry_path or i.filename == entry_path), None)
    if info is None:
        raise FileNotFoundError(f"Entry {entry_path} not found in zip archive")

    # Zip bomb guard
    if info.file_size > 100 * max(1, info.compress_size) and info.file_size > 50_000_000:
        raise ZipBombError(f"Entry {entry_path} exceeds safe compression ratio (potential zip bomb)")

    pwd = password.encode("utf-8") if password else None
    try:
        return zf.read(info, pwd=pwd)
    except RuntimeError as exc:
        if "password" in str(exc).lower():
            raise ZipPasswordError("Zip entry is password protected") from exc
        raise


def render_zip_entry_thumbnail(data: bytes) -> bytes:
    return imaging.thumbnail_from_bytes(data)


def extract_archive(
    services: Services,
    media_id: int,
    target_folder_id: int | None = None,
    media_only: bool = True,
    password: str | None = None,
) -> dict[str, Any]:
    with services.edits:
        zf, row = open_zip_archive(services, media_id)
        with zf:
            return _extract_open_archive(services, zf, row, media_only=media_only, password=password)


def _extract_open_archive(
    services: Services,
    zf: zipfile.ZipFile,
    row: Row,
    *,
    media_only: bool,
    password: str | None,
) -> dict[str, Any]:
    archive_name = str(row["name"])
    base_name = Path(archive_name).stem
    conn = services.catalog.conn()
    bid = generate_batch_id()

    created_files = 0
    created_bytes = 0

    if row["source"] == "drive":
        if services.drive is None:
            raise DriveError("Google Drive is not connected")
        parent_id = str(row["drive_parent_id"]) if row["drive_parent_id"] else services.drive.root_id()
        dest_folder = services.drive.create_folder(base_name, parent_id)
        folder_map: dict[str, str] = {"": dest_folder.id}

        for info in zf.infolist():
            entry_path = _decode_filename(info)
            parts = [p for p in entry_path.replace("\\", "/").split("/") if p and p != "."]
            if any(p == ".." for p in parts):
                continue

            if info.is_dir() or entry_path.endswith("/"):
                curr = ""
                for part in parts:
                    nxt = f"{curr}/{part}".lstrip("/")
                    if nxt not in folder_map:
                        created_sub = services.drive.create_folder(part, folder_map[curr])
                        folder_map[nxt] = created_sub.id
                    curr = nxt
                continue

            name = parts[-1]
            mtype = classify(name) or "other"
            if media_only and mtype not in ("image", "video"):
                continue

            dir_path = "/".join(parts[:-1])
            curr = ""
            for part in parts[:-1]:
                nxt = f"{curr}/{part}".lstrip("/")
                if nxt not in folder_map:
                    created_sub = services.drive.create_folder(part, folder_map[curr])
                    folder_map[nxt] = created_sub.id
                curr = nxt

            parent_drive_id = folder_map[dir_path]
            data = read_zip_entry(zf, entry_path, password)
            created_file = services.drive.upload(name, data, parent_drive_id)
            created_files += 1
            created_bytes += len(data)

            actions.log_action(
                conn,
                bid,
                "copy",
                None,
                None,
                before=None,
                after={"drive_file_id": created_file.id, "name": name},
            )
        if services.drive_sync:
            services.drive_sync.run_once()
    else:
        root = services.roots.get(int(row["local_folder_id"]))
        if root is None:
            raise FileNotFoundError("Local root not found")
        parent_p = Path(str(row["rel_path"])).parent
        parent_dir = "" if str(parent_p) == "." else str(parent_p)
        dest_dir_rel = f"{parent_dir}/{base_name}".lstrip("/")

        root_dir_fd = open_contained_dir(root, parent_dir)
        try:
            os.mkdir(base_name, dir_fd=root_dir_fd)
        except FileExistsError:
            pass
        finally:
            os.close(root_dir_fd)

        for info in zf.infolist():
            entry_path = _decode_filename(info)
            parts = [p for p in entry_path.replace("\\", "/").split("/") if p and p != "."]
            if any(p == ".." for p in parts):
                continue

            if info.is_dir() or entry_path.endswith("/"):
                curr = dest_dir_rel
                for part in parts:
                    nxt = f"{curr}/{part}"
                    sub_dir_fd = open_contained_dir(root, curr)
                    try:
                        os.mkdir(part, dir_fd=sub_dir_fd)
                    except FileExistsError:
                        pass
                    finally:
                        os.close(sub_dir_fd)
                    curr = nxt
                continue

            name = parts[-1]
            mtype = classify(name) or "other"
            if media_only and mtype not in ("image", "video"):
                continue

            dir_parts = parts[:-1]
            curr = dest_dir_rel
            for part in dir_parts:
                nxt = f"{curr}/{part}"
                sub_dir_fd = open_contained_dir(root, curr)
                try:
                    os.mkdir(part, dir_fd=sub_dir_fd)
                except FileExistsError:
                    pass
                finally:
                    os.close(sub_dir_fd)
                curr = nxt

            data = read_zip_entry(zf, entry_path, password)
            entry_dir_fd = open_contained_dir(root, curr)
            try:
                file_fd = os.open(
                    name,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                    0o644,
                    dir_fd=entry_dir_fd,
                )
                try:
                    os.write(file_fd, data)
                finally:
                    os.close(file_fd)
            finally:
                os.close(entry_dir_fd)

            created_files += 1
            created_bytes += len(data)

        services.indexer.scan(conn, int(row["local_folder_id"]))

    return {
        "batch_id": bid,
        "extracted_files": created_files,
        "extracted_bytes": created_bytes,
        "folder_name": base_name,
    }


def extract_single_entry(
    services: Services,
    media_id: int,
    entry_path: str,
    *,
    password: str | None = None,
) -> dict[str, Any]:
    with services.edits:
        zf, row = open_zip_archive(services, media_id)
        with zf:
            data = read_zip_entry(zf, entry_path, password)
        parts = [p for p in entry_path.replace("\\", "/").split("/") if p and p != "."]
        if not parts or any(p == ".." for p in parts):
            raise ValueError("Invalid entry path")
        name = parts[-1]
        conn = services.catalog.conn()
        bid = generate_batch_id()
        if row["source"] == "drive":
            if services.drive is None:
                raise DriveError("Google Drive is not connected")
            parent_id = str(row["drive_parent_id"]) if row["drive_parent_id"] else services.drive.root_id()
            created = services.drive.upload(name, data, parent_id)
            actions.log_action(
                conn,
                bid,
                "copy",
                None,
                None,
                before=None,
                after={"drive_file_id": created.id, "name": name},
            )
            if services.drive_sync:
                services.drive_sync.run_once()
        else:
            root = services.roots.get(int(row["local_folder_id"]))
            if root is None:
                raise FileNotFoundError("Local root not found")
            parent_p = Path(str(row["rel_path"])).parent
            parent_dir = "" if str(parent_p) == "." else str(parent_p)
            dir_fd = open_contained_dir(root, parent_dir)
            try:
                file_fd = os.open(
                    name,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                    0o644,
                    dir_fd=dir_fd,
                )
                try:
                    os.write(file_fd, data)
                finally:
                    os.close(file_fd)
            finally:
                os.close(dir_fd)
            services.indexer.scan(conn, int(row["local_folder_id"]))
        return {"batch_id": bid, "name": name, "bytes": len(data)}
