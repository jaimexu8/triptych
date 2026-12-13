from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from triptych.blobs import BlobStore
from triptych.catalog.db import Catalog, Connection, natural_key, transaction
from triptych.drive.client import ChangesTokenExpiredError, DriveClient, DriveError, DriveNotFoundError
from triptych.drive.model import DriveFile
from triptych.drive.outbox import PENDING_PREFIX, Outbox, pending_targets
from triptych.drive.projects_shared import PREFIX as PROJECT_PREFIX
from triptych.drive.projects_shared import queue_project, sync_projects_from_drive
from triptych.drive.props import decode_important, decode_tags
from triptych.drive.reader import DriveReader
from triptych.drive.shared import DEFINITIONS, import_definitions, queue_definitions, tag_ids_by_uid
from triptych.library import tags
from triptych.library.folder_store import FolderStore
from triptych.media.formats import ext_of

log = logging.getLogger(__name__)
_UNCHANGED = "coalesce(media.content_hash, excluded.content_hash) IS excluded.content_hash"


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class SyncResult:
    full: bool
    changed: int


def reset_drive_catalog(
    conn: Connection,
    *,
    blobs: BlobStore | None = None,
    thumbs: BlobStore | None = None,
) -> None:
    file_blob_ids = [
        str(r["blob_id"])
        for r in conn.execute("SELECT blob_id FROM media WHERE source = 'drive' AND blob_id IS NOT NULL").fetchall()
    ]
    asset_blob_ids = [
        str(r["blob_id"])
        for r in conn.execute(
            "SELECT a.blob_id FROM asset a JOIN media m ON m.id = a.media_id WHERE m.source = 'drive'"
        ).fetchall()
    ]
    with transaction(conn):
        conn.execute("DELETE FROM sync_queue")
        conn.execute("DELETE FROM media WHERE source = 'drive'")
        conn.execute("DELETE FROM folder WHERE source = 'drive'")
        conn.execute(
            """
            UPDATE drive_state
            SET account = NULL,
                root_folder_id = NULL,
                changes_token = NULL,
                indexed_at = NULL,
                synced_at = NULL,
                last_error = NULL,
                pinned_folders = NULL
            WHERE id = 1
            """
        )
    if blobs is not None:
        for bid in file_blob_ids:
            blobs.delete(bid)
    if thumbs is not None:
        for bid in asset_blob_ids:
            thumbs.delete(bid)


