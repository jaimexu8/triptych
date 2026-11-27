from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from triptych.vault import KdfParams

Mode = Literal["normal", "dev"]

RESTART_EXIT_CODE = 75


@dataclass(frozen=True)
class Config:
    data_dir: Path
    token: str
    mode: Mode = "normal"
    host: str = "127.0.0.1"
    port: int = 8000
    web_dist: Path | None = None
    dev_passphrase: str | None = None
    fixture_library: Path | None = None
    in_container: bool = False
    source_mounts: dict[str, str] = field(default_factory=dict[str, str])
    kdf: KdfParams = field(default_factory=KdfParams)
    workers: int = 2

    @property
    def vault_file(self) -> Path:
        return self.data_dir / "vault.json"

    @property
    def sources_file(self) -> Path:
        return self.data_dir / "sources.list"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def central_folder_stores(self) -> Path:
        return self.data_dir / "folder-tags"

    def container_path(self, host_path: str) -> Path:
        return Path(self.source_mounts.get(host_path, host_path))

    @staticmethod
    def from_env() -> Config:
        env = os.environ
        mode: Mode = "dev" if env.get("TRIPTYCH_MODE") == "dev" else "normal"
        web_dist = env.get("TRIPTYCH_WEB_DIST")
        fixture = env.get("TRIPTYCH_FIXTURE_LIBRARY")
        token = env.get("TRIPTYCH_TOKEN")
        if not token:
            raise SystemExit("TRIPTYCH_TOKEN is required; start Triptych with the launcher")
        return Config(
            data_dir=Path(env.get("TRIPTYCH_DATA", str(Path.home() / "Triptych"))),
            token=token,
            mode=mode,
            host=env.get("TRIPTYCH_HOST", "127.0.0.1"),
            port=int(env.get("TRIPTYCH_PORT", "8000")),
            web_dist=Path(web_dist) if web_dist else None,
            dev_passphrase=env.get("TRIPTYCH_DEV_PASSPHRASE") if mode == "dev" else None,
            fixture_library=Path(fixture) if fixture else None,
            in_container=env.get("TRIPTYCH_IN_CONTAINER") == "1",
            source_mounts=json.loads(env.get("TRIPTYCH_SOURCE_MOUNTS", "{}")),
        )
