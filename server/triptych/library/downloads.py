from __future__ import annotations

import io
import secrets
import threading
import time
import zipfile
from collections.abc import Buffer, Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import BinaryIO

from triptych.catalog.db import Connection, Row
from triptych.library import browse

TICKET_TTL_S = 120.0
ZIP_NAME = "Triptych download.zip"
_CHUNK = 256 * 1024
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


class NothingToDownloadError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    media_id: int
    arcname: str
    size_bytes: int
    mtime_ms: int
    cloud_only: bool


@dataclass(frozen=True)
class Plan:
    filename: str
    entries: tuple[Entry, ...]
    single: bool


def _safe_parts(path: str) -> list[str]:
    return [p.replace("\\", "_") for p in path.split("/") if p not in ("", ".", "..")]


class _Names:
    def __init__(self) -> None:
        self._taken: set[str] = set()

    def claim(self, arcname: str) -> str:
        candidate = arcname
        path = PurePosixPath(arcname)
        n = 2
        while candidate.casefold() in self._taken:
            candidate = str(path.with_name(f"{path.stem} ({n}){path.suffix}"))
            n += 1
        self._taken.add(candidate.casefold())
        return candidate


def _entry(row: Row, arcname: str) -> Entry:
    return Entry(
        media_id=int(row["id"]),
        arcname=arcname,
        size_bytes=int(row["size_bytes"] or 0),
        mtime_ms=int(row["mtime"] or 0),
        cloud_only=row["source"] == "drive" and row["blob_id"] is None,
    )


_MEDIA_COLUMNS = "m.id, m.name, m.rel_path, m.source, m.blob_id, m.size_bytes, m.mtime"


def _folder_name(row: Row) -> str:
    parts = _safe_parts(str(row["name"] or "")) or _safe_parts(str(row["host_path"] or "").rstrip("/"))[-1:]
    return "_".join(parts) or "folder"


def plan(conn: Connection, media_ids: Iterable[int], folder_ids: Iterable[int]) -> Plan:
    names = _Names()
    entries: list[Entry] = []
    seen: set[int] = set()
    folder_names: list[str] = []

    for folder_id in dict.fromkeys(folder_ids):
        folder = conn.execute(
            "SELECT f.id, f.name, f.source, f.local_folder_id, f.rel_path, lf.host_path FROM folder f "
            "LEFT JOIN local_folder lf ON lf.id = f.local_folder_id WHERE f.id = ?",
            (folder_id,),
        ).fetchone()
        if folder is None:
            raise browse.UnknownFolderError(folder_id)
        top = names.claim(_folder_name(folder))
        folder_names.append(top)
        rel = str(folder["rel_path"])
        where, args = browse.subtree_media(folder)
        for row in conn.execute(f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE {where} ORDER BY m.rel_path", args):
            if row["id"] in seen:
                continue
            inner = str(row["rel_path"])[len(rel) + 1 :] if rel else str(row["rel_path"])
            parts = _safe_parts(inner)
            if not parts:
                continue
            seen.add(int(row["id"]))
            entries.append(_entry(row, names.claim("/".join([top, *parts]))))

    loose = [i for i in dict.fromkeys(media_ids) if i not in seen]
    for chunk_start in range(0, len(loose), 500):
        chunk = loose[chunk_start : chunk_start + 500]
        marks = ", ".join("?" * len(chunk))
        rows = {
            int(r["id"]): r
            for r in conn.execute(
                f"SELECT {_MEDIA_COLUMNS} FROM media m WHERE m.id IN ({marks}) AND m.status != 'missing'", chunk
            )
        }
        for media_id in chunk:
            row = rows.get(media_id)
            if row is None:
                continue
            name = "_".join(_safe_parts(str(row["name"]))) or f"file_{media_id}"
            entries.append(_entry(row, names.claim(name)))

    if not entries:
        raise NothingToDownloadError
    if len(entries) == 1 and not folder_names:
        return Plan(entries[0].arcname, tuple(entries), single=True)
    only_folder = len(folder_names) == 1 and len(entries) == len(seen)
    return Plan(f"{folder_names[0]}.zip" if only_folder else ZIP_NAME, tuple(entries), single=False)


class DownloadTickets:
    def __init__(self, clock: Callable[[], float] = time.monotonic, ttl_s: float = TICKET_TTL_S) -> None:
        self._clock = clock
        self._ttl_s = ttl_s
        self._lock = threading.Lock()
        self._plans: dict[str, tuple[float, Plan]] = {}

    def issue(self, download: Plan) -> str:
        token = secrets.token_urlsafe(18)
        now = self._clock()
        with self._lock:
            self._plans = {t: (at, p) for t, (at, p) in self._plans.items() if now - at < self._ttl_s}
            self._plans[token] = (now, download)
        return token

    def take(self, token: str) -> Plan | None:
        with self._lock:
            found = self._plans.pop(token, None)
        if found is None or self._clock() - found[0] >= self._ttl_s:
            return None
        return found[1]

    def clear(self) -> None:
        with self._lock:
            self._plans.clear()


class _Sink(io.RawIOBase):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[bytes] = []
        self.pending = 0

    def writable(self) -> bool:
        return True

    def write(self, b: Buffer, /) -> int:
        data = bytes(b)
        self._chunks.append(data)
        self.pending += len(data)
        return len(data)

    def drain(self) -> bytes:
        out = b"".join(self._chunks)
        self._chunks.clear()
        self.pending = 0
        return out


def _zip_time(mtime_ms: int) -> tuple[int, int, int, int, int, int]:
    stamp = time.gmtime(max(mtime_ms, 0) / 1000)
    when = (stamp.tm_year, stamp.tm_mon, stamp.tm_mday, stamp.tm_hour, stamp.tm_min, stamp.tm_sec)
    return max(when, _ZIP_EPOCH)


def zip_stream(
    entries: Iterable[Entry], open_entry: Callable[[int], AbstractContextManager[BinaryIO]]
) -> Iterator[bytes]:
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for entry in entries:
            info = zipfile.ZipInfo(entry.arcname, _zip_time(entry.mtime_ms))
            info.compress_type = zipfile.ZIP_STORED
            large = entry.size_bytes >= zipfile.ZIP64_LIMIT // 2
            with open_entry(entry.media_id) as src, zf.open(info, "w", force_zip64=large) as dst:
                while chunk := src.read(_CHUNK):
                    dst.write(chunk)
                    if sink.pending >= _CHUNK:
                        yield sink.drain()
            yield sink.drain()
    yield sink.drain()
