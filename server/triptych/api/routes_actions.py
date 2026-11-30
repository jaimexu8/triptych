from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep
from triptych.catalog.db import transaction
from triptych.library import actions, tags

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


class ItemSpec(BaseModel):
    id: int
    kind: str = "media"


class RenameBody(BaseModel):
    media_id: int | None = None
    folder_id: int | None = None
    item_id: int | None = None
    kind: str | None = None
    new_name: str


class BatchRenameBody(BaseModel):
    media_ids: list[int]
    pattern: str
    start_index: int = 1
    step: int = 1


class MoveBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])
    items: list[ItemSpec] | None = None
    target_folder_id: int | None = None
    dest_folder_id: int | None = None


class TrashBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])
    items: list[ItemSpec] | None = None


class NewFolderBody(BaseModel):
    parent_folder_id: int | None = None
    name: str


class UndoToBody(BaseModel):
    batch_id: str


class UndoBody(BaseModel):
    batch_id: str | None = None


class SavedViewBody(BaseModel):
    name: str
    sort: str = "name"
    desc: bool = False
    filter_rule: str | None = None
    query: str | None = None
    important: bool = False


class SavedViewUpdateBody(BaseModel):
    name: str | None = None
    important: bool | None = None


@router.get("/history")
@router.get("/actions/history")
def history(services: ServicesDep) -> dict[str, Any]:
    batches = actions.get_history(services.catalog.conn())
    return {"history": batches, "batches": batches}


@router.post("/actions/undo")
def undo(services: ServicesDep, body: UndoBody | None = None) -> dict[str, Any]:
    if body is not None and body.batch_id is not None:
        return actions.undo_batch(services, body.batch_id)
    return actions.undo_last(services)


@router.post("/actions/redo")
def redo(services: ServicesDep) -> dict[str, Any]:
    return actions.redo_last(services)


@router.post("/actions/undo-to/{batch_id}")
def undo_to_path(batch_id: str, services: ServicesDep) -> dict[str, Any]:
    undone = actions.undo_to(services, batch_id)
    return {"results": undone}


@router.post("/actions/undo-to")
def undo_to_body(body: UndoToBody, services: ServicesDep) -> dict[str, Any]:
    undone = actions.undo_to(services, body.batch_id)
    return {"results": undone}


@router.post("/files/rename")
@router.post("/actions/rename")
def rename(body: RenameBody, services: ServicesDep) -> dict[str, Any]:
    media_id = body.media_id
    folder_id = body.folder_id
    if body.item_id is not None:
        if body.kind == "folder":
            folder_id = body.item_id
        else:
            media_id = body.item_id
    try:
        return actions.rename_item(services, media_id, folder_id, body.new_name)
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/batch-rename/preview")
@router.post("/actions/batch-rename/preview")
def batch_rename_preview(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any]:
    preview = actions.preview_batch_rename(services.catalog.conn(), body.media_ids, body.pattern)
    return {
        "preview": preview,
        "previews": preview,
    }


@router.post("/files/batch-rename")
@router.post("/actions/batch-rename")
def batch_rename(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any]:
    try:
        results = actions.batch_rename(services, body.media_ids, body.pattern)
        batch_id = results[0].get("batch_id", "") if results else ""
        return {"results": results, "batch_id": batch_id, "renamed_count": len(results)}
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/move")
@router.post("/actions/move")
def move(body: MoveBody, services: ServicesDep) -> dict[str, Any]:
    dest = body.target_folder_id if body.target_folder_id is not None else body.dest_folder_id
    if dest is None:
        raise HTTPException(status_code=400, detail="destination folder id is required")
    media_ids = list(body.media_ids)
    folder_ids = list(body.folder_ids)
    if body.items:
        for it in body.items:
            if it.kind == "folder":
                folder_ids.append(it.id)
            else:
                media_ids.append(it.id)
    try:
        res = actions.move_items(services, media_ids, folder_ids, dest)
        return {"batch_id": res["batch_id"], "moved_count": res["count"]}
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/actions/copy")
def copy(body: MoveBody, services: ServicesDep) -> dict[str, Any]:
    dest = body.target_folder_id if body.target_folder_id is not None else body.dest_folder_id
    if dest is None:
        raise HTTPException(status_code=400, detail="destination folder id is required")
    try:
        res = actions.copy_items(services, list(body.media_ids), list(body.folder_ids), dest)
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch_id": res["batch_id"], "copied_count": res["count"]}


@router.post("/files/trash")
@router.post("/actions/trash")
def trash(body: TrashBody, services: ServicesDep) -> dict[str, Any]:
    media_ids = list(body.media_ids)
    folder_ids = list(body.folder_ids)
    if body.items:
        for it in body.items:
            if it.kind == "folder":
                folder_ids.append(it.id)
            else:
                media_ids.append(it.id)
    try:
        res = actions.trash_items(services, media_ids, folder_ids)
        return {"batch_id": res["batch_id"], "trashed_count": res["count"]}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/folders/new")
@router.post("/folders/create")
@router.post("/actions/folders/create")
def new_folder(body: NewFolderBody, services: ServicesDep) -> dict[str, Any]:
    try:
        res = actions.create_folder(services, body.parent_folder_id, body.name)
        folder_name = res.get("name", body.name)
        return {
            "result": res,
            "folder_id": res["folder_id"],
            "folder_name": folder_name,
            "name": folder_name,
            "batch_id": res["batch_id"],
        }
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
            "filter_rule": r["filter_rule"],
            "query": r["filter_rule"],
            "important": bool(r["important"]),
            "icon": None,
            "sort_order": 0,
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {
        "saved_views": views_list,
        "views": views_list,
    }


@router.post("/saved-views", status_code=201)
def create_saved_view(body: SavedViewBody, services: ServicesDep) -> dict[str, int]:
    conn = services.catalog.conn()
    now = int(time.time() * 1000)
    rule = body.filter_rule if body.filter_rule is not None else (body.query or "")
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO saved_view (name, sort, desc, filter_rule, important, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (body.name.strip(), body.sort, int(body.desc), rule, int(body.important), now),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not insert saved view")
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
    if body.important is not None:
        tags.recompute_importance(conn, None, services.folder_stores)


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_saved_view(view_id: int, services: ServicesDep) -> None:
    conn = services.catalog.conn()
    with transaction(conn):
        was_important = conn.execute("SELECT important FROM saved_view WHERE id = ?", (view_id,)).fetchone()
        conn.execute("DELETE FROM saved_view WHERE id = ?", (view_id,))
    if was_important and was_important[0]:
        tags.recompute_importance(conn, None, services.folder_stores)
