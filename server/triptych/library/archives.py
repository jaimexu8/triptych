from __future__ import annotations

import contextlib
import io
import logging
import os
import stat
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from triptych.catalog.db import Connection, Row
from triptych.contained import open_contained_dir, open_contained_fd
from triptych.drive.client import DriveError
from triptych.drive.downloader import fetch_blob
from triptych.library import actions, tags
from triptych.library.actions import generate_batch_id
from triptych.library.indexer import PathEvent
from triptych.media import imaging
from triptych.media.formats import classify, ext_of

if TYPE_CHECKING:
    from triptych.session import Services

log = logging.getLogger(__name__)


class ZipBombError(Exception):
    pass


class ZipPasswordError(Exception):
    pass


READ_AHEAD_BYTES = 8 * 1024 * 1024
_COPY_CHUNK = 1024 * 1024
_JUNK_ROOTS = frozenset({"__MACOSX"})
_JUNK_NAMES = frozenset({".DS_Store"})


class RangeSeekableFile(io.BufferedIOBase):
    def __init__(
        self,
        size: int,
        read_range: Callable[[int, int], bytes],
        on_close: Callable[[], None] | None = None,
        block_size: int = READ_AHEAD_BYTES,
    ) -> None:
        self._size = size
        self._read_range = read_range
        self._on_close = on_close
        self._block_size = block_size
        self._pos = 0
        self._buf = b""
        self._buf_start = 0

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

    def _take(self, want: int) -> bytes:
        length = min(want, self._size - self._pos)
        if length <= 0:
            return b""
        offset = self._pos - self._buf_start
        if offset < 0 or offset + length > len(self._buf):
            fetch = min(max(length, self._block_size), self._size - self._pos)
            self._buf = self._read_range(self._pos, fetch)
            self._buf_start = self._pos
            offset = 0
        data = self._buf[offset : offset + length]
        self._pos += len(data)
        return data

    def readinto(self, b: Any) -> int:
        data = self._take(len(b))
        b[: len(data)] = data
        return len(data)

    def read(self, size: int | None = -1) -> bytes:
        if size == 0:
            return b""
        want = size if size is not None and size >= 0 else self._size - self._pos
        return self._take(want)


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


class _OwnedZipFile(zipfile.ZipFile):
    def close(self) -> None:
        stream = self.fp
        try:
            super().close()
        finally:
            if stream is not None and not stream.closed:
                stream.close()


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
            reader.invalidate(file_id)
            if services.drive is not None:
                with contextlib.suppress(DriveError):
                    size = int(services.drive.get(file_id).size)

            def read_drive(start: int, length: int) -> bytes:
                return b"".join(reader.read(file_id, int(start), int(start + length - 1)))

            read_fn = read_drive
    else:
        root = services.roots.get(int(row["local_folder_id"]))
        if root is None:
            raise FileNotFoundError(f"Local folder for media {media_id} not available")
        opened = open_contained_fd(root, str(row["rel_path"]))
        size = int(opened.size)

        def read_local(start: int, length: int) -> bytes:
            return opened.pread(int(length), int(start))

        def close_local() -> None:
            os.close(opened.fd)

        read_fn = read_local
        on_close = close_local

    stream = RangeSeekableFile(size, read_fn, on_close=on_close)
    try:
        zf = _OwnedZipFile(stream)
    except BaseException:
        stream.close()
        raise
    return zf, row


def spread[T](items: list[T], count: int) -> list[T]:
    if len(items) <= count:
        return list(items)
    if count == 1:
        return [items[0]]
    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def cached_zip_thumbnail(services: Services, media_id: int, entry: str, password: str | None) -> bytes:
    row = services.catalog.conn().execute("SELECT mtime, size_bytes FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")
    key = (media_id, int(row["mtime"]), int(row["size_bytes"]), entry)
    cached = services.zip_thumbs.get(key)
    if cached is not None:
        return cached
    zf, _ = open_zip_archive(services, media_id)
    with zf:
        data = render_zip_entry_thumbnail(read_zip_entry(zf, entry, password=password))
    services.zip_thumbs.put(key, data)
    return data


