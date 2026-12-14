from __future__ import annotations

import concurrent.futures
import itertools
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from triptych.api.deps import ServicesDep, StateDep
from triptych.api.http import NO_STORE, attachment, bytes_response, fd_response, range_response
from triptych.catalog.db import Row, transaction
from triptych.contained import OpenedFile, SourceRoot, UnsafePathError, open_contained_fd
from triptych.drive.client import DriveError
from triptych.jobs import Priority
from triptych.library import batch_jobs, browse, downloads, exporter, tags
from triptych.library.assets import AssetKind, NotGeneratedError
from triptych.library.exporter import open_media_stream
from triptych.library.indexer import now_ms
from triptych.media import pdf, video
from triptych.media.formats import BROWSER_IMAGE_EXTS, BROWSER_VIDEO_EXTS, MIME
from triptych.session import Services

router = APIRouter(prefix="/api")

PAGE_MAX = 500
INTERACTIVE_WAIT_S = 60


class BrowseParams(BaseModel):
    view: browse.View = "sources"
    folder_id: int | None = None
    flat: bool = False
    sort: browse.SortField = "name"
    desc: bool = False
    seed: int = 0
    search: str = ""

    def query(self) -> browse.BrowseQuery:
        return browse.BrowseQuery(self.view, self.folder_id, self.flat, self.sort, self.desc, self.seed, self.search)


BrowseQ = Annotated[BrowseParams, Query()]


def _query(params: BrowseParams, services: Services) -> browse.BrowseQuery:
    q = browse.resolve_view(services.catalog.conn(), params.query())
    if q.view == "folder" and q.folder_id is None:
        raise HTTPException(status_code=400, detail="folder_id is required")
    return q


@router.get("/browse")
def browse_page(
    params: BrowseQ,
    services: ServicesDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=0, le=PAGE_MAX)] = 200,
) -> dict[str, object]:
    q = _query(params, services)
    conn = services.catalog.conn()
    try:
        nf, nm = browse.counts(conn, q)
        items = browse.page(conn, q, offset, limit)
        crumbs = browse.breadcrumb(conn, q.folder_id) if q.view == "folder" and q.folder_id else []
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc
    return {"total": nf + nm, "folders": nf, "media": nm, "offset": offset, "items": items, "breadcrumb": crumbs}


@router.get("/browse/keys")
def browse_keys(
    params: BrowseQ,
    services: ServicesDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=0, le=100_000)] = 1000,
) -> dict[str, object]:
    q = _query(params, services)
    try:
        return {"offset": offset, "keys": browse.keys(services.catalog.conn(), q, offset, limit)}
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc


class SelectionBody(BaseModel):
    view: BrowseParams
    all: bool = False
    keys: list[str] = Field(default_factory=list[str])


def _parse_keys(keys: list[str]) -> tuple[set[int], set[int]]:
    folders: set[int] = set()
    media: set[int] = set()
    for key in keys:
        kind, _, raw = key.partition(":")
        if not raw.isdigit() or kind not in ("f", "m"):
            raise HTTPException(status_code=400, detail="bad selection key")
        (folders if kind == "f" else media).add(int(raw))
    return folders, media


@router.post("/selection/resolve")
def selection_resolve(body: SelectionBody, services: ServicesDep) -> dict[str, list[int]]:
    q = _query(body.view, services)
    folders, media = _parse_keys(body.keys)
    try:
        folder_ids, media_ids = browse.resolve(services.catalog.conn(), q, browse.Selection(body.all, folders, media))
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc
    return {"media_ids": media_ids, "folder_ids": folder_ids}


@router.post("/selection/summary")
def selection_summary(body: SelectionBody, services: ServicesDep) -> dict[str, int]:
    q = _query(body.view, services)
    folders, media = _parse_keys(body.keys)
    try:
        count, size = browse.summarize(services.catalog.conn(), q, browse.Selection(body.all, folders, media))
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc
    return {"count": count, "bytes": size}


def _media_row(services: Services, media_id: int) -> Row:
    row = (
        services.catalog.conn()
        .execute(
            "SELECT m.*, lf.host_path FROM media m LEFT JOIN local_folder lf ON lf.id = m.local_folder_id "
            "WHERE m.id = ?",
            (media_id,),
        )
        .fetchone()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="no such media")
    return row


def _open_local(services: Services, row: Row) -> tuple[SourceRoot, str, OpenedFile]:
    root = services.roots.get(int(row["local_folder_id"])) if row["local_folder_id"] is not None else None
    if root is None:
        raise HTTPException(status_code=404, detail="media is not available")
    rel = str(row["rel_path"])
    try:
        return root, rel, open_contained_fd(root, rel)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="media is not available") from exc
    except (OSError, UnsafePathError) as exc:
        raise HTTPException(status_code=403, detail="media path refused") from exc


