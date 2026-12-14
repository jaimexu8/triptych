from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep
from triptych.library import actions, batch_jobs, tags

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


class CreateTagBody(BaseModel):
    name: str
    parent_id: int | None = None
    group_id: int | None = None
    color: str | None = None
    exclusive: bool = False
    pinned_slot: int | None = Field(default=None, ge=1, le=9)
    implies_important: bool = False


class UpdateTagBody(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    group_id: int | None = None
    color: str | None = None
    exclusive: bool | None = None
    pinned_slot: int | None = Field(default=None, ge=1, le=9)
    implies_important: bool | None = None


class CreateTagGroupBody(BaseModel):
    name: str
    parent_id: int | None = None
    color: str | None = None
    exclusive: bool = False
    implies_important: bool = False


class UpdateTagGroupBody(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    color: str | None = None
    exclusive: bool | None = None
    implies_important: bool | None = None


class MergeTagBody(BaseModel):
    target_tag_id: int


class PinTagBody(BaseModel):
    tag_id: int
    slot: int | None = Field(default=None, ge=1, le=9)


class BulkTagBody(BaseModel):
    media_ids: list[int]
    folder_ids: list[int] = []
    tag_id: int
    action: Literal["assign", "remove", "toggle"] = "toggle"
    background: bool | None = None


class ImportanceBody(BaseModel):
    media_ids: list[int]
    important: bool
    background: bool | None = None


class FolderImportanceBody(BaseModel):
    folder_ids: list[int]
    important: bool
    background: bool | None = None


def _poke_drive(services: ServicesDep) -> None:
    if services.drive_poller is not None:
        services.drive_poller.poke()


@router.get("/tags")
def list_tags(services: ServicesDep) -> dict[str, Any]:
    return {"tags": tags.get_tag_list(services.catalog.conn())}


@router.get("/tags/tree")
def tag_tree(services: ServicesDep) -> dict[str, Any]:
    return {"tree": tags.get_tag_tree(services.catalog.conn())}


@router.post("/tags", status_code=201)
def create_tag(body: CreateTagBody, services: ServicesDep) -> dict[str, Any]:
    conn = services.catalog.conn()
    try:
        tag_id = tags.create_tag(
            conn,
            body.name,
            parent_id=body.parent_id,
            group_id=body.group_id,
            color=body.color,
            exclusive=body.exclusive,
            pinned_slot=body.pinned_slot,
            implies_important=body.implies_important,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "already exists" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc
    _poke_drive(services)
    return next(t for t in tags.get_tag_list(conn) if t["id"] == tag_id)


@router.patch("/tags/{tag_id}")
def update_tag(tag_id: int, body: UpdateTagBody, services: ServicesDep) -> dict[str, str]:
    try:
        tags.update_tag(
            services.catalog.conn(),
            tag_id,
            name=body.name,
            parent_id=body.parent_id,
            group_id=body.group_id,
            color=body.color,
            exclusive=body.exclusive,
            pinned_slot=body.pinned_slot,
            implies_important=body.implies_important,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "already exists" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc
    _poke_drive(services)
    return {"status": "ok"}


@router.delete("/tags/{tag_id}")
def delete_tag(
    tag_id: int,
    services: ServicesDep,
    mode: Literal["reparent_children", "delete_children"] = "reparent_children",
) -> dict[str, int]:
    try:
        affected = tags.delete_tag(services.catalog.conn(), tag_id, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _poke_drive(services)
    return {"affected": affected}


@router.post("/tags/{tag_id}/merge")
def merge_tag(tag_id: int, body: MergeTagBody, services: ServicesDep) -> dict[str, int]:
    if tag_id == body.target_tag_id:
        raise HTTPException(status_code=400, detail="cannot merge tag into itself")
    affected = tags.merge_tags(services.catalog.conn(), tag_id, body.target_tag_id)
    _poke_drive(services)
    return {"affected": affected}


@router.get("/tag-groups")
def list_tag_groups(services: ServicesDep) -> dict[str, Any]:
    return {"groups": tags.get_group_list(services.catalog.conn())}


@router.post("/tag-groups", status_code=201)
def create_tag_group(body: CreateTagGroupBody, services: ServicesDep) -> dict[str, int]:
    try:
        gid = tags.create_group(
            services.catalog.conn(),
            body.name,
            parent_id=body.parent_id,
            color=body.color,
            exclusive=body.exclusive,
            implies_important=body.implies_important,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "already exists" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc
    _poke_drive(services)
    return {"id": gid}


@router.patch("/tag-groups/{group_id}")
def update_tag_group(group_id: int, body: UpdateTagGroupBody, services: ServicesDep) -> dict[str, str]:
    try:
        tags.update_group(
            services.catalog.conn(),
            group_id,
            name=body.name,
            parent_id=body.parent_id,
            color=body.color,
            exclusive=body.exclusive,
            implies_important=body.implies_important,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "already exists" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc
    _poke_drive(services)
    return {"status": "ok"}


@router.delete("/tag-groups/{group_id}")
def delete_tag_group(group_id: int, services: ServicesDep, delete_tags: bool = False) -> dict[str, str]:
    tags.delete_group(services.catalog.conn(), group_id, delete_tags=delete_tags)
    _poke_drive(services)
    return {"status": "ok"}


@router.get("/tags/pinned")
def get_pinned(services: ServicesDep) -> dict[str, Any]:
    return {"pinned": tags.get_pinned_tags(services.catalog.conn())}


@router.post("/tags/pinned")
def set_pinned(body: PinTagBody, services: ServicesDep) -> dict[str, str]:
    tags.set_pinned_slot(services.catalog.conn(), body.tag_id, body.slot)
    _poke_drive(services)
    return {"status": "ok"}


@router.get("/media/{media_id}/tags")
def get_media_tags(media_id: int, services: ServicesDep) -> dict[str, Any]:
    m_tags = tags.get_media_tags(services.catalog.conn(), media_id)
    return {
        "tags": m_tags,
        "tag_ids": [t["id"] for t in m_tags],
    }


class TagStateBody(BaseModel):
    media_ids: list[int]
    folder_ids: list[int] = []


@router.post("/tags/state")
def tag_state(body: TagStateBody, services: ServicesDep) -> dict[str, list[int]]:
    full, partial = tags.selection_state(services.catalog.conn(), body.media_ids, body.folder_ids)
    return {"all": full, "some": partial}


@router.post("/tags/bulk", response_model=None)
def bulk_tag(body: BulkTagBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    total = len(body.media_ids) + len(body.folder_ids)
    if batch_jobs.should_background(total, body.background) and total:
        job, action_label = batch_jobs.enqueue_bulk_tag(
            services, body.media_ids, body.tag_id, body.action, body.folder_ids
        )
        return JSONResponse(
            {"queued": True, "action": action_label, "batch_id": job["batch_id"], "job": job},
            status_code=202,
        )
    res = actions.change_tags(services, body.media_ids, body.tag_id, body.action, folder_ids=body.folder_ids)
    return {"action": "assigned" if res["assigned"] else "removed", "batch_id": res["batch_id"]}


@router.post("/media/important/bulk", response_model=None)
def set_media_important(body: ImportanceBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    if batch_jobs.should_background(len(body.media_ids), body.background) and body.media_ids:
        job = batch_jobs.enqueue_set_importance(services, "media", body.media_ids, body.important)
        return JSONResponse(
            {"status": "queued", "queued": True, "batch_id": job["batch_id"], "job": job}, status_code=202
        )
    return {
        "status": "ok",
        "batch_id": actions.set_importance(services, "media", body.media_ids, body.important)["batch_id"],
    }


@router.post("/folders/important", response_model=None)
def set_folder_important(body: FolderImportanceBody, services: ServicesDep) -> dict[str, Any] | JSONResponse:
    if batch_jobs.should_background(len(body.folder_ids), body.background) and body.folder_ids:
        job = batch_jobs.enqueue_set_importance(services, "folder", body.folder_ids, body.important)
        return JSONResponse(
            {"status": "queued", "queued": True, "batch_id": job["batch_id"], "job": job}, status_code=202
        )
    return {
        "status": "ok",
        "batch_id": actions.set_importance(services, "folder", body.folder_ids, body.important)["batch_id"],
    }
