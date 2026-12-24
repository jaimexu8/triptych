from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from triptych.api.deps import RequireUnlocked, ServicesDep, StateDep
from triptych.library import post_import

router = APIRouter(prefix="/api/imports", dependencies=[RequireUnlocked])


class ImportBody(BaseModel):
    links: list[str]


@router.get("")
def import_status(st: StateDep) -> dict[str, bool]:
    return {"enabled": st.config.post_site is not None}


@router.post("", status_code=202)
def import_links(body: ImportBody, st: StateDep, services: ServicesDep) -> dict[str, Any]:
    site = st.config.post_site
    if site is None:
        raise HTTPException(status_code=404, detail="Importing from links is not set up")
    try:
        return {"job": post_import.enqueue_import(services, site, site.post_ids(body.links))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
