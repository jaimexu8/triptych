from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from sqlite3 import Row

from triptych.catalog.db import Catalog, transaction
from triptych.library.archive_scope import deferred_media
from triptych.library.assets import AssetKind, Assets, local_copy
from triptych.media.formats import BROWSER_VIDEO_EXTS
from triptych.media.video import SHORT_VIDEO_MS

log = logging.getLogger(__name__)

_KEEP_LOCAL = "(important_effective = 1 OR sync_state = 'pinned')"
_KEEP_LOCAL_M = "(m.important_effective = 1 OR m.sync_state = 'pinned')"


def _fresh(kind: AssetKind) -> str:
    return (
        f"EXISTS (SELECT 1 FROM asset a WHERE a.media_id = m.id AND a.kind = '{kind}' "
        "AND a.source_mtime = m.mtime AND a.source_size = m.size_bytes)"
    )


def _missing(r: Row) -> list[AssetKind]:
    ext = str(r["ext"]).lower()
    kinds: list[AssetKind] = [] if r["thumb"] else ["thumb"]
    if r["type"] == "image":
        if ext in ("heic", "heif") and not r["display"]:
            kinds.append("display")
        return kinds
    if r["type"] != "video":
        return kinds
    if (r["duration_ms"] or 0) >= SHORT_VIDEO_MS and not r["reel"]:
        kinds.append("reel")
    if ext not in BROWSER_VIDEO_EXTS and not r["proxy"]:
        kinds.append("proxy")
    return kinds


@dataclass(frozen=True)
class WarmerStats:
    important_count: int
    protected_bytes: int
    missing_thumbs: int
    missing_reels: int
    missing_displays: int
    estimated_download_bytes: int


class Warmer:
    def __init__(self, catalog: Catalog, assets: Assets, on_change: Callable[[], None]) -> None:
        self._catalog = catalog
        self._assets = assets
        self._on_change = on_change

    def warm_all(self) -> int:
        conn = self._catalog.conn()
        rows = conn.execute(
            f"""
            SELECT m.id, m.type, m.ext, m.source
            FROM media m
            WHERE {_KEEP_LOCAL_M} AND m.status = 'ok' AND NOT {deferred_media()}
            """
        ).fetchall()
        with transaction(conn):
            for r in rows:
                self._record(r)
            conn.execute(
                f"""
                UPDATE warm_state SET protected = 0
                WHERE media_id IN (
                    SELECT ws.media_id FROM warm_state ws
                    JOIN media m ON m.id = ws.media_id
                    WHERE NOT {_KEEP_LOCAL_M} AND ws.protected = 1
                )
                """
            )
        return self._queue_missing(None)

    def warm_media(self, media_id: int) -> int:
        conn = self._catalog.conn()
        row = conn.execute(
            f"""
            SELECT m.id, m.type, m.ext, m.source
            FROM media m
            WHERE m.id = ? AND {_KEEP_LOCAL_M} AND m.status = 'ok' AND NOT {deferred_media()}
            """,
            (media_id,),
        ).fetchone()
        if row is not None:
            with transaction(conn):
                self._record(row)
        return self._queue_missing(media_id)

    def _record(self, r: Row) -> None:
        mid = int(r["id"])
        mtype = str(r["type"])
        ext = str(r["ext"]).lower()
        thumb_ready = int(self._assets.has(mid, "thumb"))
        reel_ready = int(self._assets.has(mid, "reel")) if mtype == "video" else 1
        needs_display = ext in ("heic", "heif")
        needs_proxy = mtype == "video" and ext not in BROWSER_VIDEO_EXTS
        display_ready = int(self._assets.has(mid, "display")) if needs_display else 1
        proxy_ready = int(self._assets.has(mid, "proxy")) if needs_proxy else 1
        preview_ready = int(bool(display_ready and proxy_ready))
        now = int(time.time() * 1000)
        self._catalog.conn().execute(
            """
            INSERT INTO warm_state (media_id, thumb_ready, reel_ready, preview_ready, protected, checked_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT (media_id) DO UPDATE SET
                thumb_ready = excluded.thumb_ready,
                reel_ready = excluded.reel_ready,
                preview_ready = excluded.preview_ready,
                protected = 1,
                checked_at = excluded.checked_at
            """,
            (mid, thumb_ready, reel_ready, preview_ready, now),
        )

    def _queue_missing(self, media_id: int | None) -> int:
        only = "" if media_id is None else "AND m.id = ?"
        rows = (
            self._catalog.conn()
            .execute(
                f"""
                SELECT m.id, m.type, m.ext, m.duration_ms,
                       {_fresh("thumb")} AS thumb, {_fresh("reel")} AS reel,
                       {_fresh("display")} AS display, {_fresh("proxy")} AS proxy
                FROM media m
                WHERE m.status = 'ok' AND m.type IN ('image', 'video', 'pdf') AND NOT {deferred_media()}
                  AND ({_KEEP_LOCAL_M} OR {local_copy()}) {only}
                ORDER BY m.id DESC
                """,
                () if media_id is None else (media_id,),
            )
            .fetchall()
        )
        queued = 0
        for r in rows:
            for kind in _missing(r):
                self._assets.queue(int(r["id"]), kind)
                queued += 1
        return queued

    def stats(self) -> WarmerStats:
        conn = self._catalog.conn()
        important_count = int(
            conn.execute(f"SELECT count(*) FROM media WHERE {_KEEP_LOCAL} AND status != 'missing'").fetchone()[0]
        )
        protected_bytes = int(
            conn.execute(
                f"""
                SELECT COALESCE(sum(a.bytes), 0)
                FROM asset a
                JOIN media m ON m.id = a.media_id
                WHERE {_KEEP_LOCAL_M}
                """
            ).fetchone()[0]
        )
        missing_thumbs = int(
            conn.execute(
                f"""
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'thumb'
                WHERE {_KEEP_LOCAL_M} AND m.status = 'ok' AND a.id IS NULL
                """
            ).fetchone()[0]
        )
        missing_reels = int(
            conn.execute(
                f"""
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'reel'
                WHERE {_KEEP_LOCAL_M} AND m.type = 'video' AND m.status = 'ok' AND a.id IS NULL
                """
            ).fetchone()[0]
        )
        missing_displays = int(
            conn.execute(
                f"""
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id
                    AND a.kind = CASE WHEN m.type = 'video' THEN 'proxy' ELSE 'display' END
                WHERE {_KEEP_LOCAL_M}
                  AND (
                      (m.type = 'image' AND lower(m.ext) IN ('heic', 'heif'))
                      OR (m.type = 'video' AND lower(m.ext) NOT IN ('mp4', 'm4v', 'mov', 'webm'))
                  )
                  AND m.status = 'ok' AND a.id IS NULL
                """
            ).fetchone()[0]
        )
        estimated_download = (missing_thumbs * 50_000) + (missing_reels * 20_000_000) + (missing_displays * 2_000_000)
        return WarmerStats(
            important_count=important_count,
            protected_bytes=protected_bytes,
            missing_thumbs=missing_thumbs,
            missing_reels=missing_reels,
            missing_displays=missing_displays,
            estimated_download_bytes=estimated_download,
        )
