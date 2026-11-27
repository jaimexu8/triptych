from __future__ import annotations

import logging
import os
import signal
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from triptych.api.app import create_app
from triptych.config import Config


def _restart_flag(config: Config) -> None:
    (config.data_dir / ".restart-requested").touch()


def build_app() -> FastAPI:
    config = Config.from_env()
    app = create_app(config)

    def request_exit(restart: bool) -> None:
        if restart:
            _restart_flag(config)
        os.kill(os.getppid() if os.environ.get("TRIPTYCH_RELOAD") == "1" else os.getpid(), signal.SIGTERM)

    app.state.request_exit = request_exit
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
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
        )
        return
    uvicorn.run(build_app(), host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
