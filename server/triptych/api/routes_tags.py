from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep
from triptych.library import actions, tags

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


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


class CreateTagBody(BaseModel):
    name: str
    group_id: int | None = None
    color: str | None = None
    pinned_slot: int | None = Field(default=None, ge=1, le=9)
    implies_important: bool = False


class UpdateTagBody(BaseModel):
    name: str | None = None
    group_id: int | None = None
    color: str | None = None
    pinned_slot: int | None = Field(default=None, ge=1, le=9)
    implies_important: bool | None = None


class MergeTagBody(BaseModel):
    target_tag_id: int


class PinTagBody(BaseModel):
    tag_id: int
    slot: int | None = Field(default=None, ge=1, le=9)


class BulkTagBody(BaseModel):
    media_ids: list[int]
    tag_id: int | None = None
    toggle_tag_ids: list[int] | None = None
    action: Literal["assign", "remove", "toggle"] = "toggle"


class ImportanceBody(BaseModel):
    media_ids: list[int]
    important: bool


class FolderImportanceBody(BaseModel):
    folder_ids: list[int]
    important: bool


@router.get("/tags")
def list_tags(services: ServicesDep) -> dict[str, Any]:
    return {"tags": tags.get_tag_list(services.catalog.conn())}


@router.get("/tags/tree")
def tag_tree(services: ServicesDep) -> dict[str, Any]:
    return {"tree": tags.get_tag_tree(services.catalog.conn())}


@router.post("/tags", status_code=201)
def create_tag(body: CreateTagBody, services: ServicesDep) -> dict[str, int]:
    tag_id = tags.create_tag(
        services.catalog.conn(),
        body.name,
        group_id=body.group_id,
        color=body.color,
        pinned_slot=body.pinned_slot,
        implies_important=body.implies_important,
    )
    return {"id": tag_id}


@router.patch("/tags/{tag_id}")
def update_tag(tag_id: int, body: UpdateTagBody, services: ServicesDep) -> dict[str, str]:
    tags.update_tag(
        services.catalog.conn(),
        tag_id,
        name=body.name,
        group_id=body.group_id,
        color=body.color,
        pinned_slot=body.pinned_slot,
        implies_important=body.implies_important,
    )
    return {"status": "ok"}


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, services: ServicesDep) -> dict[str, int]:
    affected = tags.delete_tag(services.catalog.conn(), tag_id)
    return {"affected": affected}


@router.post("/tags/{tag_id}/merge")
def merge_tag(tag_id: int, body: MergeTagBody, services: ServicesDep) -> dict[str, int]:
    if tag_id == body.target_tag_id:
        raise HTTPException(status_code=400, detail="cannot merge tag into itself")
    affected = tags.merge_tags(services.catalog.conn(), tag_id, body.target_tag_id)
    return {"affected": affected}


@router.post("/tag-groups", status_code=201)
def create_tag_group(body: CreateTagGroupBody, services: ServicesDep) -> dict[str, int]:
    gid = tags.create_group(
        services.catalog.conn(),
        body.name,
        parent_id=body.parent_id,
        color=body.color,
        exclusive=body.exclusive,
        implies_important=body.implies_important,
    )
    return {"id": gid}


@router.patch("/tag-groups/{group_id}")
def update_tag_group(group_id: int, body: UpdateTagGroupBody, services: ServicesDep) -> dict[str, str]:
    tags.update_group(
        services.catalog.conn(),
        group_id,
        name=body.name,
        parent_id=body.parent_id,
        color=body.color,
        exclusive=body.exclusive,
        implies_important=body.implies_important,
    )
    return {"status": "ok"}


@router.delete("/tag-groups/{group_id}")
def delete_tag_group(group_id: int, services: ServicesDep, delete_tags: bool = False) -> dict[str, str]:
    tags.delete_group(services.catalog.conn(), group_id, delete_tags=delete_tags)
    return {"status": "ok"}


@router.get("/tags/pinned")
def get_pinned(services: ServicesDep) -> dict[str, Any]:
    return {"pinned": tags.get_pinned_tags(services.catalog.conn())}


@router.post("/tags/pinned")
def set_pinned(body: PinTagBody, services: ServicesDep) -> dict[str, str]:
    tags.set_pinned_slot(services.catalog.conn(), body.tag_id, body.slot)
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


@router.post("/tags/state")
def tag_state(body: TagStateBody, services: ServicesDep) -> dict[str, list[int]]:
    full, partial = tags.selection_state(services.catalog.conn(), body.media_ids)
    return {"all": full, "some": partial}


@router.post("/tags/bulk")
def bulk_tag(body: BulkTagBody, services: ServicesDep) -> dict[str, Any]:
    tag_id = body.tag_id or (body.toggle_tag_ids[0] if body.toggle_tag_ids else None)
    if tag_id is None:
        raise HTTPException(status_code=400, detail="tag_id is required")
    res = actions.change_tags(services, body.media_ids, tag_id, body.action)
    return {"action": "assigned" if res["assigned"] else "removed", "batch_id": res["batch_id"]}


@router.post("/media/important")
@router.post("/media/important/bulk")
def set_media_important(body: ImportanceBody, services: ServicesDep) -> dict[str, str | None]:
    return {
        "status": "ok",
        "batch_id": actions.set_importance(services, "media", body.media_ids, body.important)["batch_id"],
    }


@router.post("/folders/important")
def set_folder_important(body: FolderImportanceBody, services: ServicesDep) -> dict[str, str | None]:
    return {
        "status": "ok",
        "batch_id": actions.set_importance(services, "folder", body.folder_ids, body.important)["batch_id"],
    }
