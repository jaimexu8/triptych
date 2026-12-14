from __future__ import annotations

import contextlib
import errno
import io
import logging
import os
import stat
import struct
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Literal

from triptych.blobs import BlobCorruptError
from triptych.catalog.db import Connection, Row, transaction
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
_EOCD_SIG = b"PK\x05\x06"
_EOCD_SIZE = 22
_EOCD64_LOC_SIG = b"PK\x06\x07"
_EOCD64_LOC_SIZE = 20
_EOCD64_SIG = b"PK\x06\x06"
_EOCD64_SIZE = 56
_LOCAL_HEADER_SIG = b"PK\x03\x04"
_LOCAL_HEADER_SIZE = 30
_MAX_GAP_SCAN = 32 * 1024 * 1024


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
            if len(self._buf) < fetch:
                raise OSError(
                    errno.EIO,
                    f"short read at offset {self._pos}: got {len(self._buf)}, want {fetch}",
                )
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


def _eocd_offset_cd(fp: IO[bytes]) -> int | None:
    fp.seek(0, os.SEEK_END)
    filesize = fp.tell()
    if filesize < _EOCD_SIZE:
        return None
    fp.seek(filesize - _EOCD_SIZE)
    tail = fp.read(_EOCD_SIZE)
    if len(tail) == _EOCD_SIZE and tail[:4] == _EOCD_SIG and tail[-2:] == b"\x00\x00":
        ecd_loc = filesize - _EOCD_SIZE
        eocd = tail
    else:
        search_start = max(0, filesize - 0xFFFF - _EOCD_SIZE)
        fp.seek(search_start)
        window = fp.read(filesize - search_start)
        pos = window.rfind(_EOCD_SIG)
        if pos < 0 or pos + _EOCD_SIZE > len(window):
            return None
        ecd_loc = search_start + pos
        eocd = window[pos : pos + _EOCD_SIZE]
    offset_cd = int(struct.unpack("<4sHHHHIIH", eocd)[6])
    if ecd_loc >= _EOCD64_LOC_SIZE:
        fp.seek(ecd_loc - _EOCD64_LOC_SIZE)
        loc = fp.read(_EOCD64_LOC_SIZE)
        if len(loc) == _EOCD64_LOC_SIZE and loc[:4] == _EOCD64_LOC_SIG:
            reloff = int(struct.unpack("<4sIQI", loc)[2])
            offset64 = ecd_loc - _EOCD64_LOC_SIZE - _EOCD64_SIZE
            eocd64 = b""
            if 0 <= reloff <= offset64:
                fp.seek(reloff)
                eocd64 = fp.read(_EOCD64_SIZE)
            if not eocd64.startswith(_EOCD64_SIG) and offset64 >= 0 and offset64 != reloff:
                fp.seek(offset64)
                eocd64 = fp.read(_EOCD64_SIZE)
            if len(eocd64) == _EOCD64_SIZE and eocd64.startswith(_EOCD64_SIG):
                offset_cd = int(struct.unpack("<4sQHHIIQQQQ", eocd64)[9])
    return offset_cd


def _matches_local_header(
    fp: IO[bytes],
    start_dir: int,
    offset: int,
    info: zipfile.ZipInfo,
) -> bool:
    if offset < 0 or offset + _LOCAL_HEADER_SIZE > start_dir:
        return False
    fp.seek(offset)
    raw = fp.read(_LOCAL_HEADER_SIZE)
    if len(raw) != _LOCAL_HEADER_SIZE or raw[:4] != _LOCAL_HEADER_SIG:
        return False
    hdr = struct.unpack("<4sHHHHHIIIHH", raw)
    flags = int(hdr[3])
    name_len = int(hdr[9])
    if offset + _LOCAL_HEADER_SIZE + name_len > start_dir:
        return False
    fname = fp.read(name_len)
    if len(fname) != name_len:
        return False
    encoding = "utf-8" if (flags & 0x800) else "cp437"
    try:
        decoded = fname.decode(encoding)
    except UnicodeDecodeError:
        return False
    return decoded == info.orig_filename


