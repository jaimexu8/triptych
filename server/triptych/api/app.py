from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from triptych.api import (
    routes_actions,
    routes_archives,
    routes_drive,
    routes_duplicates,
    routes_library,
    routes_projects,
    routes_settings,
    routes_tags,
)
from triptych.api.deps import StateDep
from triptych.api.http import NO_STORE
from triptych.config import Config
from triptych.library.projects import ProjectEditError
from triptych.session import AlreadySetUpError, AppState, ThrottledError
from triptych.vault import WrongPassphraseError

log = logging.getLogger(__name__)

COOKIE = "triptych_session"
IDLE_CHECK_S = 5.0
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)


class Passphrase(BaseModel):
    passphrase: str


class UnlockBody(BaseModel):
    passphrase: str
    auto: bool = False


class QuitBody(BaseModel):
    empty_trash: bool = True


def _authorized(request: Request, token: str) -> bool:
    supplied = request.cookies.get(COOKIE, "")
    return bool(supplied) and hmac.compare_digest(supplied.encode(), token.encode())


def create_app(config: Config, state: AppState | None = None) -> FastAPI:
    app_state = state or AppState(config)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        if config.dev_passphrase:
            await run_in_threadpool(_dev_unlock, app_state, config.dev_passphrase)

        async def idle_loop() -> None:
            while True:
                await asyncio.sleep(IDLE_CHECK_S)
                await run_in_threadpool(app_state.check_idle)

        task = asyncio.create_task(idle_loop())
        try:
            yield
        finally:
            task.cancel()
            await run_in_threadpool(app_state.shutdown)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.triptych = app_state
    app.state.request_exit = _ignore_exit

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        if path in ("/api/enter", "/api/drive/oauth/callback"):
            return await call_next(request)
        if not _authorized(request, config.token):
            return Response(status_code=403, headers=NO_STORE)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = CSP
        return response

    @app.exception_handler(ProjectEditError)
    async def project_edit_refused(_: Request, exc: ProjectEditError) -> Response:
        return JSONResponse({"detail": str(exc)}, status_code=422, headers=NO_STORE)

    @app.exception_handler(FileNotFoundError)
    async def not_found(_: Request, exc: FileNotFoundError) -> Response:
        detail = str(exc) if exc.errno is None else "not found"
        return JSONResponse({"detail": detail}, status_code=404, headers=NO_STORE)

    @app.get("/api/enter")
    def enter(t: str = "") -> Response:
        if not t or not hmac.compare_digest(t.encode(), config.token.encode()):
            return Response(status_code=403, headers=NO_STORE)
        response = RedirectResponse("/", status_code=303, headers=NO_STORE)
        response.set_cookie(COOKIE, config.token, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/session")
    def session(st: StateDep) -> dict[str, object]:
        return {
            "state": st.state,
            "retry_after_ms": int(st.retry_after() * 1000),
            "mode": config.mode,
            "generation": st.generation,
        }

    @app.post("/api/setup", status_code=204)
    def setup(body: Passphrase, st: StateDep) -> None:
        if len(body.passphrase) < 8:
            raise HTTPException(status_code=400, detail="passphrase too short")
        try:
            st.setup(body.passphrase)
        except AlreadySetUpError as exc:
            raise HTTPException(status_code=409, detail="already set up") from exc

    @app.post("/api/unlock")
    def unlock(body: UnlockBody, st: StateDep) -> Response:
        try:
            st.unlock(body.passphrase, auto=body.auto)
        except WrongPassphraseError:
            return Response(status_code=401, headers={"Retry-After-Ms": str(int(st.retry_after() * 1000))})
        except ThrottledError as exc:
            return Response(status_code=429, headers={"Retry-After-Ms": str(int(exc.retry_after_s * 1000))})
        return Response(status_code=204)

    @app.post("/api/lock", status_code=204)
    def lock(st: StateDep) -> None:
        st.lock()

    @app.post("/api/activity", status_code=204)
    def activity(st: StateDep) -> None:
        if st.state == "unlocked":
            st.touch()

    @app.post("/api/quit", status_code=204)
    def quit_app(
        request: Request,
        st: StateDep,
        background: BackgroundTasks,
        body: QuitBody | None = None,
    ) -> Response:
        st.quit(empty_trash=body.empty_trash if body is not None else True)
        background.add_task(request.app.state.request_exit)
        return Response(status_code=204, headers={**NO_STORE, "Connection": "close"})

    app.include_router(routes_library.router)
    app.include_router(routes_settings.router)
    app.include_router(routes_tags.router)
    app.include_router(routes_actions.router)
    app.include_router(routes_drive.router)
    app.include_router(routes_drive.callback_router)
    app.include_router(routes_duplicates.router)
    app.include_router(routes_archives.router)
    app.include_router(routes_projects.router)

    if config.web_dist is not None:
        _mount_spa(app, config.web_dist)
    return app


def _ignore_exit() -> None:
    return None


def _dev_unlock(state: AppState, passphrase: str) -> None:
    if state.state == "setup":
        state.setup(passphrase)
    elif state.state == "locked":
        state.unlock(passphrase)


def _mount_spa(app: FastAPI, dist: Path) -> None:
    root = dist.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        if path.startswith("api/"):
            return Response(status_code=404, headers=NO_STORE)
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate, headers=NO_STORE)
        return FileResponse(index, headers=NO_STORE)