class DriveSync:
    def __init__(
        self,
        catalog: Catalog,
        client: DriveClient,
        on_change: Callable[[], None],
        folder_stores: dict[int, FolderStore] | None = None,
        *,
        blobs: BlobStore | None = None,
        thumbs: BlobStore | None = None,
        reader: DriveReader | None = None,
    ) -> None:
        self._catalog = catalog
        self._client = client
        self._on_change = on_change
        self._folder_stores = folder_stores
        self._blobs = blobs
        self._thumbs = thumbs
        self._reader = reader
        self._lock = threading.Lock()

    def _state(self, conn: Connection) -> tuple[str | None, str | None]:
        row = conn.execute("SELECT changes_token, root_folder_id FROM drive_state WHERE id = 1").fetchone()
        return row["changes_token"], row["root_folder_id"]

    def _ensure_matching_account(self, conn: Connection) -> None:
        row = conn.execute("SELECT account, root_folder_id FROM drive_state WHERE id = 1").fetchone()
        if row is None:
            return
        saved_account = row["account"]
        saved_root = row["root_folder_id"]
        if (saved_account and saved_account != self._client.account()) or (
            saved_root and saved_root != self._client.root_id()
        ):
            log.info("drive account changed; resetting cached drive catalog")
            reset_drive_catalog(conn, blobs=self._blobs, thumbs=self._thumbs)
            self._on_change()

    def _sync_definitions(self, conn: Connection) -> None:
        try:
            data = self._client.read_appdata(DEFINITIONS)
        except DriveError:
            data = None
        with transaction(conn):
            if data is not None:
                needs_publish = import_definitions(conn, data)
                if needs_publish:
                    queue_definitions(conn)
            else:
                has_items = any(
                    conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in ("tag", "saved_view")
                )
                if has_items:
                    queue_definitions(conn)
        if data is not None:
            if self._folder_stores:
                tags.restore_all_folder_stores(conn, self._folder_stores)
            self._on_change()

    def _sync_projects(self, conn: Connection) -> None:
        try:
            names = self._client.list_appdata(PROJECT_PREFIX)
        except DriveError:
            return
        payloads: list[tuple[str, bytes]] = []
        for name in names:
            try:
                data = self._client.read_appdata(name)
            except DriveError:
                continue
            if data is not None:
                payloads.append((name, data))
        with transaction(conn):
            if payloads:
                sync_projects_from_drive(conn, payloads)
            else:
                for row in conn.execute("SELECT id FROM project").fetchall():
                    queue_project(conn, int(row["id"]))
        if payloads:
            self._on_change()

    def run_once(self) -> SyncResult:
        with self._lock:
            conn = self._catalog.conn()
            self._ensure_matching_account(conn)
            self._sync_definitions(conn)
            token, _ = self._state(conn)
            try:
                result = self._full_index(conn) if token is None else self._catch_up(conn, token)
            except ChangesTokenExpiredError:
                log.info("drive changes token expired; re-indexing")
                result = self._full_index(conn)
            except DriveError as exc:
                with transaction(conn):
                    conn.execute("UPDATE drive_state SET last_error = ? WHERE id = 1", (type(exc).__name__,))
                raise
            self._sync_projects(conn)
            with transaction(conn):
                conn.execute("UPDATE drive_state SET synced_at = ?, last_error = NULL WHERE id = 1", (_now_ms(),))
            return result

    def refresh_one(self, drive_id: str) -> None:
        with self._lock:
            conn = self._catalog.conn()
            _, root = self._state(conn)
            try:
                file = self._client.get(drive_id)
            except DriveNotFoundError:
                file = None
            with transaction(conn):
                if file is None or file.trashed:
                    self._remove(conn, drive_id)
                else:
                    tag_map = tag_ids_by_uid(conn)
                    self._upsert(conn, file, _now_ms(), tag_map)
                if root is not None:
                    self._resolve_tree(conn, root)
            tags.recompute_importance(conn)
        self._on_change()

    def _full_index(self, conn: Connection) -> SyncResult:
        token = self._client.start_page_token()
        root = self._client.root_id()
        scan = _now_ms()
        with transaction(conn):
            self._ensure_root(conn, root, scan)
            conn.execute(
                "UPDATE drive_state SET account = ?, root_folder_id = ? WHERE id = 1", (self._client.account(), root)
            )
        page_token: str | None = None
        changed = 0
        while True:
            page = self._client.list_files(page_token)
            with transaction(conn):
                held = pending_targets(conn)
                tag_map = tag_ids_by_uid(conn)
                for file in page.files:
                    if file.id in held:
                        self._touch(conn, file.id, scan)
                    else:
                        self._upsert(conn, file, scan, tag_map)
            changed += len(page.files)
            if page.files:
                self._on_change()
            page_token = page.next_page_token
            if page_token is None:
                break
        with transaction(conn):
            for held in pending_targets(conn):
                self._touch(conn, held, scan)
            local_only = f"{PENDING_PREFIX}%"
            conn.execute(
                "DELETE FROM folder WHERE source = 'drive' AND seen_scan != ? AND drive_folder_id NOT LIKE ?",
                (scan, local_only),
            )
            conn.execute(
                "UPDATE media SET status = 'missing' WHERE source = 'drive' AND seen_scan != ? "
                "AND status != 'missing' AND drive_file_id NOT LIKE ?",
                (scan, local_only),
            )
            self._resolve_tree(conn, root)
            conn.execute("UPDATE drive_state SET changes_token = ?, indexed_at = ? WHERE id = 1", (token, _now_ms()))
        tags.recompute_importance(conn)
        self._on_change()
        return SyncResult(full=True, changed=changed)

    def _catch_up(self, conn: Connection, token: str) -> SyncResult:
        _, root = self._state(conn)
        if root is None:
            return self._full_index(conn)
        changed = 0
        page_token = token
        scan = _now_ms()
        while True:
            page = self._client.changes(page_token)
            with transaction(conn):
                held = pending_targets(conn)
                tag_map = tag_ids_by_uid(conn)
                for change in page.changes:
                    if change.file_id in held:
                        continue
                    if change.removed or change.file is None or change.file.trashed:
                        self._remove(conn, change.file_id)
                    else:
                        self._upsert(conn, change.file, scan, tag_map)
                changed += len(page.changes)
                if page.changes:
                    self._resolve_tree(conn, root)
                if page.new_start_page_token is not None:
                    conn.execute("UPDATE drive_state SET changes_token = ? WHERE id = 1", (page.new_start_page_token,))
            if page.new_start_page_token is not None or page.next_page_token is None:
                break
            page_token = page.next_page_token
        if changed:
            tags.recompute_importance(conn)
            self._on_change()
        return SyncResult(full=False, changed=changed)

    def _ensure_root(self, conn: Connection, root: str, scan: int) -> None:
        conn.execute(
            """
            INSERT INTO folder (source, drive_folder_id, parent_id, rel_path, name, name_key, seen_scan)
            VALUES ('drive', ?, NULL, '', 'My Drive', ?, ?)
            ON CONFLICT (drive_folder_id) DO UPDATE SET seen_scan = excluded.seen_scan
            """,
            (root, natural_key("My Drive"), scan),
        )

    def _upsert(self, conn: Connection, file: DriveFile, scan: int, tag_map: dict[str, int]) -> None:
        if file.is_folder:
            conn.execute(
                """
                INSERT INTO folder (source, drive_folder_id, drive_parent_id, rel_path, name, name_key,
                                    important, seen_scan)
                VALUES ('drive', ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (drive_folder_id) DO UPDATE SET
                    drive_parent_id = excluded.drive_parent_id, name = excluded.name,
                    name_key = excluded.name_key, important = excluded.important, seen_scan = excluded.seen_scan
                """,
                (
                    file.id,
                    file.parent,
                    file.name,
                    file.name,
                    natural_key(file.name),
                    int(decode_important(file.app_properties)),
                    scan,
                ),
            )
            row = conn.execute("SELECT id FROM folder WHERE drive_folder_id = ?", (file.id,)).fetchone()
            if row is not None:
                wanted = {tag_map[u] for u in decode_tags(file.app_properties) if u in tag_map}
                current = {
                    int(r["tag_id"])
                    for r in conn.execute("SELECT tag_id FROM folder_tag WHERE folder_id = ?", (row["id"],))
                }
                if wanted != current:
                    tags.set_folder_tags(conn, int(row["id"]), sorted(wanted))
            return
        media_type = file.media_type
        if media_type is None:
            self._remove(conn, file.id)
            return
        if self._content_changed(conn, file):
            if self._reader is not None:
                self._reader.invalidate(file.id)
            self._drop_stale_blob(conn, file)
        conn.execute(
            f"""
            INSERT INTO media (source, drive_file_id, drive_parent_id, sync_state, rel_path, name, name_key,
                               content_hash, type, ext, width, height, duration_ms, size_bytes, mtime,
                               taken_at, camera, status, has_drive_thumb, important, seen_scan)
            VALUES ('drive', ?, ?, 'cloud', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, ?)
            ON CONFLICT (drive_file_id) DO UPDATE SET
                drive_parent_id = excluded.drive_parent_id, name = excluded.name, name_key = excluded.name_key,
                content_hash = excluded.content_hash, type = excluded.type, ext = excluded.ext,
                width = coalesce(excluded.width, iif({_UNCHANGED}, media.width, NULL)),
                height = coalesce(excluded.height, iif({_UNCHANGED}, media.height, NULL)),
                duration_ms = coalesce(excluded.duration_ms, iif({_UNCHANGED}, media.duration_ms, NULL)),
                size_bytes = excluded.size_bytes, mtime = excluded.mtime, taken_at = excluded.taken_at,
                camera = excluded.camera, status = 'ok', has_drive_thumb = excluded.has_drive_thumb,
                important = excluded.important, seen_scan = excluded.seen_scan
            """,
            (
                file.id,
                file.parent,
                file.name,
                file.name,
                natural_key(file.name),
                file.md5,
                media_type,
                ext_of(file.name),
                file.width,
                file.height,
                file.duration_ms,
                file.size,
                file.modified_ms,
                file.taken_ms,
                file.camera,
                int(file.has_thumbnail),
                int(decode_important(file.app_properties)),
                scan,
            ),
        )
        row = conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (file.id,)).fetchone()
        if row is not None:
            media_id = int(row["id"])
            uids = decode_tags(file.app_properties)
            new_tag_ids = {tag_map[u] for u in uids if u in tag_map}
            cur_rows = conn.execute("SELECT tag_id FROM media_tag WHERE media_id = ?", (media_id,)).fetchall()
            cur_tag_ids = {int(r["tag_id"]) for r in cur_rows}
            if new_tag_ids != cur_tag_ids:
                to_remove = cur_tag_ids - new_tag_ids
                to_add = new_tag_ids - cur_tag_ids
                if to_remove:
                    placeholders = ",".join("?" for _ in to_remove)
                    conn.execute(
                        f"DELETE FROM media_tag WHERE media_id = ? AND tag_id IN ({placeholders})",
                        (media_id, *to_remove),
                    )
                if to_add:
                    conn.executemany(
                        "INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", [(media_id, tid) for tid in to_add]
                    )

    def _content_changed(self, conn: Connection, file: DriveFile) -> bool:
        row = conn.execute(
            "SELECT content_hash, size_bytes FROM media WHERE drive_file_id = ?", (file.id,)
        ).fetchone()
        if row is None:
            return False
        if file.md5 is not None and row["content_hash"] is not None and row["content_hash"] != file.md5:
            return True
        return int(row["size_bytes"] or 0) != int(file.size or 0)

    def _drop_stale_blob(self, conn: Connection, file: DriveFile) -> None:
        row = conn.execute(
            "SELECT id, blob_id, content_hash FROM media WHERE drive_file_id = ? AND blob_id IS NOT NULL", (file.id,)
        ).fetchone()
        if row is None or row["content_hash"] is None or file.md5 is None or row["content_hash"] == file.md5:
            return
        conn.execute(
            "UPDATE media SET blob_id = NULL, sync_state = CASE WHEN sync_state = 'pinned' THEN 'pinned' "
            "ELSE 'cloud' END WHERE id = ?",
            (row["id"],),
        )
        if self._blobs is not None:
            self._blobs.delete(str(row["blob_id"]))

    def _touch(self, conn: Connection, drive_id: str, scan: int) -> None:
        conn.execute("UPDATE folder SET seen_scan = ? WHERE source = 'drive' AND drive_folder_id = ?", (scan, drive_id))
        conn.execute("UPDATE media SET seen_scan = ? WHERE source = 'drive' AND drive_file_id = ?", (scan, drive_id))

    def _remove(self, conn: Connection, file_id: str) -> None:
        conn.execute("DELETE FROM folder WHERE source = 'drive' AND drive_folder_id = ?", (file_id,))
        conn.execute(
            "UPDATE media SET status = 'missing' WHERE source = 'drive' AND drive_file_id = ? AND status != 'missing'",
            (file_id,),
        )

    def _resolve_tree(self, conn: Connection, root: str) -> None:
        rows = conn.execute(
            "SELECT id, drive_folder_id, drive_parent_id, parent_id, rel_path, name FROM folder WHERE source = 'drive'"
        ).fetchall()
        by_drive = {r["drive_folder_id"]: r for r in rows}
        paths: dict[str, str | None] = {root: ""}

        def path_of(drive_id: str) -> str | None:
            chain: list[str] = []
            current: str | None = drive_id
            while current is not None and current not in paths:
                if current in chain or current not in by_drive:
                    current = None
                    break
                chain.append(current)
                current = by_drive[current]["drive_parent_id"]
            base = paths.get(current) if current is not None else None
            for node in reversed(chain):
                base = (
                    None
                    if base is None
                    else (by_drive[node]["name"] if base == "" else f"{base}/{by_drive[node]['name']}")
                )
                paths[node] = base
            return paths[drive_id]

        updates: list[tuple[int | None, str, int]] = []
        gone: list[int] = []
        for r in rows:
            if r["drive_folder_id"] == root:
                continue
            path = path_of(r["drive_folder_id"])
            parent = by_drive.get(r["drive_parent_id"])
            if path is None or parent is None:
                gone.append(int(r["id"]))
            elif r["rel_path"] != path or r["parent_id"] != parent["id"]:
                updates.append((int(parent["id"]), path, int(r["id"])))
        conn.executemany("UPDATE folder SET parent_id = ?, rel_path = ? WHERE id = ?", updates)
        conn.executemany("DELETE FROM folder WHERE id = ?", [(i,) for i in gone])
        conn.execute(
            """
            UPDATE media SET
                folder_id = (
                    SELECT f.id FROM folder f WHERE f.source = 'drive' AND f.drive_folder_id = media.drive_parent_id
                ),
                rel_path = COALESCE(
                    (SELECT CASE f.rel_path WHEN '' THEN media.name ELSE f.rel_path || '/' || media.name END
                     FROM folder f WHERE f.source = 'drive' AND f.drive_folder_id = media.drive_parent_id),
                    media.name)
            WHERE source = 'drive' AND status != 'missing'
            """
        )
        conn.execute(
            "UPDATE media SET status = 'missing' WHERE source = 'drive' AND status != 'missing' AND folder_id IS NULL"
        )


FLUSH_PER_PASS = 200


class DrivePoller:
    def __init__(
        self,
        sync: DriveSync,
        outbox: Outbox,
        interval_s: Callable[[], float],
        after_sync: Callable[[], None] | None = None,
        flush_per_pass: int = FLUSH_PER_PASS,
    ) -> None:
        self._sync = sync
        self._flush_per_pass = flush_per_pass
        self._outbox = outbox
        self._interval_s = interval_s
        self._after_sync = after_sync
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._syncing = threading.Event()
        self._thread = threading.Thread(target=self._run, name="drive-sync", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def poke(self) -> None:
        self._wake.set()

    def busy(self) -> bool:
        return self._syncing.is_set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._syncing.set()
            try:
                self._outbox.flush(self._flush_per_pass)
                self._sync.run_once()
                if self._after_sync is not None:
                    self._after_sync()
                retry = self._outbox.next_attempt_in()
            except DriveError as exc:
                log.warning("drive sync failed: %s", type(exc).__name__)
                retry = None
            except RuntimeError:
                return
            except Exception:
                log.exception("drive sync failed")
                retry = None
            finally:
                self._syncing.clear()
            interval = self._interval_s()
            self._wake.wait(interval if retry is None else min(interval, retry))
            self._wake.clear()
