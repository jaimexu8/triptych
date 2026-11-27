from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.settings import InvalidSettingError
from triptych.sources import normalize, read_sources, write_sources
from triptych.vault import WrongPassphraseError

router = APIRouter(prefix="/api")


@router.get("/settings")
def get_settings(services: ServicesDep) -> dict[str, Any]:
    return services.settings


@router.put("/settings")
def put_settings(changes: dict[str, Any], st: StateDep) -> dict[str, Any]:
    try:
        return st.update_settings(changes)
    except InvalidSettingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sources")
def list_sources(services: ServicesDep) -> dict[str, object]:
    conn = services.catalog.conn()
    rows = conn.execute(
        """
        SELECT lf.id, lf.host_path, lf.read_only, lf.tags_location, lf.state, lf.last_scan_at,
            (SELECT count(*) FROM media m WHERE m.local_folder_id = lf.id AND m.status != 'missing') AS files,
            (SELECT count(*) FROM media m WHERE m.local_folder_id = lf.id AND m.status = 'pending') AS pending,
            (SELECT count(*) FROM media m WHERE m.local_folder_id = lf.id AND m.status = 'error') AS errors,
            (SELECT f.id FROM folder f WHERE f.local_folder_id = lf.id AND f.parent_id IS NULL) AS root_folder_id
        FROM local_folder lf ORDER BY lf.id
        """
    ).fetchall()
    return {
        "sources": [
            {
                "id": r["id"],
                "path": r["host_path"],
                "read_only": bool(r["read_only"]),
                "tags_location": r["tags_location"],
                "state": r["state"],
                "last_scan_at": r["last_scan_at"],
                "files": r["files"],
                "pending": r["pending"],
                "errors": r["errors"],
                "root_folder_id": r["root_folder_id"],
            }
            for r in rows
        ],
    }


class SourceBody(BaseModel):
    path: str


def _apply_source_change(request: Request, st: StateDep, entries: list[str]) -> dict[str, str]:
    write_sources(st.config.sources_file, entries)
    if st.config.in_container:
        request.app.state.request_exit(True)
        return {"next": "restart"}
    st.lock()
    return {"next": "unlock"}


@router.post("/sources", dependencies=[RequireUnlocked])
def add_source(body: SourceBody, request: Request, st: StateDep) -> dict[str, str]:
    try:
        path = normalize(body.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    entries = read_sources(st.config.sources_file)
    if path in entries:
        raise HTTPException(status_code=409, detail="already added")
    return _apply_source_change(request, st, [*entries, path])


@router.delete("/sources/{source_id}")
def remove_source(source_id: int, request: Request, st: StateDep, services: ServicesDep) -> dict[str, str]:
    row = services.catalog.conn().execute("SELECT host_path FROM local_folder WHERE id = ?", (source_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such source")
    entries = [e for e in read_sources(st.config.sources_file) if e != row["host_path"]]
    return _apply_source_change(request, st, entries)


class PassphraseChange(BaseModel):
    old: str
    new: str


@router.post("/passphrase", status_code=204, dependencies=[RequireUnlocked])
def change_passphrase(body: PassphraseChange, st: StateDep) -> None:
    if len(body.new) < 8:
        raise HTTPException(status_code=400, detail="passphrase too short")
    try:
        st.change_passphrase(body.old, body.new)
    except WrongPassphraseError as exc:
        raise HTTPException(status_code=403, detail="current passphrase is wrong") from exc


@router.get("/about", dependencies=[RequireUnlocked])
def about(st: StateDep) -> dict[str, object]:
    return {"mode": st.config.mode, "in_container": st.config.in_container, "vault": True}