@router.get("/media/{media_id}")
def media_info(media_id: int, services: ServicesDep) -> dict[str, object]:
    row = _media_row(services, media_id)
    ext = row["ext"]
    if row["type"] == "image":
        view = "image" if ext in BROWSER_IMAGE_EXTS else "display"
    elif row["type"] == "video":
        view = "video" if ext in BROWSER_VIDEO_EXTS else "stream"
    elif row["type"] == "pdf":
        view = "pdf"
    else:
        view = "none"
    crumbs = browse.breadcrumb(services.catalog.conn(), row["folder_id"]) if row["folder_id"] else []
    conn = services.catalog.conn()
    tag_rows = tags.get_media_tags(conn, media_id)

    return {
        "id": row["id"],
        "name": row["name"],
        "path": "/".join([row["host_path"] or "", row["rel_path"]]),
        "rel_path": row["rel_path"],
        "type": row["type"],
        "ext": ext,
        "width": row["width"],
        "height": row["height"],
        "duration_ms": row["duration_ms"],
        "size_bytes": row["size_bytes"],
        "mtime": row["mtime"],
        "taken_at": row["taken_at"],
        "camera": row["camera"],
        "status": row["status"],
        "error": row["error"],
        "folder_id": row["folder_id"],
        "breadcrumb": crumbs,
        "tags": [r["name"] for r in tag_rows],
        "tag_details": [
            {
                "id": r["id"],
                "name": r["name"],
                "path": r["path"],
                "color": r["color"],
                "parent_id": r["parent_id"],
                "group_id": r["parent_id"],
                "group_name": r["group_name"],
            }
            for r in tag_rows
        ],
        "important": bool(row["important_effective"]),
        "important_direct": bool(row["important"]),
        "importance_reason": row["important_reason"],
        "view": view,
        "pages": _pdf_pages(services, media_id) if view == "pdf" else None,
    }


def _pdf_pages(services: Services, media_id: int) -> list[dict[str, float]] | None:
    try:
        with open_media_stream(services, media_id) as src:
            sizes = pdf.page_sizes(src)
    except (pdf.PdfError, OSError, DriveError, RuntimeError, UnsafePathError):
        return None
    return [{"w": size.width, "h": size.height} for size in sizes]


class PdfPagesBody(BaseModel):
    media_ids: list[int] = Field(min_length=1, max_length=1000)
    archive: bool = False


@router.post("/pdf/pages-to-images", status_code=202)
def pdf_pages_to_images(body: PdfPagesBody, services: ServicesDep) -> dict[str, object]:
    if body.archive and services.drive is None:
        raise HTTPException(status_code=409, detail="Connect Google Drive to archive files")
    try:
        job = batch_jobs.enqueue_pdf_pages(services, body.media_ids, archive=body.archive)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"queued": True, "job": job}


PDF_PAGE_WIDTHS = (480, 960, 1440, 1920, 2560)


@router.get("/media/{media_id}/pages/{page}")
def pdf_page(media_id: int, page: int, request: Request, services: ServicesDep, width: int = 960) -> Response:
    row = _media_row(services, media_id)
    if row["type"] != "pdf":
        raise HTTPException(status_code=400, detail="not a pdf")
    bucket = next((w for w in PDF_PAGE_WIDTHS if w >= width), PDF_PAGE_WIDTHS[-1])
    try:
        with open_media_stream(services, media_id) as src:
            data = pdf.render_page(src, page - 1, bucket)
    except pdf.PdfError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, DriveError, RuntimeError, UnsafePathError) as exc:
        raise HTTPException(status_code=404, detail="pdf is not available") from exc
    return bytes_response(request, data, "image/jpeg")


@router.post("/media/{media_id}/opened", status_code=204)
def media_opened(media_id: int, services: ServicesDep, st: StateDep) -> None:
    with transaction(services.catalog.conn()) as conn:
        conn.execute("UPDATE media SET last_opened_at = ? WHERE id = ?", (now_ms(), media_id))
    st.bump()


def _asset_or_wait(services: Services, media_id: int, kind: AssetKind, wait: bool) -> bytes | None:
    found = services.assets.get(media_id, kind)
    if found is not None:
        return found.data
    future = services.assets.ensure(media_id, kind, Priority.INTERACTIVE)
    if not wait:
        return None
    try:
        future.result(timeout=INTERACTIVE_WAIT_S)
    except NotGeneratedError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except concurrent.futures.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="still generating") from exc
    again = services.assets.get(media_id, kind)
    return again.data if again else None


