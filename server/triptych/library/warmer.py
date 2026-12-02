from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from triptych.catalog.db import Catalog, transaction
from triptych.jobs import Priority
from triptych.library.archive_scope import deferred_media
from triptych.library.assets import Assets
from triptych.media.formats import BROWSER_VIDEO_EXTS

log = logging.getLogger(__name__)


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
            WHERE m.important_effective = 1 AND m.status = 'ok' AND NOT {deferred_media()}
            """
        ).fetchall()
        queued = 0
        now = int(time.time() * 1000)
        with transaction(conn):
            for r in rows:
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
                conn.execute(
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
                if not thumb_ready:
                    self._assets.ensure(mid, "thumb", Priority.WARM)
                    queued += 1
                if not reel_ready:
                    self._assets.ensure(mid, "reel", Priority.WARM)
                    queued += 1
                if not display_ready:
                    self._assets.ensure(mid, "display", Priority.WARM)
                    queued += 1
                if not proxy_ready:
                    self._assets.ensure(mid, "proxy", Priority.WARM)
                    queued += 1
            conn.execute(
                """
                UPDATE warm_state SET protected = 0
                WHERE media_id IN (
                    SELECT ws.media_id FROM warm_state ws
                    JOIN media m ON m.id = ws.media_id
                    WHERE m.important_effective = 0 AND ws.protected = 1
                )
                """
            )
        return queued

    def warm_media(self, media_ids: list[int]) -> int:
        if not media_ids:
            return 0
        conn = self._catalog.conn()
        placeholders = ",".join("?" for _ in media_ids)
        rows = conn.execute(
            f"""
            SELECT m.id, m.type, m.ext
            FROM media m
            WHERE m.id IN ({placeholders}) AND m.important_effective = 1 AND m.status = 'ok'
            """,
            tuple(media_ids),
        ).fetchall()
        queued = 0
        now = int(time.time() * 1000)
        with transaction(conn):
            for r in rows:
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
                conn.execute(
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
                if not thumb_ready:
                    self._assets.ensure(mid, "thumb", Priority.WARM)
                    queued += 1
                if not reel_ready:
                    self._assets.ensure(mid, "reel", Priority.WARM)
                    queued += 1
                if not display_ready:
                    self._assets.ensure(mid, "display", Priority.WARM)
                    queued += 1
                if not proxy_ready:
                    self._assets.ensure(mid, "proxy", Priority.WARM)
                    queued += 1
        return queued

    def stats(self) -> WarmerStats:
        conn = self._catalog.conn()
        important_count = int(
            conn.execute("SELECT count(*) FROM media WHERE important_effective = 1 AND status != 'missing'").fetchone()[
                0
            ]
        )
        protected_bytes = int(
            conn.execute(
                """
                SELECT COALESCE(sum(a.bytes), 0)
                FROM asset a
                JOIN media m ON m.id = a.media_id
                WHERE m.important_effective = 1
                """
            ).fetchone()[0]
        )
        missing_thumbs = int(
            conn.execute(
                """
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'thumb'
                WHERE m.important_effective = 1 AND m.status = 'ok' AND a.id IS NULL
                """
            ).fetchone()[0]
        )
        missing_reels = int(
            conn.execute(
                """
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'reel'
                WHERE m.important_effective = 1 AND m.type = 'video' AND m.status = 'ok' AND a.id IS NULL
                """
            ).fetchone()[0]
        )
        missing_displays = int(
            conn.execute(
                """
                SELECT count(*)
                FROM media m
                LEFT JOIN asset a ON a.media_id = m.id
                    AND a.kind = CASE WHEN m.type = 'video' THEN 'proxy' ELSE 'display' END
                WHERE m.important_effective = 1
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
