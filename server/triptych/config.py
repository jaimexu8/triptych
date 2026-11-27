from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from triptych.vault import KdfParams

Mode = Literal["normal", "dev"]


class OutsideMountError(Exception):
    pass


def normalize_host_path(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned.startswith("/"):
        raise ValueError("local folders must be absolute paths")
    parts = PurePosixPath(cleaned).parts
    if ".." in parts:
        raise ValueError("local folder paths may not contain ..")
    return str(PurePosixPath(*parts))


@dataclass(frozen=True)
class Config:
    data_dir: Path
    token: str
    mode: Mode = "normal"
    host: str = "127.0.0.1"
    port: int = 8000
    web_dist: Path | None = None
    dev_passphrase: str | None = None
    fixture_library: str | None = None
    mount_root: str | None = None
    mount_target: str = "/host"
    kdf: KdfParams = field(default_factory=KdfParams)
    workers: int = 2

    @property
    def vault_file(self) -> Path:
        return self.data_dir / "vault.json"

    @property
    def legacy_sources_file(self) -> Path:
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
        if self.mount_root is None:
            return Path(host_path)
        try:
            rel = PurePosixPath(host_path).relative_to(self.mount_root)
        except ValueError as exc:
            raise OutsideMountError(host_path) from exc
        return Path(self.mount_target, rel)

    @staticmethod
    def from_env() -> Config:
        env = os.environ
        mode: Mode = "dev" if env.get("TRIPTYCH_MODE") == "dev" else "normal"
        web_dist = env.get("TRIPTYCH_WEB_DIST")
        token = env.get("TRIPTYCH_TOKEN")
        if not token:
            raise SystemExit("TRIPTYCH_TOKEN is required; start Triptych with the launcher")
        mount_root = env.get("TRIPTYCH_MOUNT_ROOT")
        return Config(
            data_dir=Path(env.get("TRIPTYCH_DATA", str(Path.home() / "Triptych"))),
            token=token,
            mode=mode,
            host=env.get("TRIPTYCH_HOST", "127.0.0.1"),
            port=int(env.get("TRIPTYCH_PORT", "8000")),
            web_dist=Path(web_dist) if web_dist else None,
            dev_passphrase=env.get("TRIPTYCH_DEV_PASSPHRASE") if mode == "dev" else None,
            fixture_library=env.get("TRIPTYCH_FIXTURE_LIBRARY") or None,
            mount_root=normalize_host_path(mount_root) if mount_root else None,
            mount_target=env.get("TRIPTYCH_MOUNT_TARGET", "/host"),
        )
