from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from triptych.api.deps import RequireUnlocked, ServicesDep
from triptych.drive.client import DriveError
from triptych.session import Services

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])


def _status(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    state = conn.execute("SELECT * FROM drive_state WHERE id = 1").fetchone()
    root = conn.execute(
        "SELECT id FROM folder WHERE source = 'drive' AND drive_folder_id = ?", (state["root_folder_id"],)
    ).fetchone()
    waiting, failed = services.drive_outbox.counts() if services.drive_outbox is not None else (0, 0)
    return {
        "connected": services.drive is not None,
        "waiting": waiting,
        "failed": failed,
        "account": state["account"],
        "root_folder_id": root["id"] if root else None,
        "indexed": state["indexed_at"] is not None,
        "synced_at": state["synced_at"],
        "last_error": state["last_error"],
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
