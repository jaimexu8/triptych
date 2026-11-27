from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from triptych.session import AppState, LockedError, Services


def get_state(request: Request) -> AppState:
    state: AppState = request.app.state.triptych
    return state


def get_services(state: Annotated[AppState, Depends(get_state)]) -> Services:
    try:
        return state.services()
    except LockedError as exc:
        raise HTTPException(status_code=423, detail="locked") from exc


StateDep = Annotated[AppState, Depends(get_state)]
ServicesDep = Annotated[Services, Depends(get_services)]

RequireUnlocked = Depends(get_services)
