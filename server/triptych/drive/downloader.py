from __future__ import annotations

import contextlib
import errno
import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypedDict

from triptych.blobs import BlobCorruptError, BlobStore
from triptych.catalog.db import Catalog, transaction
from triptych.drive.client import RETRYABLE, DriveClient, DriveError
from triptych.drive.console_progress import shared_progress
from triptych.drive.outbox import PENDING_PREFIX
from triptych.drive.scope import apply_scope
from triptych.lanes import Lanes

log = logging.getLogger(__name__)

DOWNLOAD_CHUNK = 8 * 1024 * 1024
IDLE_S = 30.0
RETRY_S = 60.0
GIVE_UP_S = 15 * 60.0
MAX_PARALLEL = 16
RESERVE_BYTES = 5 * (1 << 30)
_STAGED = f"{PENDING_PREFIX}%"


class SyncProgress(TypedDict):
    remaining_files: int
    remaining_bytes: int
    active: int
    done_files: int
    done_bytes: int
    paused: bool
    low_space: bool
    last_error: str | None


class FetchCancelledError(Exception):
    pass


def failure_reason(exc: Exception) -> str:
    if isinstance(exc, OSError) and exc.strerror:
        code = errno.errorcode.get(exc.errno, str(exc.errno)) if exc.errno is not None else "?"
        return f"{type(exc).__name__} {code}: {exc.strerror}"
    return type(exc).__name__


def fetch_blob(
    catalog: Catalog,
    client: DriveClient,
    blobs: BlobStore,
    media_id: int,
    *,
    lanes: Lanes | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    on_bytes: Callable[[int, int], None] | None = None,
) -> str | None:
    conn = catalog.conn()
    row = conn.execute(
        "SELECT drive_file_id, size_bytes, content_hash, blob_id FROM media WHERE id = ? AND source = 'drive'",
        (media_id,),
    ).fetchone()
    if row is None:
        return None
    if row["blob_id"] is not None:
        return str(row["blob_id"])
    file_id = str(row["drive_file_id"] or "")
    if not file_id or file_id.startswith(PENDING_PREFIX):
        return None
    size = int(row["size_bytes"])
    expected_md5 = str(row["content_hash"]) if row["content_hash"] else None
    with contextlib.suppress(DriveError):
        meta = client.get(file_id)
        live_size = int(meta.size)
        if meta.md5:
            expected_md5 = meta.md5
        hash_stale = meta.md5 is not None and row["content_hash"] is not None and meta.md5 != row["content_hash"]
        if live_size != size or hash_stale:
            with transaction(conn):
                conn.execute(
                    "UPDATE media SET size_bytes = ?, content_hash = COALESCE(?, content_hash) WHERE id = ?",
                    (live_size, meta.md5, media_id),
                )
        size = live_size

    digest = hashlib.md5(usedforsecurity=False)

    def pieces() -> Iterator[bytes]:
        offset = 0
        while offset < size:
            if cancelled():
                raise FetchCancelledError
            data = client.download(file_id, offset, min(size, offset + DOWNLOAD_CHUNK) - 1)
            if not data:
                raise DriveError("Drive returned fewer bytes than expected")
            digest.update(data)
            yield data
            offset += len(data)
            if on_bytes is not None:
                on_bytes(offset, size)

    observe = lanes.disk.observe if lanes is not None else None
    with contextlib.ExitStack() as held:
        if lanes is not None:
            held.enter_context(lanes.network.slot())
            held.enter_context(lanes.disk.slot())
        blob_id = blobs.put_stream(pieces(), observe=observe)
    try:
        got = blobs.plain_size(blob_id)
    except BlobCorruptError as exc:
        blobs.delete(blob_id)
        raise DriveError("downloaded blob is corrupt") from exc
    if got != size:
        blobs.delete(blob_id)
        raise DriveError("downloaded fewer bytes than expected")
    if expected_md5 and digest.hexdigest() != expected_md5:
        blobs.delete(blob_id)
        raise DriveError("downloaded content did not match Drive checksum")
    with transaction(conn):
        updated = conn.execute(
            "UPDATE media SET blob_id = ?, size_bytes = ?, content_hash = COALESCE(?, content_hash), "
            "sync_state = CASE WHEN sync_state = 'pinned' THEN 'pinned' ELSE 'cached' END "
            "WHERE id = ? AND blob_id IS NULL AND drive_file_id = ?",
            (blob_id, size, expected_md5, media_id, file_id),
        ).rowcount
    if updated:
        return blob_id
    blobs.delete(blob_id)
    again = conn.execute("SELECT blob_id FROM media WHERE id = ?", (media_id,)).fetchone()
    return str(again["blob_id"]) if again and again["blob_id"] else None


