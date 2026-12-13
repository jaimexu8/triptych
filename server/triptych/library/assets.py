from __future__ import annotations

import io
import json
import logging
import time
from collections.abc import Callable, Generator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from triptych.blobs import BlobStore
from triptych.catalog.db import Catalog, Row, transaction
from triptych.contained import OpenedFile, SourceRoot, UnsafePathError, open_contained, open_contained_fd
from triptych.drive.client import DriveClient, DriveError
from triptych.drive.reader import DriveReader
from triptych.jobs import ExpectedJobError, Priority, WorkQueue
from triptych.lanes import Lane
from triptych.library.media_range import MediaRangeServer, MediaSource
from triptych.media import imaging, pdf, video

log = logging.getLogger(__name__)

AssetKind = Literal["thumb", "reel", "display", "proxy"]

BACKGROUND: dict[AssetKind, Priority] = {
    "thumb": Priority.THUMB,
    "reel": Priority.PREVIEW,
    "display": Priority.PREVIEW,
    "proxy": Priority.TRANSCODE,
}


def local_copy(alias: str = "m") -> str:
    return f"({alias}.source = 'local' OR {alias}.blob_id IS NOT NULL)"


@dataclass(frozen=True)
class ReelSettings:
    clip_ms: int = 1500
    max_clips: int = 10


@dataclass(frozen=True)
class Asset:
    data: bytes
    meta: dict[str, object]


@dataclass(frozen=True)
class _VideoReaders:
    blobs: BlobStore | None
    drive_reader: DriveReader | None
    roots: dict[int, SourceRoot]


@dataclass(frozen=True)
class BlobAsset:
    blob_id: str
    size_bytes: int
    meta: dict[str, object]


_EVICTABLE = f"m.important_effective = 0 AND m.sync_state != 'pinned' AND NOT {local_copy()}"


class NotGeneratedError(ExpectedJobError):
    pass


