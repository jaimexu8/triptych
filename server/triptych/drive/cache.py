from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from triptych.catalog.db import transaction
from triptych.drive.client import DriveError
from triptych.drive.downloader import fetch_blob
from triptych.drive.outbox import PENDING_PREFIX
from triptych.drive.scope import apply_scope, load_scope, save_scope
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
                folders = [f for f in pinned_folders if f != "*"]
                conn.execute("UPDATE drive_state SET pinned_folders = ? WHERE id = 1", (json.dumps(folders),))
                if "*" in pinned_folders:
                    save_scope(conn, replace(load_scope(conn), mode="everything", include_archive=True))
        if pinned_folders is not None:
            apply_scope(conn)
            if services.drive_downloader is not None:
                services.drive_downloader.poke()
        if cache_limit_bytes is not None and cache_limit_bytes > 0:
            evict_cached_files(services, cache_limit_bytes)
        if keep_important_offline and services.warmer:
            services.warmer.warm_all()
        if on_change is not None:
            on_change()
        return get_storage_stats(services)


def cache_drive_file(services: Services, media_id: int, on_change: Callable[[], None] | None = None) -> str | None:
    conn = services.catalog.conn()
    row = conn.execute("SELECT blob_id FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        return None
    if row["blob_id"] is not None:
        return str(row["blob_id"])
    if services.drive is None or services.blobs is None:
        return None
    try:
        blob_id = fetch_blob(services.catalog, services.drive, services.blobs, media_id)
    except DriveError:
        return None
    if blob_id is None:
        return None
    with services.edits:
        state = conn.execute("SELECT cache_limit_bytes FROM drive_state WHERE id = 1").fetchone()
        limit = int(state["cache_limit_bytes"]) if state and state["cache_limit_bytes"] else 0
        if limit > 0:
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