def inspect_zip(zf: zipfile.ZipFile) -> dict[str, Any]:
    n_images = 0
    n_videos = 0
    n_other = 0
    total_bytes = 0
    entries: list[dict[str, Any]] = []
    images: list[str] = []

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
                images.append(raw_name)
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
        "samples": spread(images, 9),
        "entries": entries,
    }


def _entry_parts(entry_path: str) -> list[str]:
    return [p for p in entry_path.replace("\\", "/").split("/") if p and p != "."]


def _is_dir(info: zipfile.ZipInfo, entry_path: str) -> bool:
    return info.is_dir() or entry_path.endswith("/")


def _check_bomb(info: zipfile.ZipInfo, entry_path: str) -> None:
    if info.file_size > 100 * max(1, info.compress_size) and info.file_size > 50_000_000:
        raise ZipBombError(f"Entry {entry_path} exceeds safe compression ratio (potential zip bomb)")


def _open_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, password: str | None) -> IO[bytes]:
    pwd = password.encode("utf-8") if password else None
    try:
        return zf.open(info, pwd=pwd)
    except RuntimeError as exc:
        if "password" in str(exc).lower():
            raise ZipPasswordError("Zip entry is password protected") from exc
        raise


def read_zip_entry(zf: zipfile.ZipFile, entry_path: str, password: str | None = None) -> bytes:
    if any(p == ".." for p in _entry_parts(entry_path)):
        raise ValueError("Invalid entry path (path traversal refused)")

    info = next((i for i in zf.infolist() if _decode_filename(i) == entry_path or i.filename == entry_path), None)
    if info is None:
        raise FileNotFoundError(f"Entry {entry_path} not found in zip archive")
    _check_bomb(info, entry_path)
    with _open_entry(zf, info, password) as src:
        return src.read()


def render_zip_entry_thumbnail(data: bytes) -> bytes:
    return imaging.thumbnail_from_bytes(data)


@dataclass(frozen=True)
class _PlannedEntry:
    info: zipfile.ZipInfo
    entry_path: str
    parts: list[str]
    is_dir: bool


def plan_extraction(zf: zipfile.ZipFile, media_only: bool) -> list[_PlannedEntry]:
    planned: list[_PlannedEntry] = []
    for info in zf.infolist():
        entry_path = _decode_filename(info)
        parts = _entry_parts(entry_path)
        if not parts or any(p == ".." for p in parts) or parts[0] in _JUNK_ROOTS or parts[-1] in _JUNK_NAMES:
            continue
        planned.append(_PlannedEntry(info, entry_path, parts, _is_dir(info, entry_path)))

    tops = {e.parts[0] for e in planned}
    if len(tops) == 1 and not any(len(e.parts) == 1 and not e.is_dir for e in planned):
        planned = [_PlannedEntry(e.info, e.entry_path, e.parts[1:], e.is_dir) for e in planned if len(e.parts) > 1]

    return [e for e in planned if e.is_dir or not media_only or classify(e.parts[-1]) in ("image", "video")]


def count_extractable(zf: zipfile.ZipFile, media_only: bool) -> int:
    return sum(1 for e in plan_extraction(zf, media_only) if not e.is_dir)


@dataclass(frozen=True)
class ResumePoint:
    folder_id: int | None