class Assets:
    def __init__(
        self,
        catalog: Catalog,
        blobs: BlobStore,
        *,
        work: WorkQueue,
        transcode: Lane,
        roots: dict[int, SourceRoot],
        reel_settings: Callable[[], ReelSettings],
        on_change: Callable[[], None],
        drive: DriveClient | None = None,
        drive_reader: DriveReader | None = None,
        file_blobs: BlobStore | None = None,
    ) -> None:
        self._drive = drive
        self._drive_reader = drive_reader
        self._file_blobs = file_blobs
        self._catalog = catalog
        self._blobs = blobs
        self._work = work
        self._transcode = transcode
        self._roots = roots
        self._reel_settings = reel_settings
        self._on_change = on_change

    def set_drive(self, drive: DriveClient | None, drive_reader: DriveReader | None) -> None:
        self._drive = drive
        self._drive_reader = drive_reader

    def _source(self, media_id: int) -> tuple[SourceRoot, str, Row] | None:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT local_folder_id, rel_path, type, ext, mtime, size_bytes, duration_ms, status "
                "FROM media WHERE id = ?",
                (media_id,),
            )
            .fetchone()
        )
        if row is None or row["local_folder_id"] is None:
            return None
        root = self._roots.get(int(row["local_folder_id"]))
        if root is None:
            return None
        return root, str(row["rel_path"]), row

    def _fresh_meta(self, kind: AssetKind) -> dict[str, object]:
        if kind == "reel":
            settings = self._reel_settings()
            return {"clip_ms": settings.clip_ms, "max_clips": settings.max_clips}
        return {}

    def has(self, media_id: int, kind: AssetKind) -> bool:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT a.blob_id, a.meta FROM asset a JOIN media m ON m.id = a.media_id "
                "WHERE a.media_id = ? AND a.kind = ? AND a.source_mtime = m.mtime AND a.source_size = m.size_bytes",
                (media_id, kind),
            )
            .fetchone()
        )
        if row is None:
            return False
        meta: dict[str, object] = json.loads(row["meta"]) if row["meta"] else {}
        return not any(meta.get(k) != v for k, v in self._fresh_meta(kind).items())

    def get_blob(self, media_id: int, kind: AssetKind) -> BlobAsset | None:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT a.blob_id, a.bytes, a.meta FROM asset a JOIN media m ON m.id = a.media_id "
                "WHERE a.media_id = ? AND a.kind = ? AND a.source_mtime = m.mtime AND a.source_size = m.size_bytes",
                (media_id, kind),
            )
            .fetchone()
        )
        if row is None:
            return None
        meta: dict[str, object] = json.loads(row["meta"]) if row["meta"] else {}
        if any(meta.get(k) != v for k, v in self._fresh_meta(kind).items()):
            return None
        blob_id = str(row["blob_id"])
        if not self._blobs.path_for(blob_id).is_file():
            return None
        return BlobAsset(blob_id=blob_id, size_bytes=int(row["bytes"]), meta=meta)

    def read_range(self, blob_id: str, start: int, length: int) -> bytes:
        return self._blobs.read_range(blob_id, start, length)

    def get(self, media_id: int, kind: AssetKind) -> Asset | None:
        blob = self.get_blob(media_id, kind)
        if blob is None:
            return None
        try:
            return Asset(self._blobs.get(blob.blob_id), blob.meta)
        except FileNotFoundError:
            return None

    def ensure(self, media_id: int, kind: AssetKind, priority: Priority) -> Future[object]:
        pool = "transcode" if kind == "proxy" else "general"
        return self._work.submit((kind, media_id), priority, lambda: self._generate(media_id, kind), pool=pool)

    def queue(self, media_id: int, kind: AssetKind) -> Future[object]:
        return self.ensure(media_id, kind, BACKGROUND[kind])

    def _generate(self, media_id: int, kind: AssetKind) -> bool:
        if self.get_blob(media_id, kind) is not None:
            return True
        source = self._source(media_id)
        if source is None:
            if kind == "thumb" and not self._has_file_blob(media_id) and self._drive_thumbnail(media_id):
                return True
            if kind in ("thumb", "display") and self._drive_image(media_id, kind):
                return True
            if kind == "thumb" and self._drive_video_thumb(media_id):
                return True
            if kind == "thumb" and self._drive_pdf_thumb(media_id):
                return True
            if kind == "proxy" and self._drive_video_proxy(media_id):
                return True
            if kind == "reel" and self._drive_video_reel(media_id):
                return True
            raise NotGeneratedError("media is not available locally")
        root, rel, row = source

        def opener() -> OpenedFile:
            return open_contained_fd(root, rel)

        meta = self._fresh_meta(kind)
        mtime, size = int(row["mtime"]), int(row["size_bytes"])
        duration_ms: int | None = row["duration_ms"]
        try:
            if kind == "thumb":
                if row["type"] == "image":
                    with open_contained(root, rel) as opened, opened.reader() as src:
                        data = imaging.thumbnail(src)
                elif row["type"] == "video":
                    data = video.poster(opener, duration_ms)
                elif row["type"] == "pdf":
                    with open_contained(root, rel) as opened, opened.reader() as src:
                        data = pdf.thumbnail(src)
                else:
                    raise NotGeneratedError("no thumbnail for this type")
            elif kind == "display":
                with open_contained(root, rel) as opened, opened.reader() as src:
                    data = imaging.display_copy(src)
            elif kind == "proxy":
                if row["type"] != "video":
                    raise NotGeneratedError("no proxy for this type")
                with self._transcode.slot():
                    data = video.transcode_proxy(opener, duration_ms)
            else:
                clips = self._reel_clips(duration_ms, meta)
                data = video.reel(opener, clips)
        except (UnsafePathError, OSError) as exc:
            raise NotGeneratedError(f"source refused ({type(exc).__name__})") from exc
        except (imaging.ImageUnreadableError, video.VideoError, pdf.PdfError) as exc:
            if kind == "thumb":
                self._mark_unreadable(media_id, exc)
            raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, kind, data, meta, (mtime, size))
        return True

    def _reel_clips(self, duration_ms: int | None, meta: dict[str, object]) -> list[video.ReelClip]:
        settings = self._reel_settings()
        clips = video.reel_plan(duration_ms or 0, settings.clip_ms, settings.max_clips)
        if not clips:
            raise NotGeneratedError("video is too short for a reel")
        meta["clips"] = [{"source_ms": c.source_ms, "clip_ms": c.clip_ms} for c in clips]
        meta["duration_ms"] = duration_ms
        return clips

    def _has_file_blob(self, media_id: int) -> bool:
        row = self._catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (media_id,)).fetchone()
        return (
            row is not None
            and row["blob_id"] is not None
            and self._file_blobs is not None
            and self._file_blobs.exists(str(row["blob_id"]))
        )

    def _drive_thumbnail(self, media_id: int) -> bool:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT drive_file_id, has_drive_thumb, mtime, size_bytes FROM media WHERE id = ? AND source = 'drive'",
                (media_id,),
            )
            .fetchone()
        )
        if row is None or self._drive is None or not row["has_drive_thumb"]:
            return False
        try:
            data = self._drive.thumbnail(row["drive_file_id"])
        except DriveError as exc:
            raise NotGeneratedError(f"drive thumbnail unavailable ({type(exc).__name__})") from exc
        if data is None:
            return False
        self._store(media_id, "thumb", data, {}, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    def _drive_image(self, media_id: int, kind: AssetKind) -> bool:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT drive_file_id, blob_id, type, mtime, size_bytes FROM media WHERE id = ? AND source = 'drive'",
                (media_id,),
            )
            .fetchone()
        )
        if row is None or row["type"] != "image":
            return False
        data = self._drive_bytes(row)
        if data is None:
            return False
        try:
            rendered = imaging.thumbnail_from_bytes(data) if kind == "thumb" else imaging.display_copy(io.BytesIO(data))
        except imaging.ImageUnreadableError as exc:
            if kind == "thumb":
                self._mark_unreadable(media_id, exc)
            raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, kind, rendered, {}, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    def _drive_pdf_thumb(self, media_id: int) -> bool:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT drive_file_id, blob_id, type, mtime, size_bytes FROM media WHERE id = ? AND source = 'drive'",
                (media_id,),
            )
            .fetchone()
        )
        if row is None or row["type"] != "pdf":
            return False
        data = self._drive_bytes(row)
        if data is None:
            return False
        try:
            rendered = pdf.thumbnail(data)
        except pdf.PdfError as exc:
            self._mark_unreadable(media_id, exc)
            raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, "thumb", rendered, {}, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    def _drive_video_row(self, media_id: int) -> Row | None:
        row = (
            self._catalog.conn()
            .execute(
                "SELECT drive_file_id, blob_id, type, ext, mtime, size_bytes, duration_ms "
                "FROM media WHERE id = ? AND source = 'drive'",
                (media_id,),
            )
            .fetchone()
        )
        if row is None or row["type"] != "video":
            return None
        return row

    def _drive_video_thumb(self, media_id: int) -> bool:
        row = self._drive_video_row(media_id)
        if row is None:
            return False
        with self._drive_video_url(media_id, row) as url:
            if url is None:
                return False
            try:
                rendered = video.poster_from_url(url, row["duration_ms"])
            except video.VideoError as exc:
                self._mark_unreadable(media_id, exc)
                raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, "thumb", rendered, {}, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    def _drive_video_proxy(self, media_id: int) -> bool:
        row = self._drive_video_row(media_id)
        if row is None:
            return False
        with self._drive_video_url(media_id, row) as url:
            if url is None:
                return False
            try:
                with self._transcode.slot():
                    rendered = video.transcode_proxy_from_url(url, row["duration_ms"])
            except video.VideoError as exc:
                raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, "proxy", rendered, {}, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    def _drive_video_reel(self, media_id: int) -> bool:
        row = self._drive_video_row(media_id)
        if row is None:
            return False
        meta = self._fresh_meta("reel")
        clips = self._reel_clips(row["duration_ms"], meta)
        with self._drive_video_url(media_id, row) as url:
            if url is None:
                return False
            try:
                rendered = video.reel_from_url(url, clips)
            except video.VideoError as exc:
                raise NotGeneratedError(str(exc)) from exc
        self._store(media_id, "reel", rendered, meta, (int(row["mtime"]), int(row["size_bytes"])))
        return True

    @contextmanager
    def _drive_video_url(self, media_id: int, row: Row) -> Generator[str | None]:
        blob_id = str(row["blob_id"]) if row["blob_id"] is not None else None
        if blob_id is None or self._file_blobs is None or not self._file_blobs.exists(blob_id):
            blob_id = None
        if blob_id is None and self._drive_reader is None:
            yield None
            return
        src = MediaSource(
            media_id=media_id,
            source="drive",
            size_bytes=int(row["size_bytes"]),
            ext=str(row["ext"] or ""),
            blob_id=blob_id,
            drive_file_id=str(row["drive_file_id"]),
            local_folder_id=None,
            rel_path=None,
        )
        readers = _VideoReaders(self._file_blobs, self._drive_reader, self._roots)
        with MediaRangeServer(readers) as server:
            yield server.register(src)

    def _drive_bytes(self, row: Row) -> bytes | None:
        if row["blob_id"] is not None and self._file_blobs is not None:
            try:
                return self._file_blobs.get(str(row["blob_id"]))
            except FileNotFoundError:
                pass
        if self._drive_reader is None:
            return None
        try:
            return self._drive_reader.read_all(str(row["drive_file_id"]), int(row["size_bytes"]))
        except DriveError as exc:
            raise NotGeneratedError(f"drive file unavailable ({type(exc).__name__})") from exc

    def _mark_unreadable(self, media_id: int, exc: Exception) -> None:
        with transaction(self._catalog.conn()) as conn:
            conn.execute(
                "UPDATE media SET status = 'error', error = ? WHERE id = ? AND status = 'ok'",
                (f"cannot render preview ({type(exc).__name__})", media_id),
            )
        self._on_change()

    def _store(
        self, media_id: int, kind: AssetKind, data: bytes, meta: dict[str, object], source: tuple[int, int]
    ) -> None:
        mtime, size = source
        blob_id = self._blobs.put(data)
        conn = self._catalog.conn()
        with transaction(conn):
            conn.execute(
                "INSERT INTO asset (media_id, kind, blob_id, bytes, meta, source_mtime, source_size, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (media_id, kind) DO UPDATE SET "
                "blob_id = excluded.blob_id, bytes = excluded.bytes, meta = excluded.meta, "
                "source_mtime = excluded.source_mtime, source_size = excluded.source_size, "
                "created_at = excluded.created_at",
                (media_id, kind, blob_id, len(data), json.dumps(meta), mtime, size, int(time.time() * 1000)),
            )
        self.collect_removed()
        self._on_change()
        self.evict()

    def collect_removed(self) -> int:
        conn = self._catalog.conn()
        removed = [str(r["blob_id"]) for r in conn.execute("SELECT blob_id FROM asset_removed")]
        for blob_id in removed:
            self._blobs.delete(blob_id)
        with transaction(conn):
            conn.executemany("DELETE FROM asset_removed WHERE blob_id = ?", [(b,) for b in removed])
        return len(removed)

    def sweep_orphans(self) -> int:
        self.collect_removed()
        referenced = {r[0] for r in self._catalog.conn().execute("SELECT blob_id FROM asset")}
        removed = 0
        for blob_id in self._blobs.all_ids() - referenced:
            self._blobs.delete(blob_id)
            removed += 1
        return removed

    def evict(self, cap_bytes: int = 2 * (1 << 30)) -> int:
        conn = self._catalog.conn()
        total_row = conn.execute(
            f"""
            SELECT COALESCE(sum(a.bytes), 0)
            FROM asset a
            JOIN media m ON m.id = a.media_id
            WHERE {_EVICTABLE}
            """
        ).fetchone()
        total = int(total_row[0]) if total_row else 0
        if total <= cap_bytes:
            return 0
        excess = total - cap_bytes
        evict_rows = conn.execute(
            f"""
            SELECT a.id, a.bytes
            FROM asset a
            JOIN media m ON m.id = a.media_id
            WHERE {_EVICTABLE}
            ORDER BY a.created_at ASC
            """
        ).fetchall()
        removed = 0
        freed = 0
        with transaction(conn):
            for r in evict_rows:
                if freed >= excess:
                    break
                conn.execute("DELETE FROM asset WHERE id = ?", (r["id"],))
                freed += int(r["bytes"])
                removed += 1
        if removed:
            self.collect_removed()
            self._on_change()
        return removed

    def free_unprotected(self) -> int:
        return self.evict(cap_bytes=0)