def reconcile_missing_blobs(catalog: Catalog, blobs: BlobStore) -> int:
    if not blobs.root.is_dir():
        return 0
    blobs.sweep_partials()
    conn = catalog.conn()
    rows = conn.execute(
        "SELECT id, blob_id FROM media WHERE source = 'drive' AND blob_id IS NOT NULL AND drive_file_id NOT LIKE ?",
        (_STAGED,),
    ).fetchall()
    gone = [(int(r["id"]), str(r["blob_id"])) for r in rows if not blobs.exists(str(r["blob_id"]))]
    with transaction(conn):
        for media_id, blob_id in gone:
            conn.execute(
                "UPDATE media SET blob_id = NULL, sync_state = CASE WHEN sync_state = 'pinned' THEN 'pinned' "
                "ELSE 'cloud' END WHERE id = ? AND blob_id = ?",
                (media_id, blob_id),
            )
    if gone:
        log.warning("%d local Drive copies were missing from the blob directory", len(gone))
    return len(gone)


class SyncDownloader:
    def __init__(
        self,
        catalog: Catalog,
        client: DriveClient,
        blobs: BlobStore,
        lanes: Lanes,
        on_change: Callable[[], None],
        *,
        idle_s: float = IDLE_S,
        clock: Callable[[], float] = time.monotonic,
        free_space: Callable[[], int | None] = lambda: None,
        after_fetch: Callable[[int], object] | None = None,
    ) -> None:
        self._free_space = free_space
        self._sizes: dict[int, int] = {}
        self._low_space = False
        self._catalog = catalog
        self._client = client
        self._blobs = blobs
        self._lanes = lanes
        self._on_change = on_change
        self._after_fetch = after_fetch
        self._idle_s = idle_s
        self._clock = clock
        self._lock = threading.Lock()
        self._inflight: set[int] = set()
        self._retry_at: dict[int, float] = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL, thread_name_prefix="drive-download")
        self._thread = threading.Thread(target=self._run, name="drive-download", daemon=True)
        self._done_files = 0
        self._done_bytes = 0
        self._last_error: str | None = None
        self._console = shared_progress()
        self._console_paused = False

    def start(self) -> None:
        self._thread.start()

    def poke(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=30)
        self._pool.shutdown(wait=True, cancel_futures=True)

    def busy(self) -> bool:
        with self._lock:
            return bool(self._inflight)

    def paused(self) -> bool:
        row = self._catalog.conn().execute("SELECT sync_paused FROM drive_state WHERE id = 1").fetchone()
        return bool(row and row["sync_paused"])

    def set_paused(self, paused: bool) -> None:
        with transaction(self._catalog.conn()) as conn:
            conn.execute("UPDATE drive_state SET sync_paused = ? WHERE id = 1", (int(paused),))
        if paused and not self._console_paused:
            self._console.pause()
            self._console_paused = True
        elif not paused:
            self._console_paused = False
        self._wake.set()
        self._on_change()

    def _halted(self) -> bool:
        return self._stop.is_set()

    def _refresh_console_totals(self) -> None:
        snap = self.progress()
        self._console.set_totals(
            remaining_files=snap["remaining_files"],
            remaining_bytes=snap["remaining_bytes"],
            done_files=snap["done_files"],
            done_bytes=snap["done_bytes"],
        )

    def _candidates(self, limit: int) -> list[int]:
        now = self._clock()
        with self._lock:
            skip = set(self._inflight) | {mid for mid, at in self._retry_at.items() if at > now}
            busy = sum(self._sizes.get(mid, 0) for mid in self._inflight)
        free = self._free_space()
        room = None if free is None else free - RESERVE_BYTES - busy
        rows = (
            self._catalog.conn()
            .execute(
                "SELECT id, size_bytes FROM media WHERE source = 'drive' AND sync_state = 'pinned' AND blob_id IS NULL "
                "AND status != 'missing' AND drive_file_id NOT LIKE ? "
                "ORDER BY important_effective DESC, size_bytes ASC, id ASC LIMIT ?",
                (_STAGED, limit + len(skip)),
            )
            .fetchall()
        )
        chosen: list[int] = []
        blocked = False
        for r in rows:
            mid, size = int(r["id"]), int(r["size_bytes"])
            if mid in skip:
                continue
            if room is not None and size > room:
                blocked = True
                continue
            chosen.append(mid)
            with self._lock:
                self._sizes[mid] = size
            if room is not None:
                room -= size
            if len(chosen) == limit:
                break
        self._low_space = blocked and not chosen and not busy
        return chosen

    def _fetch(self, media_id: int) -> bool:
        row = self._catalog.conn().execute("SELECT name, size_bytes FROM media WHERE id = ?", (media_id,)).fetchone()
        name = str(row["name"]) if row else f"#{media_id}"
        size = int(row["size_bytes"]) if row else 0
        self._console.begin(media_id, name, size)
        try:
            blob_id = fetch_blob(
                self._catalog,
                self._client,
                self._blobs,
                media_id,
                lanes=self._lanes,
                cancelled=self._should_cancel,
                on_bytes=lambda got, _total: self._console.update(media_id, got),
            )
        except FetchCancelledError:
            self._console.finish(media_id)
            return False
        except RETRYABLE as exc:
            self._console.finish(media_id)
            self._lanes.network.backoff()
            self._fail(media_id, RETRY_S, exc)
            return False
        except DriveError as exc:
            self._console.finish(media_id)
            self._fail(media_id, GIVE_UP_S, exc)
            return False
        if blob_id is None:
            self._console.finish(media_id)
            return False
        with self._lock:
            self._retry_at.pop(media_id, None)
            self._done_files += 1
            self._done_bytes += size
            self._last_error = None
        self._console.finish(media_id)
        self._refresh_console_totals()
        if self._after_fetch is not None:
            try:
                self._after_fetch(media_id)
            except Exception:
                log.exception("local sync after_fetch failed for media %s", media_id)
        return True

    def _should_cancel(self) -> bool:
        return self._stop.is_set() or self.paused()

    def _fail(self, media_id: int, delay: float, exc: Exception) -> None:
        log.info("local sync download failed: %s", failure_reason(exc))
        with self._lock:
            self._retry_at[media_id] = self._clock() + delay
            self._last_error = type(exc).__name__

    def run_once(self) -> int:
        conn = self._catalog.conn()
        if apply_scope(conn):
            self._on_change()
        if self.paused():
            if not self._console_paused:
                self._console.pause()
                self._console_paused = True
            return 0
        self._console_paused = False
        self._refresh_console_totals()
        done = 0
        while not self._halted():
            batch = self._candidates(MAX_PARALLEL)
            if not batch:
                break
            fetched = sum(1 for mid in batch if self._fetch(mid))
            if not fetched:
                break
            done += fetched
        if done:
            self._on_change()
        self._refresh_console_totals()
        return done

    def _job(self, media_id: int) -> None:
        try:
            if self._fetch(media_id):
                self._on_change()
        finally:
            with self._lock:
                self._inflight.discard(media_id)
            self._wake.set()

    def _pump(self) -> None:
        conn = self._catalog.conn()
        if apply_scope(conn):
            self._on_change()
        if self.paused():
            if not self._console_paused:
                self._console.pause()
                self._console_paused = True
            return
        self._console_paused = False
        self._refresh_console_totals()
        room = min(MAX_PARALLEL, self._lanes.network.limit + 1) - len(self._inflight)
        if room <= 0:
            return
        for media_id in self._candidates(room):
            with self._lock:
                self._inflight.add(media_id)
            self._pool.submit(self._job, media_id)

    def _run(self) -> None:
        try:
            if reconcile_missing_blobs(self._catalog, self._blobs):
                self._on_change()
        except RuntimeError:
            return
        while not self._stop.is_set():
            try:
                self._pump()
            except RuntimeError:
                return
            self._wake.wait(self._idle_s)
            self._wake.clear()

    def progress(self) -> SyncProgress:
        conn = self._catalog.conn()
        row = conn.execute(
            "SELECT count(*) AS files, COALESCE(sum(size_bytes), 0) AS bytes FROM media "
            "WHERE source = 'drive' AND sync_state = 'pinned' AND blob_id IS NULL AND status != 'missing' "
            "AND drive_file_id NOT LIKE ?",
            (_STAGED,),
        ).fetchone()
        with self._lock:
            return {
                "remaining_files": int(row["files"]),
                "remaining_bytes": int(row["bytes"]),
                "active": len(self._inflight),
                "done_files": self._done_files,
                "done_bytes": self._done_bytes,
                "paused": self.paused(),
                "low_space": self._low_space,
                "last_error": self._last_error,
            }
