from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.config import OutsideMountError
from triptych.library.folder_store import FolderUnavailableError
from triptych.session import (
    FolderPassphraseError,
    SourceNotFoundError,
    SourceOverlapError,
    SourceSymlinkError,
    ThrottledError,
)
from triptych.settings import InvalidSettingError
from triptych.vault import WrongPassphraseError

router = APIRouter(prefix="/api")


def _throttled(exc: ThrottledError) -> HTTPException:
    retry_ms = str(int(exc.retry_after_s * 1000))
    return HTTPException(status_code=429, detail="Too many wrong passphrases.", headers={"Retry-After-Ms": retry_ms})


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
def list_sources(services: ServicesDep, st: StateDep) -> dict[str, object]:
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
        "mount_roots": st.config.mount_roots,
    }


class SourceBody(BaseModel):
    path: str
    passphrase: str


@router.post("/sources", status_code=201, dependencies=[RequireUnlocked])
def add_source(body: SourceBody, st: StateDep) -> dict[str, int]:
    roots = ", ".join(st.config.mount_roots)
    try:
        source_id = st.add_source(body.path, body.passphrase)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OutsideMountError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"That folder is outside the folders Triptych can see ({roots}). "
            "Run ./triptych add <path> in a terminal, which adds its parent and restarts Triptych, "
            "or add a parent with ./triptych mount-root add <path>.",
        ) from exc
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=400, detail="That folder doesn't exist.") from exc
    except SourceSymlinkError as exc:
        raise HTTPException(
            status_code=400,
            detail="That folder, or a folder above it, is a symbolic link. Add the real folder it points to instead.",
        ) from exc
    except SourceOverlapError as exc:
        raise HTTPException(status_code=409, detail=f"That folder overlaps {exc}, which is already added.") from exc
    except ThrottledError as exc:
        raise _throttled(exc) from exc
    except WrongPassphraseError as exc:
        raise HTTPException(status_code=403, detail="The passphrase is wrong.") from exc
    except FolderPassphraseError as exc:
        raise HTTPException(
            status_code=403, detail="This folder's tags were encrypted with a different passphrase."
        ) from exc
    except (FolderUnavailableError, OSError) as exc:
        raise HTTPException(status_code=400, detail="That folder can't be opened.") from exc
    return {"id": source_id}


class SourcePath(BaseModel):
    path: str


@router.post("/sources/remove", status_code=204, dependencies=[RequireUnlocked])
def remove_source_by_path(body: SourcePath, st: StateDep) -> None:
    try:
        st.remove_source(st.source_id_for(body.path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="That folder isn't a local folder source.") from exc


@router.delete("/sources/{source_id}", status_code=204, dependencies=[RequireUnlocked])
def remove_source(source_id: int, st: StateDep) -> None:
    try:
        st.remove_source(source_id)
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no such source") from exc


class PassphraseChange(BaseModel):
    old: str
    new: str


@router.post("/passphrase", status_code=204, dependencies=[RequireUnlocked])
def change_passphrase(body: PassphraseChange, st: StateDep) -> None:
    if len(body.new) < 8:
        raise HTTPException(status_code=400, detail="passphrase too short")
    try:
        st.change_passphrase(body.old, body.new)
    except ThrottledError as exc:
        raise _throttled(exc) from exc
    except WrongPassphraseError as exc:
        raise HTTPException(status_code=403, detail="current passphrase is wrong") from exc


@router.get("/about", dependencies=[RequireUnlocked])
def about(st: StateDep) -> dict[str, object]:
    return {"mode": st.config.mode, "mount_roots": st.config.mount_roots, "vault": True}