@router.get("/media/{media_id}/thumb")
def media_thumb(media_id: int, request: Request, services: ServicesDep, wait: bool = False) -> Response:
    data = _asset_or_wait(services, media_id, "thumb", wait=wait)
    if data is None:
        return Response(status_code=404, headers=NO_STORE)
    return bytes_response(request, data, "image/jpeg")


class ThumbRequest(BaseModel):
    ids: list[int] = Field(max_length=1000)


@router.post("/thumbs/request", status_code=204)
def request_thumbs(body: ThumbRequest, services: ServicesDep) -> None:
    for media_id in body.ids:
        if services.assets.get(media_id, "thumb") is None:
            services.assets.ensure(media_id, "thumb", Priority.INTERACTIVE)


def _drive_response(services: Services, row: Row, request: Request) -> Response:
    blob_id = row["blob_id"]
    blobs = services.blobs
    if blob_id is not None and blobs is not None:
        size = int(row["size_bytes"])

        def blob_body(start: int, end: int) -> Iterator[bytes]:
            yield blobs.read_range(str(blob_id), start, end - start + 1)

        return range_response(request, size, MIME.get(row["ext"], "application/octet-stream"), blob_body)

    reader = services.drive_reader
    if reader is None:
        raise HTTPException(status_code=404, detail="media is not available")
    file_id = str(row["drive_file_id"])
    size = int(row["size_bytes"])

    def body(start: int, end: int) -> Iterator[bytes]:
        pieces = reader.read(file_id, start, end)
        try:
            first = next(pieces, b"")
        except DriveError as exc:
            raise HTTPException(status_code=503, detail="Google Drive can't be reached") from exc
        return itertools.chain([first], pieces)

    return range_response(request, size, MIME.get(row["ext"], "application/octet-stream"), body)


@router.get("/media/{media_id}/file")
def media_file(media_id: int, request: Request, services: ServicesDep) -> Response:
    row = _media_row(services, media_id)
    if row["source"] == "drive":
        return _drive_response(services, row, request)
    _, _, opened = _open_local(services, row)
    return fd_response(request, opened, MIME.get(row["ext"], "application/octet-stream"))


class DownloadBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])


@router.post("/downloads")
def start_download(body: DownloadBody, services: ServicesDep) -> dict[str, object]:
    try:
        download = downloads.plan(services.catalog.conn(), body.media_ids, body.folder_ids)
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc
    except downloads.NothingToDownloadError as exc:
        raise HTTPException(status_code=400, detail="nothing to download") from exc
    if services.drive_reader is None and any(e.cloud_only for e in download.entries):
        raise HTTPException(status_code=503, detail="Google Drive can't be reached")
    token = services.downloads.issue(download)
    return {"url": f"/api/downloads/{token}", "name": download.filename, "count": len(download.entries)}


@router.get("/downloads/{token}")
def fetch_download(token: str, request: Request, services: ServicesDep) -> Response:
    download = services.downloads.take(token)
    if download is None:
        raise HTTPException(status_code=404, detail="download expired")
    if download.single:
        response = media_file(download.entries[0].media_id, request, services)
    else:
        body = downloads.zip_stream(download.entries, lambda media_id: open_media_stream(services, media_id))
        response = StreamingResponse(body, media_type="application/zip", headers=NO_STORE)
    response.headers["Content-Disposition"] = attachment(download.filename)
    return response


@router.get("/media/{media_id}/display")
def media_display(media_id: int, request: Request, services: ServicesDep) -> Response:
    row = _media_row(services, media_id)
    if row["type"] != "image":
        raise HTTPException(status_code=400, detail="not an image")
    data = _asset_or_wait(services, media_id, "display", wait=True)
    if data is None:
        raise HTTPException(status_code=404, detail="no display copy")
    return bytes_response(request, data, "image/jpeg")


_PROXY_READ_CHUNK = 256 * 1024


@router.get("/media/{media_id}/stream")
def media_stream(media_id: int, request: Request, services: ServicesDep) -> Response:
    row = _media_row(services, media_id)
    if row["type"] != "video":
        raise HTTPException(status_code=400, detail="not a video")
    blob = services.assets.get_blob(media_id, "proxy")
    if blob is None:
        future = services.assets.ensure(media_id, "proxy", Priority.INTERACTIVE)
        try:
            future.result(timeout=INTERACTIVE_WAIT_S)
        except NotGeneratedError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except concurrent.futures.TimeoutError as exc:
            raise HTTPException(status_code=504, detail="still generating") from exc
        blob = services.assets.get_blob(media_id, "proxy")
    if blob is None:
        raise HTTPException(status_code=404, detail="no video proxy")
    blob_id = blob.blob_id

    def body(start: int, end: int) -> Iterator[bytes]:
        offset = start
        while offset <= end:
            length = min(_PROXY_READ_CHUNK, end - offset + 1)
            piece = services.assets.read_range(blob_id, offset, length)
            if not piece:
                return
            yield piece
            offset += len(piece)

    return range_response(request, blob.size_bytes, "video/mp4", body)


