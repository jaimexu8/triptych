from __future__ import annotations

import asyncio
import hmac
import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from triptych.api import (
    routes_actions,
    routes_archives,
    routes_drive,
    routes_duplicates,
    routes_imports,
    routes_library,
    routes_projects,
    routes_settings,
    routes_tags,
)
from triptych.api.deps import StateDep
from triptych.api.http import NO_STORE
from triptych.config import Config
from triptych.library.projects import ProjectEditError
from triptych.request_origin import current_origin, device_label
from triptych.session import AlreadySetUpError, AppState, ThrottledError
from triptych.vault import WrongPassphraseError

log = logging.getLogger(__name__)

COOKIE = "triptych_session"
SECURE_COOKIE = "__Host-triptych_session"
PUBLIC_API = frozenset({"/api/session", "/api/setup", "/api/unlock", "/api/drive/oauth/callback"})
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
IDLE_CHECK_S = 5.0
EVENTS_KEEPALIVE_S = 20.0
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)


class SetupBody(BaseModel):
    passphrase: str
    setup_code: str = ""


class UnlockBody(BaseModel):
    passphrase: str
    auto: bool = False


class QuitBody(BaseModel):
    empty_trash: bool = True


def _authorized(request: Request, token: str) -> bool:
    supplied = request.cookies.get(COOKIE, "")
    return bool(supplied) and hmac.compare_digest(supplied.encode(), token.encode())


def session_cookie_name(config: Config) -> str:
    return SECURE_COOKIE if _secure_origin(config) else COOKIE


def _secure_origin(config: Config) -> bool:
    return config.public_origin is not None and config.public_origin.startswith("https://")


def _host_allowed(host: str, public_netloc: str) -> bool:
    if host == public_netloc:
        return True
    return urlsplit(f"//{host}").hostname in LOOPBACK_HOSTS


def _origin_allowed(origin: str, public_origin: str) -> bool:
    if origin == public_origin:
        return True
    return urlsplit(origin).hostname in LOOPBACK_HOSTS


def normalize_setup_code(raw: str) -> str:
    return "".join(ch for ch in raw.upper() if ch.isalnum())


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
    cookie = session_cookie_name(config)
    public_origin = config.public_origin or ""
    public_netloc = urlsplit(public_origin).netloc

    def set_session_cookie(response: Response, session_id: str) -> None:
        response.set_cookie(
            cookie, session_id, httponly=True, samesite="strict", secure=_secure_origin(config), path="/"
        )

    def client_state(request: Request) -> str:
        state = app_state.state
        if config.serve and state == "unlocked" and app_state.session_label(request.cookies.get(cookie)) is None:
            return "locked"
        return state

    async def serve_guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        if not _host_allowed(request.headers.get("host", ""), public_netloc):
            return Response(status_code=400, headers=NO_STORE)
        origin = request.headers.get("origin")
        if request.method in UNSAFE_METHODS and origin is not None and not _origin_allowed(origin, public_origin):
            return Response(status_code=403, headers=NO_STORE)
        if not path.startswith("/api/") or path in PUBLIC_API:
            return await call_next(request)
        label = app_state.session_label(request.cookies.get(cookie))
        if label is None:
            return Response(status_code=423, headers=NO_STORE)
        token = current_origin.set(label)
        try:
            return await call_next(request)
        finally:
            current_origin.reset(token)

    async def token_guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        if path in ("/api/enter", "/api/drive/oauth/callback"):
            return await call_next(request)
        if not _authorized(request, config.token):
            return Response(status_code=403, headers=NO_STORE)
        return await call_next(request)

    authorize = serve_guard if config.serve else token_guard

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        path = request.url.path
        response = await authorize(request, call_next)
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
        if config.serve or not t or not hmac.compare_digest(t.encode(), config.token.encode()):
            return Response(status_code=403, headers=NO_STORE)
        response = RedirectResponse("/", status_code=303, headers=NO_STORE)
        response.set_cookie(COOKIE, config.token, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/session")
    def session(request: Request, st: StateDep) -> dict[str, object]:
        return {
            "state": client_state(request),
            "retry_after_ms": int(st.retry_after() * 1000),
            "mode": config.mode,
            "serve": config.serve,
            "generation": st.generation,
            "opening": st.opening,
        }

    @app.get("/api/events")
    async def events(request: Request) -> Response:
        async def stream() -> AsyncGenerator[str]:
            changed = app_state.changes.subscribe()
            try:
                sent: str | None = None
                while True:
                    current = client_state(request)
                    if current != sent:
                        yield f"data: {json.dumps({'state': current})}\n\n"
                        sent = current
                    if current != "unlocked" or app_state.changes.closed:
                        return
                    try:
                        await asyncio.wait_for(changed.wait(), EVENTS_KEEPALIVE_S)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    changed.clear()
            finally:
                app_state.changes.unsubscribe(changed)

        return StreamingResponse(stream(), media_type="text/event-stream", headers=NO_STORE)

    @app.post("/api/setup", status_code=204)
    def setup(body: SetupBody, request: Request, st: StateDep) -> Response:
        if len(body.passphrase) < 8:
            raise HTTPException(status_code=400, detail="passphrase too short")
        if config.serve:
            expected = normalize_setup_code(config.setup_code or "")
            supplied = normalize_setup_code(body.setup_code)
            if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
                raise HTTPException(status_code=403, detail="wrong setup code")
        try:
            if not config.serve:
                st.setup(body.passphrase)
                return Response(status_code=204)
            session_id = st.setup_session(body.passphrase, device_label(request.headers.get("user-agent", "")))
        except AlreadySetUpError as exc:
            raise HTTPException(status_code=409, detail="already set up") from exc
        response = Response(status_code=204)
        set_session_cookie(response, session_id)
        return response

    @app.post("/api/unlock")
    def unlock(body: UnlockBody, request: Request, st: StateDep) -> Response:
        try:
            if config.serve:
                label = device_label(request.headers.get("user-agent", ""))
                session_id = st.sign_in(body.passphrase, label, auto=body.auto)
                response = Response(status_code=204)
                set_session_cookie(response, session_id)
                return response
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
        if config.serve:
            raise HTTPException(status_code=404, detail="the server keeps running; lock it instead")
        _ = body
        st.quit()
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
    app.include_router(routes_imports.router)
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
