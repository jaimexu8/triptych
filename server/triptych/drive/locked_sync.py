from __future__ import annotations

import contextlib
import json
import logging
import os
import struct
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from triptych.blobs import BlobCorruptError, BlobStore, SealedWriter, new_blob_id
from triptych.catalog.db import Catalog, transaction
from triptych.drive.client import RETRYABLE, DriveClient, DriveError
from triptych.drive.console_progress import shared_progress
from triptych.drive.downloader import DOWNLOAD_CHUNK, RESERVE_BYTES, RETRY_S, FetchCancelledError

log = logging.getLogger(__name__)

PARALLEL = 4
MAX_ATTEMPTS = 5
_LENGTH = struct.Struct(">I")


@dataclass(frozen=True)
class Wanted:
    media_id: int
    file_id: str
    size: int


def append_record(journal: Path, record: bytes) -> None:
    fd = os.open(journal, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, _LENGTH.pack(len(record)) + record)
        os.fsync(fd)
    finally:
        os.close(fd)


def read_records(journal: Path) -> Iterator[bytes]:
    raw = journal.read_bytes()
    offset = 0
    while offset + _LENGTH.size <= len(raw):
        (length,) = _LENGTH.unpack_from(raw, offset)
        offset += _LENGTH.size
        if offset + length > len(raw):
            return
        yield raw[offset : offset + length]
        offset += length


def apply_journal(catalog: Catalog, blobs: BlobStore, journal: Path) -> int:
    if not journal.is_file():
        return 0
    applied = 0
    conn = catalog.conn()
    for sealed in read_records(journal):
        try:
            entry = json.loads(blobs.open_sealed(sealed))
            media_id, file_id, size, blob_id = (
                int(entry["media_id"]),
                str(entry["file_id"]),
                int(entry["size"]),
                str(entry["blob_id"]),
            )
        except (BlobCorruptError, ValueError, KeyError, TypeError):
            log.warning("skipped an unreadable locked-sync record")
            continue
        if not blobs.exists(blob_id):
            continue
        with transaction(conn):
            updated = conn.execute(
                "UPDATE media SET blob_id = ?, "
                "sync_state = CASE WHEN sync_state = 'pinned' THEN 'pinned' ELSE 'cached' END "
                "WHERE id = ? AND blob_id IS NULL AND drive_file_id = ? AND size_bytes = ?",
                (blob_id, media_id, file_id, size),
            ).rowcount
        if updated:
            applied += 1
        else:
            blobs.delete(blob_id)
    journal.unlink()
    return applied


class LockedSync:
    def __init__(
        self,
        client: DriveClient,
        writer: SealedWriter,
        journal: Path,
        wanted: list[Wanted],
        *,
        free_space: Callable[[], int | None] = lambda: None,
        on_change: Callable[[], None] = lambda: None,
    ) -> None:
        self._client = client
        self._writer = writer
        self._journal = journal
        self._queue = list(wanted)
        self._free_space = free_space
        self._on_change = on_change
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._attempts: dict[int, int] = {}
        self._done_files = 0
        self._done_bytes = 0
        self._remaining_bytes = sum(w.size for w in wanted)
        self._low_space = False
        self._threads: list[threading.Thread] = []
        self._console = shared_progress()
        self._console.set_totals(
            remaining_files=len(wanted),
            remaining_bytes=self._remaining_bytes,
            done_files=0,
            done_bytes=0,
        )

    def start(self) -> None:
        for i in range(PARALLEL):
            thread = threading.Thread(target=self._run, name=f"locked-sync-{i}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=30)

    def run_until_done(self) -> None:
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            for _ in range(PARALLEL):
                pool.submit(self._run)

    def progress(self) -> dict[str, object]:
        with self._lock:
            return {
                "remaining_files": len(self._queue),
                "remaining_bytes": self._remaining_bytes,
                "done_files": self._done_files,
                "done_bytes": self._done_bytes,
                "low_space": self._low_space,
            }

    def _next(self) -> Wanted | None:
        free = self._free_space()
        with self._lock:
            for i, item in enumerate(self._queue):
                if free is None or item.size <= free - RESERVE_BYTES:
                    self._low_space = False
                    return self._queue.pop(i)
            self._low_space = bool(self._queue)
            return None

    def _run(self) -> None:
        while not self._stop.is_set():
            item = self._next()
            if item is None:
                return
            try:
                self._fetch(item)
            except FetchCancelledError:
                with self._lock:
                    self._queue.insert(0, item)
                return
            except RETRYABLE as exc:
                self._retry(item, exc)
                self._stop.wait(RETRY_S)
            except (DriveError, OSError) as exc:
                self._retry(item, exc)

    def _retry(self, item: Wanted, exc: Exception) -> None:
        self._console.break_line()
        log.info("locked sync download failed: %s", type(exc).__name__)
        with self._lock:
            tries = self._attempts.get(item.media_id, 0) + 1
            self._attempts[item.media_id] = tries
            if tries < MAX_ATTEMPTS:
                self._queue.append(item)
            else:
                self._remaining_bytes -= item.size

    def _fetch(self, item: Wanted) -> None:
        blob_id = new_blob_id()
        record = {"media_id": item.media_id, "file_id": item.file_id, "size": item.size, "blob_id": blob_id}
        append_record(self._journal, self._writer.seal(json.dumps(record).encode()))
        self._console.begin(item.media_id, item.file_id, item.size)

        def pieces() -> Iterator[bytes]:
            offset = 0
            while offset < item.size:
                if self._stop.is_set():
                    raise FetchCancelledError
                end = min(item.size, offset + DOWNLOAD_CHUNK) - 1
                data = self._client.download(item.file_id, offset, end)
                if not data:
                    raise DriveError("Drive returned fewer bytes than expected")
                yield data
                offset += len(data)
                self._console.update(item.media_id, offset)

        try:
            self._writer.put_stream(blob_id, pieces())
        except Exception:
            self._console.finish(item.media_id)
            raise
        with self._lock:
            self._done_files += 1
            self._done_bytes += item.size
            self._remaining_bytes -= item.size
            done_files, done_bytes, remaining_bytes, remaining_files = (
                self._done_files,
                self._done_bytes,
                self._remaining_bytes,
                len(self._queue),
            )
        self._console.finish(item.media_id)
        self._console.set_totals(
            remaining_files=remaining_files,
            remaining_bytes=remaining_bytes,
            done_files=done_files,
            done_bytes=done_bytes,
        )
        with contextlib.suppress(Exception):
            self._on_change()
