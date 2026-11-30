from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.drive.cache import free_space, get_storage_stats, update_storage_config
from triptych.drive.client import DriveError
from triptych.session import Services

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


def _status(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    state = conn.execute("SELECT * FROM drive_state WHERE id = 1").fetchone()
    root = (
        conn.execute(
            "SELECT id FROM folder WHERE source = 'drive' AND drive_folder_id = ?", (state["root_folder_id"],)
        ).fetchone()
        if state and state["root_folder_id"]
        else None
    )
    waiting, failed = services.drive_outbox.counts() if services.drive_outbox is not None else (0, 0)
    return {
        "connected": services.drive is not None,
        "waiting": waiting,
        "failed": failed,
        "account": state["account"] if state else None,
        "root_folder_id": root["id"] if root else None,
        "indexed": state["indexed_at"] is not None if state else False,
        "synced_at": state["synced_at"] if state else None,
        "last_error": state["last_error"] if state else None,
    }


@router.get("/drive")
def drive_status(services: ServicesDep) -> dict[str, Any]:
    return _status(services)


@router.post("/drive/sync")
def drive_sync(services: ServicesDep) -> dict[str, Any]:
    if services.drive_sync is None:
        raise HTTPException(status_code=409, detail="Google Drive is not connected")
    if services.drive_poller is not None:
        services.drive_poller.poke()
    else:
        try:
            services.drive_sync.run_once()
        except DriveError as exc:
            raise HTTPException(status_code=503, detail="Google Drive can't be reached") from exc
    return _status(services)


@router.get("/drive/storage")
def drive_storage(services: ServicesDep) -> dict[str, Any]:
    return get_storage_stats(services)


class StorageUpdateBody(BaseModel):
    cache_limit_bytes: int | None = None
    keep_important_offline: bool | None = None
    pinned_folders: list[str] | None = None


@router.put("/drive/storage")
def put_drive_storage(body: StorageUpdateBody, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    return update_storage_config(
        services,
        cache_limit_bytes=body.cache_limit_bytes,
        keep_important_offline=body.keep_important_offline,
        pinned_folders=body.pinned_folders,
        on_change=st.bump,
    )


@router.post("/drive/free-space")
def post_drive_free_space(services: ServicesDep, st: StateDep) -> dict[str, int]:
    return free_space(services, on_change=st.bump)
