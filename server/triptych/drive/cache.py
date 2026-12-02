from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from triptych.catalog.db import Connection, transaction
from triptych.drive.client import DriveError
from triptych.drive.outbox import PENDING_PREFIX
from triptych.session import Services

log = logging.getLogger(__name__)

_STAGED = f"{PENDING_PREFIX}%"


def get_storage_stats(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    state = conn.execute("SELECT * FROM drive_state WHERE id = 1").fetchone()
    pinned_row = conn.execute(
        "SELECT COALESCE(sum(size_bytes), 0) FROM media "
        "WHERE source = 'drive' AND sync_state = 'pinned' AND status != 'missing'"
    ).fetchone()
    pinned_bytes = int(pinned_row[0]) if pinned_row else 0

    cached_row = conn.execute(
        "SELECT COALESCE(sum(size_bytes), 0) FROM media "
        "WHERE source = 'drive' AND sync_state = 'cached' AND status != 'missing'"
    ).fetchone()
    cached_bytes = int(cached_row[0]) if cached_row else 0

    thumb_row = conn.execute("SELECT COALESCE(sum(bytes), 0) FROM asset").fetchone()
    thumb_bytes = int(thumb_row[0]) if thumb_row else 0

    pinned_folders: list[str] = json.loads(state["pinned_folders"]) if state and state["pinned_folders"] else []
    cache_limit = int(state["cache_limit_bytes"]) if state and state["cache_limit_bytes"] else 0
    keep_important = bool(state["keep_important_offline"]) if state and state["keep_important_offline"] else False

    warmer_stats = services.warmer.stats() if services.warmer is not None else None
    return {
        "pinned_bytes": pinned_bytes,
        "cached_bytes": cached_bytes,
        "thumb_bytes": thumb_bytes,
        "cache_limit_bytes": cache_limit,
        "pinned_folders": pinned_folders,
        "keep_important_offline": keep_important,
        "warmer": (
            {
                "important_count": warmer_stats.important_count,
                "protected_bytes": warmer_stats.protected_bytes,
                "missing_thumbs": warmer_stats.missing_thumbs,
                "missing_reels": warmer_stats.missing_reels,
                "missing_displays": warmer_stats.missing_displays,
                "estimated_download_bytes": warmer_stats.estimated_download_bytes,
            }
            if warmer_stats
            else None
        ),
    }


def update_storage_config(
    services: Services,
    *,
    cache_limit_bytes: int | None = None,
    keep_important_offline: bool | None = None,
    pinned_folders: list[str] | None = None,
    on_change: Callable[[], None] | None = None,
) -> dict[str, Any]:
    with services.edits:
        conn = services.catalog.conn()
        with transaction(conn):
            if cache_limit_bytes is not None:
                conn.execute("UPDATE drive_state SET cache_limit_bytes = ? WHERE id = 1", (cache_limit_bytes,))
            if keep_important_offline is not None:
                conn.execute(
                    "UPDATE drive_state SET keep_important_offline = ? WHERE id = 1", (int(keep_important_offline),)
                )
            if pinned_folders is not None:
                conn.execute("UPDATE drive_state SET pinned_folders = ? WHERE id = 1", (json.dumps(pinned_folders),))
                _apply_pinned_folders(conn, pinned_folders)
        if cache_limit_bytes is not None and cache_limit_bytes > 0:
            evict_cached_files(services, cache_limit_bytes)
        if keep_important_offline and services.warmer:
            services.warmer.warm_all()
        if on_change is not None:
            on_change()
        return get_storage_stats(services)


def _apply_pinned_folders(conn: Connection, pinned_folders: list[str]) -> None:
    if "*" in pinned_folders:
        conn.execute("UPDATE media SET sync_state = 'pinned' WHERE source = 'drive'")
        return
    folder_ids: set[str] = set()
    for pf in pinned_folders:
        if pf.isdigit():
            row = conn.execute(
                "SELECT drive_folder_id FROM folder WHERE id = ? AND source = 'drive'", (int(pf),)
            ).fetchone()
            if row and row["drive_folder_id"]:
                folder_ids.add(str(row["drive_folder_id"]))
        else:
            folder_ids.add(pf)
    if not folder_ids:
        conn.execute("UPDATE media SET sync_state = 'cached' WHERE source = 'drive' AND sync_state = 'pinned'")
        return

    all_drive_folder_ids = set(folder_ids)
    added = True
    while added:
        added = False
        rows = conn.execute(
            "SELECT drive_folder_id, drive_parent_id FROM folder WHERE source = 'drive' AND drive_folder_id IS NOT NULL"
        ).fetchall()
        for r in rows:
            fid = str(r["drive_folder_id"])
            pid = str(r["drive_parent_id"]) if r["drive_parent_id"] else None
            if pid in all_drive_folder_ids and fid not in all_drive_folder_ids:
                all_drive_folder_ids.add(fid)
                added = True
    placeholders = ",".join("?" for _ in all_drive_folder_ids)
    conn.execute(
        f"UPDATE media SET sync_state = 'pinned' WHERE source = 'drive' AND drive_parent_id IN ({placeholders})",
        tuple(all_drive_folder_ids),
    )
    conn.execute(
        f"UPDATE media SET sync_state = 'cached' WHERE source = 'drive' "
        f"AND sync_state = 'pinned' AND drive_parent_id NOT IN ({placeholders})",
        tuple(all_drive_folder_ids),
    )


def cache_drive_file(services: Services, media_id: int, on_change: Callable[[], None] | None = None) -> str | None:
    with services.edits:
        conn = services.catalog.conn()
        row = conn.execute(
            "SELECT drive_file_id, size_bytes, sync_state, blob_id FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        if row is None or not row["drive_file_id"]:
            return None
        if row["blob_id"] is not None:
            return str(row["blob_id"])
        reader = services.drive_reader
        blobs = services.blobs
        if reader is None or blobs is None:
            return None
        try:
            data = reader.read_all(str(row["drive_file_id"]), int(row["size_bytes"]))
        except DriveError:
            return None
        blob_id = blobs.put(data)
        with transaction(conn):
            new_state = "pinned" if row["sync_state"] == "pinned" else "cached"
            conn.execute("UPDATE media SET blob_id = ?, sync_state = ? WHERE id = ?", (blob_id, new_state, media_id))
        state = conn.execute("SELECT cache_limit_bytes FROM drive_state WHERE id = 1").fetchone()
        limit = int(state["cache_limit_bytes"]) if state and state["cache_limit_bytes"] else 0
        if limit > 0 and new_state == "cached":
            evict_cached_files(services, limit)
        if on_change is not None:
            on_change()
        return blob_id


def evict_cached_files(services: Services, limit_bytes: int) -> int:
    conn = services.catalog.conn()
    total_row = conn.execute(
        """
        SELECT COALESCE(sum(size_bytes), 0)
        FROM media
        WHERE source = 'drive' AND sync_state = 'cached' AND important_effective = 0 AND blob_id IS NOT NULL
              AND drive_file_id NOT LIKE ?
        """,
        (_STAGED,),
    ).fetchone()
    total = int(total_row[0]) if total_row else 0
    if total <= limit_bytes:
        return 0
    excess = total - limit_bytes
    rows = conn.execute(
        """
        SELECT id, blob_id, size_bytes
        FROM media
        WHERE source = 'drive' AND sync_state = 'cached' AND important_effective = 0 AND blob_id IS NOT NULL
              AND drive_file_id NOT LIKE ?
        ORDER BY COALESCE(last_opened_at, 0) ASC, id ASC
        """,
        (_STAGED,),
    ).fetchall()
    freed = 0
    removed = 0
    blobs = services.blobs
    with transaction(conn):
        for r in rows:
            if freed >= excess:
                break
            conn.execute("UPDATE media SET sync_state = 'cloud', blob_id = NULL WHERE id = ?", (r["id"],))
            if blobs is not None:
                blobs.delete(str(r["blob_id"]))
            freed += int(r["size_bytes"])
            removed += 1
    return removed


def free_space(services: Services, on_change: Callable[[], None] | None = None) -> dict[str, int]:
    with services.edits:
        freed_assets = services.assets.free_unprotected()
        conn = services.catalog.conn()
        rows = conn.execute(
            """
            SELECT id, blob_id, size_bytes
            FROM media
            WHERE source = 'drive' AND sync_state = 'cached' AND important_effective = 0 AND blob_id IS NOT NULL
              AND drive_file_id NOT LIKE ?
            """,
            (_STAGED,),
        ).fetchall()
        freed_files = 0
        freed_bytes = 0
        blobs = services.blobs
        with transaction(conn):
            for r in rows:
                conn.execute("UPDATE media SET sync_state = 'cloud', blob_id = NULL WHERE id = ?", (r["id"],))
                if blobs is not None:
                    blobs.delete(str(r["blob_id"]))
                freed_bytes += int(r["size_bytes"])
                freed_files += 1
        if on_change is not None:
            on_change()
        return {
            "freed_assets": freed_assets,
            "freed_files": freed_files,
            "freed_bytes": freed_bytes,
        }
