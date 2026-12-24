from __future__ import annotations

import logging
import os
import signal
from collections.abc import Callable
from pathlib import Path
from types import FrameType

import uvicorn
from fastapi import FastAPI

from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.console_progress import ProgressLogHandler
from triptych.private_log import hide_error_messages
from triptych.session import AppState


def build_app() -> FastAPI:
    hide_error_messages()
    config = Config.from_env()
    app = create_app(config)

    def request_exit() -> None:
        os.kill(os.getppid() if os.environ.get("TRIPTYCH_RELOAD") == "1" else os.getpid(), signal.SIGTERM)

    app.state.request_exit = request_exit
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", handlers=[ProgressLogHandler()]
    )
    config = Config.from_env()
    if os.environ.get("TRIPTYCH_RELOAD") == "1":
        uvicorn.run(
            "triptych.__main__:build_app",
            factory=True,
            host=config.host,
            port=config.port,
            reload=True,
            reload_dirs=[str(Path(__file__).parent)],
            access_log=False,
            timeout_graceful_shutdown=2,
        )
        return
    app = build_app()
    state: AppState = app.state.triptych
    server = _Server(
        uvicorn.Config(app, host=config.host, port=config.port, access_log=False, timeout_graceful_shutdown=2),
        on_exit=state.changes.close,
    )
    server.run()


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, on_exit: Callable[[], None]) -> None:
        super().__init__(config)
        self._on_exit = on_exit

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        self._on_exit()
        super().handle_exit(sig, frame)


if __name__ == "__main__":
    main()