@router.get("/media/{media_id}/reel-info")
def reel_info(media_id: int, services: ServicesDep) -> dict[str, object]:
    row = _media_row(services, media_id)
    if row["type"] != "video":
        raise HTTPException(status_code=400, detail="not a video")
    duration = row["duration_ms"] or 0
    if duration < video.SHORT_VIDEO_MS:
        return {"status": "source", "duration_ms": duration}
    found = services.assets.get(media_id, "reel")
    if found is None:
        services.assets.ensure(media_id, "reel", Priority.INTERACTIVE)
        return {"status": "pending", "duration_ms": duration}
    return {"status": "ready", "duration_ms": duration, "clips": found.meta.get("clips", [])}


@router.get("/media/{media_id}/reel")
def reel_bytes(media_id: int, request: Request, services: ServicesDep) -> Response:
    found = services.assets.get(media_id, "reel")
    if found is None:
        return Response(status_code=404, headers=NO_STORE)
    return bytes_response(request, found.data, "video/mp4")


@router.get("/folders")
def list_folders(services: ServicesDep) -> dict[str, object]:
    rows = (
        services.catalog.conn()
        .execute(
            "SELECT f.id, f.name, f.rel_path, f.parent_id, f.source, f.local_folder_id, "
            "COALESCE(lf.host_path, 'My Drive') AS host_path "
            "FROM folder f LEFT JOIN local_folder lf ON lf.id = f.local_folder_id "
            "WHERE f.source = 'drive' OR lf.id IS NOT NULL "
            "ORDER BY f.source DESC, lf.host_path, f.rel_path"
        )
        .fetchall()
    )
    return {
        "folders": [
            {
                "id": r["id"],
                "name": r["name"] or r["host_path"].split("/")[-1],
                "rel_path": r["rel_path"],
                "parent_id": r["parent_id"],
                "source": r["source"],
                "local_folder_id": r["local_folder_id"],
                "host_path": r["host_path"],
            }
            for r in rows
        ]
    }


@router.get("/folders/{folder_id}/preview")
def folder_preview(folder_id: int, services: ServicesDep) -> browse.FolderPreview:
    try:
        return browse.folder_preview(services.catalog.conn(), folder_id)
    except browse.UnknownFolderError as exc:
        raise HTTPException(status_code=404, detail="no such folder") from exc


@router.get("/folders/{folder_id}")
def folder_info(folder_id: int, services: ServicesDep) -> dict[str, object]:
    row = (
        services.catalog.conn()
        .execute("SELECT id, name, parent_id, local_folder_id FROM folder WHERE id = ?", (folder_id,))
        .fetchone()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="no such folder")
    tag_rows = tags.get_folder_tags(services.catalog.conn(), folder_id)
    return {"id": row["id"], "name": row["name"], "parent_id": row["parent_id"], "tags": tag_rows}


@router.get("/status")
def status(services: ServicesDep, st: StateDep) -> dict[str, object]:
    conn = services.catalog.conn()
    counts = {r["status"]: int(r["n"]) for r in conn.execute("SELECT status, count(*) AS n FROM media GROUP BY status")}
    scanning = conn.execute("SELECT count(*) FROM local_folder WHERE state IN ('new', 'scanning')").fetchone()[0]
    return {
        "generation": st.generation,
        "pending": counts.get("pending", 0),
        "errors": counts.get("error", 0),
        "indexed": counts.get("ok", 0),
        "scanning": int(scanning),
        "background_jobs": services.work.pending(),
        "active_jobs": [
            *(services.batch_jobs.active_jobs() if services.batch_jobs is not None else []),
            *exporter.active_export_jobs(conn),
        ],
        "local_sync": services.drive_downloader.progress() if services.drive_downloader is not None else None,
    }


@router.get("/errors")
def index_errors(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=1000)] = 200
) -> dict[str, list[dict[str, object]]]:
    rows = (
        services.catalog.conn()
        .execute(
            "SELECT m.id, m.rel_path, m.error, COALESCE(lf.host_path, 'My Drive') AS base FROM media m "
            "LEFT JOIN local_folder lf ON lf.id = m.local_folder_id "
            "WHERE m.status = 'error' ORDER BY m.source DESC, m.local_folder_id, m.rel_path LIMIT ?",
            (limit,),
        )
        .fetchall()
    )
    return {"errors": [{"id": r["id"], "path": f"{r['base']}/{r['rel_path']}", "error": r["error"]} for r in rows]}