def _find_local_header(
    fp: IO[bytes],
    start_dir: int,
    low: int,
    high: int,
    info: zipfile.ZipInfo,
) -> int | None:
    if high < low or low < 0:
        return None
    end = min(start_dir, high + len(_LOCAL_HEADER_SIG))
    pos = low
    step = _COPY_CHUNK
    while pos < end:
        fp.seek(pos)
        buf = fp.read(min(step, end - pos))
        if not buf:
            break
        search_from = 0
        while True:
            idx = buf.find(_LOCAL_HEADER_SIG, search_from)
            if idx < 0:
                break
            candidate = pos + idx
            if candidate <= high and _matches_local_header(fp, start_dir, candidate, info):
                return candidate
            search_from = idx + 1
        if pos + len(buf) >= end or len(buf) < len(_LOCAL_HEADER_SIG):
            break
        pos += len(buf) - (len(_LOCAL_HEADER_SIG) - 1)
    return None


def _recompute_end_offsets(filelist: list[zipfile.ZipInfo], start_dir: int) -> None:
    end_offset = start_dir
    for zinfo in sorted(filelist, key=lambda item: item.header_offset, reverse=True):
        zinfo._end_offset = end_offset
        end_offset = zinfo.header_offset


def _reconcile_header_offsets(zf: zipfile.ZipFile) -> None:
    fp = zf.fp
    if fp is None or not zf.filelist:
        return
    offset_cd = _eocd_offset_cd(fp)
    if offset_cd is None:
        return
    start_dir = int(zf.start_dir)
    concat = start_dir - offset_cd
    if concat == 0:
        return
    ordered = sorted(zf.filelist, key=lambda item: item.header_offset)

    def matches(info: zipfile.ZipInfo, delta: int) -> bool:
        return _matches_local_header(fp, start_dir, info.header_offset + delta, info)

    first, last = ordered[0], ordered[-1]
    if matches(first, 0) and matches(last, 0):
        return

    if matches(first, -concat):
        if matches(last, -concat):
            for info in ordered:
                info.header_offset -= concat
            _recompute_end_offsets(zf.filelist, start_dir)
            return
        if matches(last, 0):
            lo, hi = 0, len(ordered) - 1
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if matches(ordered[mid], -concat):
                    lo = mid
                elif matches(ordered[mid], 0):
                    hi = mid
                else:
                    break
            if lo + 1 == hi:
                for info in ordered[:hi]:
                    info.header_offset -= concat
                _recompute_end_offsets(zf.filelist, start_dir)
                return

    if concat <= 0 or concat > _MAX_GAP_SCAN:
        return

    resolved: list[tuple[zipfile.ZipInfo, int]] = []
    shift = 0
    for info in ordered:
        raw = info.header_offset - concat
        if _matches_local_header(fp, start_dir, raw + shift, info):
            resolved.append((info, raw + shift))
        elif _matches_local_header(fp, start_dir, raw + concat, info):
            shift = concat
            resolved.append((info, raw + shift))
        else:
            found = _find_local_header(fp, start_dir, raw + shift, raw + concat, info)
            if found is None:
                return
            shift = found - raw
            resolved.append((info, found))
    for info, new_offset in resolved:
        info.header_offset = new_offset
    _recompute_end_offsets(zf.filelist, start_dir)


