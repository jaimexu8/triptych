from __future__ import annotations

import json
import time
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.catalog.db import transaction
from triptych.contained import UnsafePathError
from triptych.drive.shared import queue_definitions
from triptych.library import actions, archiving, batch_jobs, exporter, tags

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


class RenameBody(BaseModel):
    media_id: int | None = None
    folder_id: int | None = None
    new_name: str


class BatchRenameBody(BaseModel):
    media_ids: list[int]
    pattern: str
    start_index: int = Field(default=1, ge=0)
    step: int = Field(default=1, ge=1)
    background: bool | None = None


class ItemsBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])
    background: bool | None = None


class PlaceBody(ItemsBody):
    target_folder_id: int


class NewFolderBody(BaseModel):
    parent_folder_id: int | None = None
    name: str


class BatchBody(BaseModel):
    batch_id: str


class UndoBody(BaseModel):
    batch_id: str | None = None


class SavedViewBody(BaseModel):
    name: str
    sort: str = "name"
    desc: bool = False
    query: str = ""
    important: bool = False


class SavedViewUpdateBody(BaseModel):
    name: str | None = None
    important: bool | None = None


_REFUSED = (ValueError, FileExistsError, FileNotFoundError, UnsafePathError)


@router.get("/actions/history")
def history(services: ServicesDep) -> dict[str, Any]:
    return {"batches": actions.get_history(services.catalog.conn())}


@router.post("/actions/undo")
def undo(services: ServicesDep, body: UndoBody | None = None) -> dict[str, Any]:
    if body is not None and body.batch_id is not None:
        return actions.undo_batch(services, body.batch_id)
    return actions.undo_last(services)


@router.post("/actions/redo")
def redo(services: ServicesDep) -> dict[str, Any]:
    return actions.redo_last(services)


@router.post("/actions/undo-to")
def undo_to(body: BatchBody, services: ServicesDep) -> dict[str, Any]:
    return {"results": actions.undo_to(services, body.batch_id)}


@router.post("/actions/rename")
def rename(body: RenameBody, services: ServicesDep) -> dict[str, Any]:
    try:
        return actions.rename_item(services, body.media_id, body.folder_id, body.new_name)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/actions/batch-rename/preview")
def batch_rename_preview(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any]:
    return {
        "previews": actions.preview_batch_rename(services, body.media_ids, body.pattern, body.start_index, body.step)
    }