def extract_archive(
    services: Services,
    media_id: int,
    media_only: bool = True,
    password: str | None = None,
    *,
    batch_id: str | None = None,
    advance: Callable[[int], None] = lambda _: None,
    is_cancelled: Callable[[], bool] = lambda: False,
    resume: ResumePoint | None = None,
    on_folder: Callable[[int], None] = lambda _: None,
) -> dict[str, Any]:
    _make_local(services, media_id, is_cancelled)
    zf, row = open_zip_archive(services, media_id)
    with zf:
        plan = plan_extraction(zf, media_only)
        bid = batch_id or generate_batch_id()
        if row["source"] == "drive":
            created_files, created_bytes = _extract_to_drive(
                services,
                zf,
                row,
                plan,
                password=password,
                bid=bid,
                advance=advance,
                is_cancelled=is_cancelled,
                resume=resume,
                on_folder=on_folder,
            )
        else:
            created_files, created_bytes = _extract_to_local(
                services,
                zf,
                row,
                plan,
                password=password,
                advance=advance,
                is_cancelled=is_cancelled,
                resuming=resume is not None,
            )
    return {
        "batch_id": bid,
        "extracted_files": created_files,
        "extracted_bytes": created_bytes,
        "folder_name": Path(str(row["name"])).stem,
    }


def _make_local(services: Services, media_id: int, is_cancelled: Callable[[], bool]) -> None:
    if services.drive is None or services.blobs is None:
        return
    try:
        fetch_blob(
            services.catalog, services.drive, services.blobs, media_id, lanes=services.lanes, cancelled=is_cancelled
        )
    except DriveError as exc:
        log.info("could not copy the zip locally before extracting: %s", type(exc).__name__)


def _extract_to_drive(
    services: Services,
    zf: zipfile.ZipFile,
    row: Row,
    plan: list[_PlannedEntry],
    *,
    password: str | None,
    bid: str,
    advance: Callable[[int], None],
    is_cancelled: Callable[[], bool],
    resume: ResumePoint | None,
    on_folder: Callable[[int], None],
) -> tuple[int, int]:
    blobs = services.blobs
    if services.drive is None or blobs is None:
        raise DriveError("Google Drive is not connected")
    if row["folder_id"] is None:
        raise DriveError("Google Drive is still loading")
    conn = services.catalog.conn()
    resumed_top = _existing_folder(conn, resume.folder_id) if resume is not None else None
    if resumed_top is not None:
        top = resumed_top
    else:
        top = _create_extract_folder(services, row, bid)
        on_folder(top)
    folder_map: dict[tuple[str, ...], int] = {(): top}

    def ensure_dir(dir_parts: list[str]) -> int:
        for depth in range(1, len(dir_parts) + 1):
            key = tuple(dir_parts[:depth])
            if key not in folder_map:
                folder_map[key] = actions.ensure_folder(services, folder_map[key[:-1]], dir_parts[depth - 1])
        return folder_map[tuple(dir_parts)]

    created: list[int] = []
    created_bytes = 0
    try:
        for entry in plan:
            if is_cancelled():
                break
            if entry.is_dir:
                with services.edits:
                    ensure_dir(entry.parts)
                continue
            _check_bomb(entry.info, entry.entry_path)
            with services.edits:
                folder_id = ensure_dir(entry.parts[:-1])
            if resumed_top is not None and _drive_file_exists(conn, folder_id, entry.parts[-1]):
                advance(1)
                continue
            with _open_entry(zf, entry.info, password) as src:
                data = src.read()
            with services.lanes.disk.slot():
                blob_id = blobs.put(data, observe=services.lanes.disk.observe)
            with services.edits:
                created.append(
                    actions.stage_drive_file(
                        conn, folder_id, entry.parts[-1], blob_id=blob_id, data=data, mtime=_zip_mtime_ms(entry.info)
                    )
                )
            created_bytes += len(data)
            advance(1)
    finally:
        if created:
            with services.edits:
                tags.recompute_importance(conn, created, services.folder_stores)
        if services.drive_poller is not None:
            services.drive_poller.poke()
    return len(created), created_bytes


def _existing_folder(conn: Connection, folder_id: int | None) -> int | None:
    if folder_id is None:
        return None
    found = conn.execute("SELECT id FROM folder WHERE id = ?", (folder_id,)).fetchone()
    return int(found["id"]) if found is not None else None


