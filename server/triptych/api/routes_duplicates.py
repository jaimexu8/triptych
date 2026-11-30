from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.library import duplicates
from triptych.library.duplicates import BulkRule

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


@router.get("/duplicates")
def get_duplicates(services: ServicesDep) -> dict[str, Any]:
    groups = duplicates.list_duplicate_groups(services.catalog.conn())
    total_wasted = sum(g.wasted_bytes for g in groups)
    return {
        "groups": [
            {
                "content_hash": g.content_hash,
                "size_bytes": g.size_bytes,
                "wasted_bytes": g.wasted_bytes,
                "sample_media_id": g.sample_media_id,
                "copies": [
                    {
                        "id": c.id,
                        "name": c.name,
                        "path": c.path,
                        "rel_path": c.rel_path,
                        "source": c.source,
                        "mtime": c.mtime,
                        "size_bytes": c.size_bytes,
                        "important": c.important,
                        "folder_id": c.folder_id,
                        "tags": c.tags,
                    }
                    for c in g.copies
                ],
            }
            for g in groups
        ],
        "total_groups": len(groups),
        "total_wasted_bytes": total_wasted,
    }


class ResolveBody(BaseModel):
    keep_id: int
    trash_ids: list[int] = Field(min_length=1)


@router.post("/duplicates/resolve")
def resolve_group(body: ResolveBody, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    bid = duplicates.resolve_duplicate_group(services, body.keep_id, body.trash_ids)
    st.bump()
    return {"batch_id": bid, "status": "ok"}


class BulkResolveBody(BaseModel):
    rule: BulkRule = "oldest"
    group_hashes: list[str] | None = None
    preferred_folder_id: int | None = None
    dry_run: bool = False


@router.post("/duplicates/resolve-bulk")
def resolve_bulk(body: BulkResolveBody, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    res = duplicates.bulk_resolve(
        services,
        body.rule,
        group_hashes=body.group_hashes,
        preferred_folder_id=body.preferred_folder_id,
        dry_run=body.dry_run,
    )
    if not body.dry_run:
        st.bump()
    return res
