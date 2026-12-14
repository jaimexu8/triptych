from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.session import ThrottledError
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
