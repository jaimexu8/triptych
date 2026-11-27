from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep
from triptych.catalog.db import transaction
from triptych.library import actions

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


class RenameBody(BaseModel):
    media_id: int | None = None
    folder_id: int | None = None
    new_name: str


class BatchRenameBody(BaseModel):
    media_ids: list[int]
    pattern: str


class MoveBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])
    target_folder_id: int


class TrashBody(BaseModel):
    media_ids: list[int] = Field(default_factory=list[int])
    folder_ids: list[int] = Field(default_factory=list[int])


class NewFolderBody(BaseModel):
    parent_folder_id: int | None = None
    name: str


class SavedViewBody(BaseModel):
    name: str
    sort: str = "name"
    desc: bool = False
    filter_rule: str


@router.get("/history")
def history(services: ServicesDep) -> dict[str, Any]:
    return {"history": actions.get_history(services.catalog.conn())}


@router.post("/actions/undo")
def undo(services: ServicesDep) -> dict[str, Any]:
    return actions.undo_last(services)


@router.post("/actions/redo")
def redo(services: ServicesDep) -> dict[str, Any]:
    return actions.redo_last(services)


@router.post("/actions/undo-to/{batch_id}")
def undo_to(batch_id: str, services: ServicesDep) -> dict[str, Any]:
    undone = actions.undo_to(services, batch_id)
    return {"results": undone}


@router.post("/files/rename")
def rename(body: RenameBody, services: ServicesDep) -> dict[str, Any]:
    try:
        return actions.rename_item(services, body.media_id, body.folder_id, body.new_name)
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/batch-rename/preview")
def batch_rename_preview(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any]:
    preview = actions.preview_batch_rename(services.catalog.conn(), body.media_ids, body.pattern)
    return {"preview": preview}


@router.post("/files/batch-rename")
def batch_rename(body: BatchRenameBody, services: ServicesDep) -> dict[str, Any]:
    try:
        results = actions.batch_rename(services, body.media_ids, body.pattern)
        return {"results": results}
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/move")
def move(body: MoveBody, services: ServicesDep) -> dict[str, Any]:
    try:
        return actions.move_items(services, body.media_ids, body.folder_ids, body.target_folder_id)
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/trash")
def trash(body: TrashBody, services: ServicesDep) -> dict[str, Any]:
    try:
        return actions.trash_items(services, body.media_ids, body.folder_ids)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/folders/new")
def new_folder(body: NewFolderBody, services: ServicesDep) -> dict[str, Any]:
    try:
        return actions.create_folder(services, body.parent_folder_id, body.name)
    except (ValueError, FileExistsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/saved-views")
def list_saved_views(services: ServicesDep) -> dict[str, Any]:
    rows = (
        services.catalog.conn()
        .execute("SELECT id, name, sort, desc, filter_rule, created_at FROM saved_view ORDER BY name")
        .fetchall()
    )
    return {
        "saved_views": [
            {
                "id": r["id"],
                "name": r["name"],
                "sort": r["sort"],
                "desc": bool(r["desc"]),
                "filter_rule": r["filter_rule"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.post("/saved-views", status_code=201)
def create_saved_view(body: SavedViewBody, services: ServicesDep) -> dict[str, int]:
    conn = services.catalog.conn()
    now = int(time.time() * 1000)
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO saved_view (name, sort, desc, filter_rule, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (body.name.strip(), body.sort, int(body.desc), body.filter_rule, now),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not insert saved view")
        return {"id": int(rowid)}


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_saved_view(view_id: int, services: ServicesDep) -> None:
    conn = services.catalog.conn()
    with transaction(conn):
        conn.execute("DELETE FROM saved_view WHERE id = ?", (view_id,))