class _OwnedZipFile(zipfile.ZipFile):
    def __init__(self, stream: io.BufferedIOBase) -> None:
        super().__init__(stream)
        self._offsets_checked = False

    def ensure_header_offsets(self) -> None:
        if self._offsets_checked:
            return
        self._offsets_checked = True
        _reconcile_header_offsets(self)

    def open(
        self,
        name: str | zipfile.ZipInfo,
        mode: Literal["r", "w"] = "r",
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        if mode == "r":
            self.ensure_header_offsets()
        return super().open(name, mode=mode, pwd=pwd, force_zip64=force_zip64)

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
        if blob_id and services.blobs is not None and services.blobs.exists(str(blob_id)):
            blobs = services.blobs
            try:
                size = blobs.plain_size(str(blob_id))
            except BlobCorruptError as exc:
                raise DriveError("local zip copy is corrupt") from exc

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
                data = b"".join(reader.read(file_id, int(start), int(start + length - 1)))
                if len(data) < length and start + len(data) < size:
                    raise OSError(
                        errno.EIO,
                        f"short Drive read at offset {start}: got {len(data)}, want {length}",
                    )
                return data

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
    zf, row, plan = _open_extract_plan(services, media_id, media_only, is_cancelled)
    with zf:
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


def _probe_local_headers(zf: zipfile.ZipFile, plan: list[_PlannedEntry]) -> None:
    if isinstance(zf, _OwnedZipFile):
        zf.ensure_header_offsets()
    fp = zf.fp
    if fp is None:
        raise zipfile.BadZipFile("zip has no underlying stream")
    for entry in plan:
        if entry.is_dir:
            continue
        offset = int(entry.info.header_offset)
        if offset < 0:
            raise zipfile.BadZipFile(f"Negative file header offset {offset} for {entry.entry_path!r}")
        fp.seek(offset)
        magic = fp.read(4)
        if magic != _LOCAL_HEADER_SIG:
            raise zipfile.BadZipFile(
                f"Bad magic number for file header at {offset} for {entry.entry_path!r}: got {magic!r}"
            )


def _zip_failure_detail(services: Services, media_id: int, exc: BaseException) -> str:
    row = (
        services.catalog.conn()
        .execute("SELECT name, size_bytes, content_hash, blob_id FROM media WHERE id = ?", (media_id,))
        .fetchone()
    )
    name = str(row["name"]) if row else str(media_id)
    size = int(row["size_bytes"] or 0) if row else 0
    blob_id = str(row["blob_id"]) if row and row["blob_id"] else None
    head = tail = plain = "?"
    if blob_id and services.blobs is not None and services.blobs.exists(blob_id):
        try:
            plain_n = services.blobs.plain_size(blob_id)
            plain = str(plain_n)
            head = services.blobs.read_range(blob_id, 0, 4).hex()
            tail = services.blobs.read_range(blob_id, max(0, plain_n - 22), 22).hex() if plain_n else ""
        except BlobCorruptError as corrupt:
            plain = f"corrupt:{corrupt}"
    return (
        f"{name}: {type(exc).__name__}: {exc} "
        f"(catalog_size={size} plain_size={plain} head={head} tail={tail} hash={row['content_hash'] if row else None})"
    )


def _open_extract_plan(
    services: Services,
    media_id: int,
    media_only: bool,
    is_cancelled: Callable[[], bool],
) -> tuple[zipfile.ZipFile, Row, list[_PlannedEntry]]:
    retried = False
    while True:
        ensure_local_zip(services, media_id, is_cancelled)
        zf: zipfile.ZipFile | None = None
        try:
            zf, row = open_zip_archive(services, media_id)
            plan = plan_extraction(zf, media_only)
            _probe_local_headers(zf, plan)
        except (zipfile.BadZipFile, BlobCorruptError, OSError) as exc:
            if zf is not None:
                zf.close()
            detail = _zip_failure_detail(services, media_id, exc)
            source = services.catalog.conn().execute("SELECT source FROM media WHERE id = ?", (media_id,)).fetchone()
            if retried or source is None or source["source"] != "drive":
                log.warning("zip open failed after retry: %s", detail)
                raise DriveError(f"cannot open zip ({detail})") from exc
            log.warning("zip open failed; dropping local copy and retrying: %s", detail)
            _drop_drive_blob(services, media_id)
            retried = True
            continue
        return zf, row, plan


def _drop_drive_blob(services: Services, media_id: int) -> None:
    conn = services.catalog.conn()
    row = conn.execute(
        "SELECT drive_file_id, blob_id FROM media WHERE id = ? AND source = 'drive'", (media_id,)
    ).fetchone()
    if row is None:
        return
    blob_id = row["blob_id"]
    with transaction(conn):
        conn.execute(
            "UPDATE media SET blob_id = NULL, sync_state = CASE WHEN sync_state = 'pinned' THEN 'pinned' "
            "ELSE 'cloud' END WHERE id = ?",
            (media_id,),
        )
    if blob_id and services.blobs is not None:
        services.blobs.delete(str(blob_id))
    file_id = row["drive_file_id"]
    if file_id and services.drive_reader is not None:
        services.drive_reader.invalidate(str(file_id))


def _sync_drive_zip_meta(services: Services, media_id: int) -> int:
    if services.drive is None:
        raise DriveError("Google Drive is not connected")
    conn = services.catalog.conn()
    row = conn.execute(
        "SELECT drive_file_id, size_bytes, content_hash, blob_id FROM media WHERE id = ? AND source = 'drive'",
        (media_id,),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")
    file_id = str(row["drive_file_id"] or "")
    if not file_id:
        raise DriveError("zip has no Drive file id")
    meta = services.drive.get(file_id)
    live_size = int(meta.size)
    stale = live_size != int(row["size_bytes"] or 0) or (
        meta.md5 is not None and row["content_hash"] is not None and meta.md5 != row["content_hash"]
    )
    if stale:
        with transaction(conn):
            conn.execute(
                "UPDATE media SET size_bytes = ?, content_hash = COALESCE(?, content_hash) WHERE id = ?",
                (live_size, meta.md5, media_id),
            )
        if row["blob_id"] is not None:
            _drop_drive_blob(services, media_id)
    return live_size


def _zip_blob_usable(services: Services, blob_id: str, expected_size: int) -> bool:
    if services.blobs is None or not services.blobs.exists(blob_id):
        return False
    try:
        if services.blobs.plain_size(blob_id) != expected_size:
            return False
        head = services.blobs.read_range(blob_id, 0, 4)
        if head.startswith(b"PK"):
            return True
        tail_start = max(0, expected_size - 0xFFFF - _EOCD_SIZE)
        tail = services.blobs.read_range(blob_id, tail_start, expected_size - tail_start)
    except BlobCorruptError:
        return False
    return _EOCD_SIG in tail


def ensure_local_zip(services: Services, media_id: int, is_cancelled: Callable[[], bool] = lambda: False) -> None:
    conn = services.catalog.conn()
    row = conn.execute("SELECT source, blob_id, size_bytes FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")
    if row["source"] != "drive":
        return
    if services.drive is None or services.blobs is None:
        raise DriveError("Google Drive is not connected")
    expected = int(row["size_bytes"] or 0)
    blob_id = str(row["blob_id"]) if row["blob_id"] else None
    try:
        expected = _sync_drive_zip_meta(services, media_id)
    except DriveError:
        if blob_id and _zip_blob_usable(services, blob_id, expected):
            return
        raise
    row = conn.execute("SELECT blob_id FROM media WHERE id = ?", (media_id,)).fetchone()
    blob_id = str(row["blob_id"]) if row and row["blob_id"] else None
    if blob_id and not _zip_blob_usable(services, blob_id, expected):
        _drop_drive_blob(services, media_id)
        blob_id = None
    if blob_id is not None:
        return
    fetched = fetch_blob(
        services.catalog, services.drive, services.blobs, media_id, lanes=services.lanes, cancelled=is_cancelled
    )
    if not fetched or not _zip_blob_usable(services, fetched, expected):
        if fetched:
            _drop_drive_blob(services, media_id)
        raise DriveError("could not download a complete zip for extraction")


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
        ensure_local_zip(services, media_id)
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
