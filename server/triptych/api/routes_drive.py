from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.api.http import NO_STORE
from triptych.drive.cache import free_space, get_storage_stats, update_storage_config
from triptych.drive.client import DriveError
from triptych.drive.oauth import OAuthError
from triptych.library.archive_scope import archive_folder_id
from triptych.session import LockedError, Services

router = APIRouter(prefix="/api", dependencies=[RequireUnlocked])
callback_router = APIRouter(prefix="/api")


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
    account = (
        services.drive.account()
        if services.drive is not None
        else (state["account"] if state and state["account"] else None)
    )
    return {
        "connected": services.drive is not None,
        "waiting": waiting,
        "failed": failed,
        "account": account,
        "root_folder_id": root["id"] if root else None,
        "archive_folder_id": archive_folder_id(conn),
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


class OAuthStartBody(BaseModel):
    client_json: str | None = None
    client_id: str | None = None
    client_secret: str | None = None


@router.post("/drive/oauth/start")
def drive_oauth_start(body: OAuthStartBody, request: Request, st: StateDep) -> dict[str, str]:
    raw: str | dict[str, Any]
    if body.client_json and body.client_json.strip():
        raw = body.client_json.strip()
    elif body.client_id and body.client_secret:
        raw = {"client_id": body.client_id, "client_secret": body.client_secret}
    else:
        raise HTTPException(status_code=400, detail="provide OAuth client JSON or client_id and client_secret")
    base = str(request.base_url).rstrip("/")
    redirect_uri = f"{base}/api/drive/oauth/callback"
    try:
        auth_url = st.start_drive_oauth(raw, redirect_uri)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"auth_url": auth_url}


@callback_router.get("/drive/oauth/callback")
def drive_oauth_callback(
    st: StateDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    if error:
        safe = html.escape(error)
        return HTMLResponse(
            f"<!doctype html><title>Google Drive</title><p>Sign-in cancelled: {safe}</p>"
            '<p><a href="/">Return to Triptych</a></p>',
            status_code=400,
            headers=NO_STORE,
        )
    if not code or not state:
        return HTMLResponse(
            "<!doctype html><title>Google Drive</title><p>Missing authorization code or state.</p>"
            '<p><a href="/">Return to Triptych</a></p>',
            status_code=400,
            headers=NO_STORE,
        )
    try:
        st.complete_drive_oauth(state, code)
    except (LockedError, OAuthError, DriveError) as exc:
        safe = html.escape(str(exc) or "Could not complete Google Drive sign-in.")
        return HTMLResponse(
            f'<!doctype html><title>Google Drive</title><p>{safe}</p><p><a href="/">Return to Triptych</a></p>',
            status_code=400,
            headers=NO_STORE,
        )
    return HTMLResponse(
        '<!doctype html><meta http-equiv="refresh" content="0;url=/?drive=connected">'
        '<title>Google Drive</title><p>Connected. <a href="/?drive=connected">Continue to Triptych</a></p>',
        status_code=200,
        headers=NO_STORE,
    )


@router.post("/drive/disconnect")
def drive_disconnect(services: ServicesDep, st: StateDep) -> dict[str, Any]:
    st.disconnect_drive()
    return _status(services)
