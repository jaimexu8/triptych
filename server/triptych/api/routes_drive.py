from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from triptych import blob_dir
from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.api.http import NO_STORE
from triptych.catalog.db import transaction
from triptych.drive.cache import evict_cached_files, free_space, get_storage_stats, update_storage_config
from triptych.drive.client import DriveError
from triptych.drive.oauth import OAuthError
from triptych.drive.outbox import BLOCKED_BY
from triptych.drive.scope import SyncMode, SyncScope, apply_scope, estimate, load_scope, save_scope
from triptych.library.archive_scope import archive_folder_id
from triptych.session import AppState, LockedError, Services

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
    outbox = services.drive_outbox
    last_error: str | None = state["last_error"] if state else None
    blocked_by = outbox.blocked_by() if outbox is not None else None
    if blocked_by is None and last_error is not None:
        blocked_by = BLOCKED_BY.get(last_error)
    account = (
        services.drive.account()
        if services.drive is not None
        else (state["account"] if state and state["account"] else None)
    )
    return {
        "connected": services.drive is not None,
        "waiting": outbox.counts()[0] if outbox is not None else 0,
        "unsaved": outbox.unsaved() if outbox is not None else [],
        "blocked_by": blocked_by,
        "account": account,
        "root_folder_id": root["id"] if root else None,
        "archive_folder_id": archive_folder_id(conn),
        "indexed": state["indexed_at"] is not None if state else False,
        "synced_at": state["synced_at"] if state else None,
        "last_error": last_error,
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


class ScopeBody(BaseModel):
    mode: SyncMode = "remote"
    favorites: bool = False
    tag_ids: list[int] = []
    include_archive: bool = False

    def scope(self) -> SyncScope:
        return SyncScope(self.mode, self.favorites, tuple(self.tag_ids), self.include_archive)


def _local_sync(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    downloader = services.drive_downloader
    return {
        "scope": load_scope(conn).as_dict(),
        "estimate": estimate(conn),
        "progress": downloader.progress() if downloader is not None else None,
    }


@router.get("/drive/local-sync")
def get_local_sync(services: ServicesDep) -> dict[str, Any]:
    return _local_sync(services)


@router.post("/drive/local-sync/estimate")
def estimate_local_sync(body: ScopeBody, services: ServicesDep) -> dict[str, int]:
    return estimate(services.catalog.conn(), body.scope())


@router.put("/drive/local-sync")
def put_local_sync(body: ScopeBody, services: ServicesDep, st: StateDep) -> dict[str, Any]:
    conn = services.catalog.conn()
    with services.edits:
        with transaction(conn):
            save_scope(conn, body.scope())
        apply_scope(conn)
        limit_row = conn.execute("SELECT cache_limit_bytes FROM drive_state WHERE id = 1").fetchone()
        if limit_row and limit_row["cache_limit_bytes"]:
            evict_cached_files(services, int(limit_row["cache_limit_bytes"]))
    if services.drive_downloader is not None:
        services.drive_downloader.poke()
    if services.warmer is not None:
        services.warmer.warm_all()
    st.bump()
    return _local_sync(services)


class PauseBody(BaseModel):
    paused: bool


@router.post("/drive/local-sync/pause")
def pause_local_sync(body: PauseBody, services: ServicesDep) -> dict[str, Any]:
    if services.drive_downloader is None:
        raise HTTPException(status_code=409, detail="Google Drive is not connected")
    services.drive_downloader.set_paused(body.paused)
    return _local_sync(services)


@router.get("/storage/blob-dir")
def get_blob_dir(services: ServicesDep, st: StateDep) -> dict[str, Any]:
    return blob_dir.describe(st.config, services.catalog.conn())


class BlobDirBody(BaseModel):
    path: str | None = None


@router.put("/storage/blob-dir")
def put_blob_dir(body: BlobDirBody, request: Request, background: BackgroundTasks, st: StateDep) -> dict[str, Any]:
    services = st.services()
    conn = services.catalog.conn()
    previous = st.config.blob_dir_host
    try:
        chosen = blob_dir.choose(st.config, conn, body.path, [])
    except blob_dir.BlobDirBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except blob_dir.BlobDirError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    restarting = chosen != previous
    if restarting:
        st.lock(keep_syncing=False)
        background.add_task(request.app.state.request_exit)
    return {"path": chosen, "restarting": restarting}


class OAuthStartBody(BaseModel):
    client_json: str | None = None
    client_id: str | None = None
    client_secret: str | None = None


def _redirect_uri(request: Request, st: AppState) -> str:
    base = st.config.public_origin or str(request.base_url).rstrip("/")
    return f"{base}/api/drive/oauth/callback"


@router.post("/drive/oauth/restart")
def drive_oauth_restart(request: Request, st: StateDep) -> dict[str, str]:
    try:
        return {"auth_url": st.restart_drive_oauth(_redirect_uri(request, st))}
    except OAuthError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/drive/oauth/start")
def drive_oauth_start(body: OAuthStartBody, request: Request, st: StateDep) -> dict[str, str]:
    raw: str | dict[str, Any]
    if body.client_json and body.client_json.strip():
        raw = body.client_json.strip()
    elif body.client_id and body.client_secret:
        raw = {"client_id": body.client_id, "client_secret": body.client_secret}
    else:
        raise HTTPException(status_code=400, detail="provide OAuth client JSON or client_id and client_secret")
    try:
        auth_url = st.start_drive_oauth(raw, _redirect_uri(request, st))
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