def _drive_file_exists(conn: Connection, folder_id: int, name: str) -> bool:
    found = conn.execute(
        "SELECT 1 FROM media WHERE folder_id = ? AND name = ? AND status != 'missing'", (folder_id, name)
    ).fetchone()
    return found is not None


def _create_extract_folder(services: Services, row: Row, bid: str) -> int:
    conn = services.catalog.conn()
    parent_folder = int(row["folder_id"])
    with services.edits:
        name = actions.free_drive_name(conn, parent_folder, Path(str(row["name"])).stem, True, set())
        top = actions.ensure_folder(services, parent_folder, name)
        top_row = conn.execute("SELECT * FROM folder WHERE id = ?", (top,)).fetchone()
        actions.log_action(
            conn,
            bid,
            "copy",
            None,
            top,
            before={"source_media_id": int(row["id"])},
            after={
                "folder_id": top,
                "parent_id": parent_folder,
                "source": "drive",
                "local_folder_id": None,
                "drive_id": top_row["drive_folder_id"],
                "rel_path": top_row["rel_path"],
                "name": name,
            },
        )
    return top


def _zip_mtime_ms(info: zipfile.ZipInfo) -> int:
    try:
        return int(datetime(*info.date_time).timestamp() * 1000)
    except (ValueError, OverflowError):
        return int(time.time() * 1000)


def _extract_to_local(
    services: Services,
    zf: zipfile.ZipFile,
    row: Row,
    plan: list[_PlannedEntry],
    *,
    password: str | None,
    advance: Callable[[int], None],
    is_cancelled: Callable[[], bool],
    resuming: bool,
) -> tuple[int, int]:
    root = services.roots.get(int(row["local_folder_id"]))
    if root is None:
        raise FileNotFoundError("Local root not found")
    parent_p = Path(str(row["rel_path"])).parent
    parent_dir = "" if str(parent_p) == "." else str(parent_p)
    dest_rel = f"{parent_dir}/{Path(str(row['name'])).stem}".lstrip("/")
    lf_id = int(row["local_folder_id"])
    made: set[str] = set()

    def ensure_dir(rel: str) -> None:
        if rel in made:
            return
        head, _, tail = rel.rpartition("/")
        if head:
            ensure_dir(head)
        dir_fd = open_contained_dir(root, head)
        try:
            os.mkdir(tail, dir_fd=dir_fd)
        except FileExistsError:
            pass
        finally:
            os.close(dir_fd)
        made.add(rel)
        services.indexer.post(PathEvent(lf_id, "created", rel, is_dir=True))

    with services.edits:
        ensure_dir(dest_rel)
    created_files = 0
    created_bytes = 0
    for entry in plan:
        if is_cancelled():
            break
        if entry.is_dir:
            with services.edits:
                ensure_dir("/".join([dest_rel, *entry.parts]))
            continue
        entry_dir = "/".join([dest_rel, *entry.parts[:-1]])
        _check_bomb(entry.info, entry.entry_path)
        with services.edits:
            ensure_dir(entry_dir)
            dir_fd = open_contained_dir(root, entry_dir)
            try:
                if resuming and _same_size_file(dir_fd, entry.parts[-1], entry.info.file_size):
                    advance(1)
                    continue
                file_fd = os.open(
                    entry.parts[-1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644, dir_fd=dir_fd
                )
                with os.fdopen(file_fd, "wb") as dst, _open_entry(zf, entry.info, password) as src:
                    while chunk := src.read(_COPY_CHUNK):
                        dst.write(chunk)
                        created_bytes += len(chunk)
            finally:
                os.close(dir_fd)
        services.indexer.post(PathEvent(lf_id, "created", f"{entry_dir}/{entry.parts[-1]}", is_dir=False))
        created_files += 1
        advance(1)

    return created_files, created_bytes


def _same_size_file(dir_fd: int, name: str, size: int) -> bool:
    try:
        found = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(found.st_mode) and found.st_size == size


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