@router.post("/actions/batch-rename", response_model=None)
def batch_rename(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    if batch_jobs.should_background(len(body.media_ids), body.background) and body.media_ids:
        job = batch_jobs.enqueue_batch_rename(services, body.media_ids, body.pattern, body.start_index, body.step)
        return JSONResponse(
            {"queued": True, "job": job, "batch_id": job["batch_id"], "renamed_count": 0}, status_code=202
        )
    try:
        results = actions.batch_rename(services, body.media_ids, body.pattern, body.start_index, body.step)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": results[0]["batch_id"] if results else None, "renamed_count": len(results)}


@router.post("/actions/move", response_model=None)
def move(body: PlaceBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    total = len(body.media_ids) + len(body.folder_ids)
    if batch_jobs.should_background(total, body.background) and total > 0:
        job = batch_jobs.enqueue_move(services, body.media_ids, body.folder_ids, body.target_folder_id)
        return JSONResponse(
            {"queued": True, "job": job, "batch_id": job["batch_id"], "moved_count": 0}, status_code=202
        )
    try:
        res = actions.move_items(services, body.media_ids, body.folder_ids, body.target_folder_id)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": res["batch_id"], "moved_count": res["count"]}


@router.post("/actions/copy", response_model=None)
def copy(body: PlaceBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    total = len(body.media_ids) + len(body.folder_ids)
    if batch_jobs.should_background(total, body.background) and total > 0:
        job = batch_jobs.enqueue_copy(services, body.media_ids, body.folder_ids, body.target_folder_id)
        return JSONResponse(
            {"queued": True, "job": job, "batch_id": job["batch_id"], "copied_count": 0}, status_code=202
        )
    try:
        res = actions.copy_items(services, body.media_ids, body.folder_ids, body.target_folder_id)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": res["batch_id"], "copied_count": res["count"]}


@router.post("/folders/{folder_id}/upload")
async def upload(
    folder_id: int,
    request: Request,
    services: ServicesDep,
    *,
    name: Annotated[str, Query(min_length=1)],
    mtime: int | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(status_code=415, detail="send the file as application/octet-stream")
    data = await request.body()
    try:
        return await run_in_threadpool(
            actions.upload_file, services, folder_id, name, data, mtime=mtime, batch_id=batch_id
        )
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/actions/trash", response_model=None)
def trash(body: ItemsBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    total = len(body.media_ids) + len(body.folder_ids)
    if batch_jobs.should_background(total, body.background) and total > 0:
        job = batch_jobs.enqueue_trash(services, body.media_ids, body.folder_ids)
        return JSONResponse(
            {"queued": True, "job": job, "batch_id": job["batch_id"], "trashed_count": 0}, status_code=202
        )
    try:
        res = actions.trash_items(services, body.media_ids, body.folder_ids)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": res["batch_id"], "trashed_count": res["count"]}


@router.post("/actions/archive", response_model=None)
def archive(body: ItemsBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    total = len(body.media_ids) + len(body.folder_ids)
    if total == 0:
        return {"batch_id": None, "count": 0, "failed": []}
    has_local = (
        services.catalog.conn()
        .execute(
            "SELECT EXISTS (SELECT 1 FROM media WHERE source = 'local' AND id IN (SELECT value FROM json_each(?))) "
            "OR EXISTS (SELECT 1 FROM folder WHERE source = 'local' AND id IN (SELECT value FROM json_each(?)))",
            (json.dumps(body.media_ids), json.dumps(body.folder_ids)),
        )
        .fetchone()[0]
    )
    if services.drive is None:
        raise HTTPException(status_code=409, detail="Connect Google Drive to archive files")
    if has_local or batch_jobs.should_background(total, body.background):
        job = batch_jobs.enqueue_archive(services, body.media_ids, body.folder_ids)
        return JSONResponse({"queued": True, "job": job, "batch_id": job["batch_id"], "count": 0}, status_code=202)
    try:
        return archiving.archive_items(services, body.media_ids, body.folder_ids)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trash/local")
def local_trash(services: ServicesDep, st: StateDep) -> dict[str, Any]:
    summary = actions.local_trash_summary(services)
    return {**summary, "host_trash": st.config.launcher_trash}


@router.post("/trash/local/empty")
def empty_local_trash(st: StateDep, _: ServicesDep) -> dict[str, int]:
    return {"count": st.empty_trash()}


class DriveTrashIdsBody(BaseModel):
    drive_ids: list[str] = Field(default_factory=list[str])


class DriveTrashDeleteBody(DriveTrashIdsBody):
    confirm: str


@router.get("/trash/drive")
def drive_trash(
    services: ServicesDep,
    page_token: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    if services.drive is None:
        raise HTTPException(status_code=409, detail="Connect Google Drive to browse trash")
    page = services.drive.list_trashed(page_token)
    return {
        "items": [
            {
                "drive_id": f.id,
                "name": f.name,
                "is_folder": f.is_folder,
                "size_bytes": f.size,
                "mtime": f.modified_ms,
            }
            for f in page.files
        ],
        "next_page_token": page.next_page_token,
    }


@router.post("/trash/drive/restore")
def drive_trash_restore(body: DriveTrashIdsBody, services: ServicesDep) -> dict[str, int]:
    if services.drive is None:
        raise HTTPException(status_code=409, detail="Connect Google Drive to restore from trash")
    restored = 0
    for drive_id in body.drive_ids:
        services.drive.set_trashed(drive_id, False)
        if services.drive_sync is not None:
            services.drive_sync.refresh_one(drive_id)
        restored += 1
    return {"restored": restored}


@router.post("/trash/drive/delete")
def drive_trash_delete(body: DriveTrashDeleteBody, services: ServicesDep) -> dict[str, int]:
    if body.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Type DELETE to permanently delete")
    if services.drive is None:
        raise HTTPException(status_code=409, detail="Connect Google Drive to delete forever")
    deleted = 0
    for drive_id in body.drive_ids:
        services.drive.delete(drive_id)
        if services.drive_sync is not None:
            services.drive_sync.refresh_one(drive_id)
        deleted += 1
    return {"deleted": deleted}


@router.get("/jobs")
def list_jobs(services: ServicesDep) -> dict[str, Any]:
    return {"jobs": services.batch_jobs.list_jobs() if services.batch_jobs is not None else []}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, services: ServicesDep) -> dict[str, Any]:
    job = services.batch_jobs.get(job_id) if services.batch_jobs is not None else None
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, services: ServicesDep) -> dict[str, Any]:
    export_id = exporter.export_job_id(job_id)
    if export_id is not None:
        try:
            exporter.cancel_export_job(services.catalog.conn(), export_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="job not found") from exc
        return {"id": job_id, "status": "cancelled"}
    job = services.batch_jobs.cancel(job_id) if services.batch_jobs is not None else None
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/actions/new-folder")
def new_folder(body: NewFolderBody, services: ServicesDep) -> dict[str, Any]:
    try:
        res = actions.create_folder(services, body.parent_folder_id, body.name)
    except _REFUSED as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": res["batch_id"], "folder_id": res["folder_id"], "name": res["name"]}


@router.get("/saved-views")
def list_saved_views(services: ServicesDep) -> dict[str, Any]:
    rows = (
        services.catalog.conn()
        .execute("SELECT id, name, sort, desc, filter_rule, important, created_at FROM saved_view ORDER BY name")
        .fetchall()
    )
    views_list = [
        {
            "id": r["id"],
            "name": r["name"],
            "sort": r["sort"],
            "desc": bool(r["desc"]),
            "query": r["filter_rule"],
            "important": bool(r["important"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"views": views_list}


@router.post("/saved-views", status_code=201)
def create_saved_view(body: SavedViewBody, services: ServicesDep) -> dict[str, int]:
    conn = services.catalog.conn()
    now = int(time.time() * 1000)
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO saved_view (uid, name, sort, desc, filter_rule, important, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tags.new_uid(), body.name.strip(), body.sort, int(body.desc), body.query, int(body.important), now),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not insert saved view")
        queue_definitions(conn)
    if body.important:
        tags.recompute_importance(conn, None, services.folder_stores)
    return {"id": int(rowid)}


@router.put("/saved-views/{view_id}", status_code=204)
def update_saved_view(view_id: int, body: SavedViewUpdateBody, services: ServicesDep) -> None:
    conn = services.catalog.conn()
    with transaction(conn):
        if body.name is not None:
            conn.execute("UPDATE saved_view SET name = ? WHERE id = ?", (body.name.strip(), view_id))
        if body.important is not None:
            conn.execute("UPDATE saved_view SET important = ? WHERE id = ?", (int(body.important), view_id))
        queue_definitions(conn)
    if body.important is not None:
        tags.recompute_importance(conn, None, services.folder_stores)


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_saved_view(view_id: int, services: ServicesDep) -> None:
    conn = services.catalog.conn()
    with transaction(conn):
        was_important = conn.execute("SELECT important FROM saved_view WHERE id = ?", (view_id,)).fetchone()
        conn.execute("DELETE FROM saved_view WHERE id = ?", (view_id,))
        queue_definitions(conn)
    if was_important and was_important[0]:
        tags.recompute_importance(conn, None, services.folder_stores)
