from __future__ import annotations

import logging
import os
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from triptych.catalog.db import Catalog, Connection, DatabaseError, Row, natural_key, transaction
from triptych.contained import SourceRoot, UnsafePathError, open_contained, open_contained_dir
from triptych.library import tags
from triptych.library.folder_store import STORE_DIR, FolderStore
from triptych.media.formats import as_media_type, classify, ext_of
from triptych.media.probe import ProbeError, content_hash, probe

log = logging.getLogger(__name__)

BATCH = 500
PROCESS_CHUNK = 25


_RESTORABLE = """
    SELECT media_id FROM action_log
    WHERE action IN ('trash', 'copy') AND undone = (action = 'copy') AND media_id IS NOT NULL
    UNION
    SELECT json_extract(m.value, '$.id') FROM action_log, json_each(action_log.before_state, '$.media') m
    WHERE action_log.action = 'trash' AND action_log.undone = 0 AND action_log.media_id IS NULL
    UNION
    SELECT json_extract(m.value, '$.id') FROM action_log, json_each(action_log.after_state, '$.media') m
    WHERE action_log.action = 'copy' AND action_log.undone = 1 AND action_log.media_id IS NULL
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def _skip(name: str) -> bool:
    return name.startswith(".") or name == STORE_DIR


def _prefix_bounds(rel_dir: str) -> tuple[str, str]:
    return rel_dir + "/", rel_dir + "0"


def _parent(rel: str) -> str:
    parent = str(PurePosixPath(rel).parent)
    return "" if parent == "." else parent


def _list_dir(root: SourceRoot, rel_dir: str) -> list[tuple[str, os.stat_result | None]]:
    fd = open_contained_dir(root, rel_dir)
    found: list[tuple[str, os.stat_result | None]] = []
    try:
        with os.scandir(fd) as entries:
            for entry in entries:
                if _skip(entry.name):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        found.append((entry.name, None))
                    elif entry.is_file(follow_symlinks=False) and classify(entry.name) is not None:
                        found.append((entry.name, entry.stat(follow_symlinks=False)))
                except OSError:
                    continue
    finally:
        os.close(fd)
    return found


@dataclass(frozen=True)
class _Ctx:
    conn: Connection
    lf_id: int
    root: SourceRoot
    root_name: str
    scan_id: int


@dataclass(frozen=True)
class ScanFolder:
    local_folder_id: int


@dataclass(frozen=True)
class PathEvent:
    local_folder_id: int
    kind: Literal["created", "modified", "deleted", "moved"]
    rel_path: str
    is_dir: bool
    dest_rel_path: str | None = None


@dataclass(frozen=True)
class PurgeMissing:
    pass


@dataclass(frozen=True)
class _Stop:
    pass


Command = ScanFolder | PathEvent | PurgeMissing | _Stop


def _reindexes_same_file(a: Command, b: Command) -> bool:
    return (
        isinstance(a, PathEvent)
        and isinstance(b, PathEvent)
        and not a.is_dir
        and not b.is_dir
        and a.kind in ("created", "modified")
        and b.kind in ("created", "modified")
        and (a.local_folder_id, a.rel_path) == (b.local_folder_id, b.rel_path)
    )


class Indexer:
    def __init__(
        self,
        catalog: Catalog,
        roots: dict[int, SourceRoot],
        on_change: Callable[[], None],
        on_indexed: Callable[[int, str], object],
        *,
        folder_stores: dict[int, FolderStore] | None = None,
        on_purged: Callable[[], object] = lambda: None,
    ) -> None:
        self._catalog = catalog
        self._roots = roots
        self._on_change = on_change
        self._on_indexed = on_indexed
        self._on_purged = on_purged
        self._folder_stores = folder_stores
        self._commands: queue.Queue[Command] = queue.Queue()
        self._scan_ids: dict[int, int] = {}
        self._has_pending = True
        self._outstanding = 0
        self._count_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="indexer", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._commands.put(_Stop())
            self._thread.join(timeout=30)

    def post(self, command: ScanFolder | PathEvent | PurgeMissing) -> None:
        with self._count_lock:
            self._outstanding += 1
        self._commands.put(command)

    def busy(self) -> bool:
        return self._thread.is_alive() and (self._has_pending or self._outstanding > 0)

    def _settle(self, taken: int) -> None:
        with self._count_lock:
            self._outstanding -= taken

    def run_until_idle(self) -> None:
        conn = self._catalog.conn()
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                if not self._process_chunk(conn):
                    self._purge_missing(conn)
                    return
                continue
            if isinstance(command, _Stop):
                return
            self._handle(conn, command)
            self._settle(1)

    def _run(self) -> None:
        conn = self._catalog.conn()
        while True:
            try:
                command = self._commands.get(block=not self._has_pending)
            except queue.Empty:
                if not self._advance(conn):
                    return
                continue
            taken, burst = self._burst(command)
            for queued in burst:
                if isinstance(queued, _Stop):
                    return
                try:
                    self._handle(conn, queued)
                except Exception as exc:
                    log.warning("index command failed: %s", type(exc).__name__)
            self._settle(taken)
            if not self._advance(conn):
                return

    def _burst(self, first: Command) -> tuple[int, list[Command]]:
        burst = [first]
        while len(burst) < BATCH:
            try:
                burst.append(self._commands.get_nowait())
            except queue.Empty:
                break
        coalesced: list[Command] = []
        for command in burst:
            if coalesced and _reindexes_same_file(coalesced[-1], command):
                coalesced[-1] = command
            else:
                coalesced.append(command)
        return len(burst), coalesced

    def _advance(self, conn: Connection) -> bool:
        try:
            if not self._process_chunk(conn):
                self._purge_missing(conn)
                self._has_pending = False
        except RuntimeError:
            return False
        except DatabaseError as exc:
            log.warning("indexing step failed: %s", type(exc).__name__)
        return True

    def _handle(self, conn: Connection, command: ScanFolder | PathEvent | PurgeMissing) -> None:
        if isinstance(command, PurgeMissing):
            self._purge_missing(conn)
            return
        if isinstance(command, ScanFolder):
            self.scan(conn, command.local_folder_id)
        else:
            self._apply_event(conn, command)
        self._has_pending = True

    def _ctx(self, conn: Connection, lf_id: int) -> _Ctx | None:
        root = self._roots.get(lf_id)
        if root is None:
            return None
        row = conn.execute("SELECT host_path FROM local_folder WHERE id = ?", (lf_id,)).fetchone()
        host_path = str(row["host_path"]) if row is not None else str(root)
        return _Ctx(conn, lf_id, root, PurePosixPath(host_path).name or host_path, self._scan_ids.get(lf_id, 0))

    def scan(self, conn: Connection, lf_id: int) -> None:
        if lf_id not in self._roots:
            return
        self._scan_ids[lf_id] = now_ms()
        ctx = self._ctx(conn, lf_id)
        if ctx is None:
            return
        try:
            os.close(open_contained_dir(ctx.root))
        except (OSError, UnsafePathError) as exc:
            log.warning("local folder %s can't be opened safely: %s", lf_id, type(exc).__name__)
            conn.execute("UPDATE local_folder SET state = 'unavailable' WHERE id = ?", (lf_id,))
            self._on_change()
            return
        conn.execute("UPDATE local_folder SET state = 'scanning' WHERE id = ?", (lf_id,))
        self._walk(ctx, "")
        with transaction(conn):
            conn.execute(
                "UPDATE media SET status = 'missing' "
                "WHERE local_folder_id = ? AND seen_scan != ? AND status != 'missing'",
                (lf_id, ctx.scan_id),
            )
            conn.execute("DELETE FROM folder WHERE local_folder_id = ? AND seen_scan != ?", (lf_id, ctx.scan_id))
            conn.execute("UPDATE local_folder SET state = 'ready', last_scan_at = ? WHERE id = ?", (now_ms(), lf_id))
        self._on_change()

    def _walk(self, ctx: _Ctx, start_rel: str) -> None:
        conn = ctx.conn
        pending_rows = 0
        conn.execute("BEGIN IMMEDIATE")
        try:
            stack = [start_rel]
            while stack:
                rel_dir = stack.pop()
                folder_id = self._ensure_folder(ctx, rel_dir)
                try:
                    found = _list_dir(ctx.root, rel_dir)
                except (OSError, UnsafePathError):
                    continue
                for name, st in found:
                    rel = f"{rel_dir}/{name}" if rel_dir else name
                    if st is None:
                        stack.append(rel)
                        continue
                    self._upsert_file(ctx, folder_id, rel, st)
                    pending_rows += 1
                    if pending_rows % BATCH == 0:
                        conn.execute("COMMIT")
                        self._on_change()
                        conn.execute("BEGIN IMMEDIATE")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        self._on_change()

    def _ensure_folder(self, ctx: _Ctx, rel_dir: str) -> int:
        conn = ctx.conn
        row = conn.execute(
            "SELECT id FROM folder WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, rel_dir)
        ).fetchone()
        if row is not None:
            conn.execute("UPDATE folder SET seen_scan = ? WHERE id = ?", (ctx.scan_id, row[0]))
            if not rel_dir:
                conn.execute(
                    "UPDATE folder SET name = ?, name_key = ? WHERE id = ? AND name != ?",
                    (ctx.root_name, natural_key(ctx.root_name), row[0], ctx.root_name),
                )
            return int(row[0])
        if rel_dir:
            parent_id: int | None = self._ensure_folder(ctx, _parent(rel_dir))
            name = PurePosixPath(rel_dir).name
        else:
            parent_id = None
            name = ctx.root_name
        cur = conn.execute(
            "INSERT INTO folder (source, local_folder_id, parent_id, rel_path, name, name_key, seen_scan) "
            "VALUES ('local', ?, ?, ?, ?, ?, ?)",
            (ctx.lf_id, parent_id, rel_dir, name, natural_key(name), ctx.scan_id),
        )
        return int(cur.lastrowid or 0)

    def _upsert_file(self, ctx: _Ctx, folder_id: int, rel: str, st: os.stat_result) -> None:
        name = PurePosixPath(rel).name
        media_type = classify(name)
        if media_type is None:
            return
        ctx.conn.execute(
            """
            INSERT INTO media (source, local_folder_id, folder_id, rel_path, name, name_key, type, ext,
                               size_bytes, mtime, status, seen_scan)
            VALUES ('local', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            ON CONFLICT (local_folder_id, rel_path) DO UPDATE SET
                seen_scan = excluded.seen_scan,
                folder_id = excluded.folder_id,
                status = CASE
                    WHEN media.size_bytes != excluded.size_bytes OR media.mtime != excluded.mtime
                         OR media.status = 'missing' THEN 'pending'
                    ELSE media.status END,
                size_bytes = excluded.size_bytes,
                mtime = excluded.mtime
            """,
            (
                ctx.lf_id,
                folder_id,
                rel,
                name,
                natural_key(name),
                media_type,
                ext_of(name),
                st.st_size,
                int(st.st_mtime * 1000),
                ctx.scan_id,
            ),
        )

    def _process_chunk(self, conn: Connection) -> bool:
        rows = conn.execute(
            "SELECT id, local_folder_id, rel_path, type FROM media WHERE status = 'pending' ORDER BY id LIMIT ?",
            (PROCESS_CHUNK,),
        ).fetchall()
        if not rows:
            return False
        done: list[tuple[int, int]] = []
        for row in rows:
            if done and not self._commands.empty():
                break
            done.append((int(row["local_folder_id"]), self._process_one(conn, row)))
        if done:
            if self._folder_stores:
                by_lf: dict[int, list[int]] = {}
                for lf_id, mid in done:
                    by_lf.setdefault(lf_id, []).append(mid)
                for lf_id, mids in by_lf.items():
                    store = self._folder_stores.get(lf_id)
                    if store is not None:
                        tags.restore_folder_store(conn, lf_id, store, media_ids=mids)
            tags.recompute_importance(conn, [mid for _, mid in done])
        self._on_change()
        return True

    def _process_one(self, conn: Connection, row: Row) -> int:
        media_id, lf_id, media_type = int(row["id"]), int(row["local_folder_id"]), str(row["type"])
        root = self._roots.get(lf_id)
        if root is None:
            return media_id
        try:
            with open_contained(root, row["rel_path"]) as opened:
                size, mtime = opened.size, opened.mtime_ms
                info = probe(opened, as_media_type(media_type))
                digest = content_hash(opened)
        except FileNotFoundError:
            conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (media_id,))
            return media_id
        except UnsafePathError as exc:
            conn.execute("UPDATE media SET status = 'error', error = ? WHERE id = ?", (f"refused: {exc}", media_id))
            return media_id
        except ProbeError as exc:
            conn.execute("UPDATE media SET status = 'error', error = ? WHERE id = ?", (str(exc), media_id))
            return media_id
        except OSError as exc:
            conn.execute(
                "UPDATE media SET status = 'error', error = ? WHERE id = ?",
                (f"unreadable file ({type(exc).__name__})", media_id),
            )
            return media_id
        with transaction(conn):
            target = media_id
            moved = conn.execute(
                "SELECT id FROM media WHERE local_folder_id = ? AND status = 'missing' AND content_hash = ? "
                f"AND size_bytes = ? AND id != ? AND id NOT IN ({_RESTORABLE}) ORDER BY id LIMIT 1",
                (lf_id, digest, size, media_id),
            ).fetchone()
            if moved is not None:
                target = int(moved[0])
                current = conn.execute(
                    "SELECT folder_id, rel_path, name, name_key, type, ext, seen_scan FROM media WHERE id = ?",
                    (media_id,),
                ).fetchone()
                conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
                conn.execute(
                    "UPDATE media SET folder_id = ?, rel_path = ?, name = ?, name_key = ?, type = ?, ext = ?, "
                    "seen_scan = ? WHERE id = ?",
                    (*tuple(current), target),
                )
            conn.execute(
                """
                UPDATE media SET width = ?, height = ?, duration_ms = ?, taken_at = ?, camera = ?,
                    content_hash = ?, size_bytes = ?, mtime = ?, status = 'ok', error = NULL
                WHERE id = ?
                """,
                (info.width, info.height, info.duration_ms, info.taken_at, info.camera, digest, size, mtime, target),
            )
        self._on_indexed(target, media_type)
        return target

    def _purge_missing(self, conn: Connection) -> None:
        cur = conn.execute(f"DELETE FROM media WHERE status = 'missing' AND id NOT IN ({_RESTORABLE})")
        if cur.rowcount:
            self._on_purged()
            self._on_change()

    def _apply_event(self, conn: Connection, event: PathEvent) -> None:
        ctx = self._ctx(conn, event.local_folder_id)
        if ctx is None:
            return
        if event.kind == "moved" and event.dest_rel_path is not None:
            if event.is_dir:
                self._move_dir(ctx, event.rel_path, event.dest_rel_path)
            else:
                self._move_file(ctx, event.rel_path, event.dest_rel_path)
        elif event.kind == "deleted":
            self._mark_missing(ctx, event.rel_path, event.is_dir)
        elif event.is_dir:
            if event.kind == "created":
                self._walk(ctx, event.rel_path)
        else:
            self._index_file_at(ctx, event.rel_path)
        self._on_change()

    def _mark_missing(self, ctx: _Ctx, rel: str, is_dir: bool) -> None:
        with transaction(ctx.conn) as conn:
            if is_dir:
                lo, hi = _prefix_bounds(rel)
                conn.execute(
                    "UPDATE media SET status = 'missing' WHERE local_folder_id = ? AND rel_path >= ? AND rel_path < ?",
                    (ctx.lf_id, lo, hi),
                )
                conn.execute("DELETE FROM folder WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, rel))
            else:
                conn.execute(
                    "UPDATE media SET status = 'missing' WHERE local_folder_id = ? AND rel_path = ?",
                    (ctx.lf_id, rel),
                )

    def _index_file_at(self, ctx: _Ctx, rel: str) -> None:
        try:
            with open_contained(ctx.root, rel) as opened:
                st = os.fstat(opened.fd)
        except (OSError, UnsafePathError):
            return
        with transaction(ctx.conn):
            folder_id = self._ensure_folder(ctx, _parent(rel))
            self._upsert_file(ctx, folder_id, rel, st)

    def _move_file(self, ctx: _Ctx, src: str, dest: str) -> None:
        name = PurePosixPath(dest).name
        media_type = classify(name)
        if _skip(name) or media_type is None:
            self._mark_missing(ctx, src, is_dir=False)
            return
        with transaction(ctx.conn) as conn:
            folder_id = self._ensure_folder(ctx, _parent(dest))
            existing_dest = conn.execute(
                "SELECT id FROM media WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, dest)
            ).fetchone()
            if existing_dest is not None:
                conn.execute("DELETE FROM media WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, src))
                return
            existing = conn.execute(
                "SELECT id FROM media WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, src)
            ).fetchone()
            conn.execute("DELETE FROM media WHERE local_folder_id = ? AND rel_path = ?", (ctx.lf_id, dest))
            if existing is not None:
                conn.execute(
                    "UPDATE media SET rel_path = ?, name = ?, name_key = ?, folder_id = ?, ext = ?, type = ? "
                    "WHERE id = ?",
                    (dest, name, natural_key(name), folder_id, ext_of(name), media_type, existing[0]),
                )
                return
        self._index_file_at(ctx, dest)

    def _move_dir(self, ctx: _Ctx, src: str, dest: str) -> None:
        lo, hi = _prefix_bounds(src)
        with transaction(ctx.conn) as conn:
            registered = conn.execute(
                "SELECT rel_path FROM folder WHERE local_folder_id = ? AND rel_path IN (?, ?)", (ctx.lf_id, src, dest)
            ).fetchall()
            if [r[0] for r in registered] == [dest]:
                return
            parent_id = self._ensure_folder(ctx, _parent(dest))
            conn.execute(
                "DELETE FROM folder WHERE local_folder_id = ? AND (rel_path = ? OR (rel_path >= ? AND rel_path < ?))",
                (ctx.lf_id, dest, *_prefix_bounds(dest)),
            )
            conn.execute(
                "UPDATE folder SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? "
                "AND (rel_path = ? OR (rel_path >= ? AND rel_path < ?))",
                (dest, len(src) + 1, ctx.lf_id, src, lo, hi),
            )
            new_name = PurePosixPath(dest).name
            conn.execute(
                "UPDATE folder SET parent_id = ?, name = ?, name_key = ? WHERE local_folder_id = ? AND rel_path = ?",
                (parent_id, new_name, natural_key(new_name), ctx.lf_id, dest),
            )
            conn.execute(
                "UPDATE media SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? "
                "AND rel_path >= ? AND rel_path < ?",
                (dest, len(src) + 1, ctx.lf_id, lo, hi),
            )
