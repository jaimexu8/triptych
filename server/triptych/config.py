from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from triptych.contained import SourceRoot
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


def parse_mounts(raw: str) -> tuple[tuple[str, str], ...]:
    mounts: list[tuple[str, str]] = []
    for line in raw.split(";"):
        if not line.strip():
            continue
        host, sep, target = line.partition("=")
        if not sep:
            raise ValueError("TRIPTYCH_MOUNTS entries look like <host root>=<container path>")
        mounts.append((normalize_host_path(host), normalize_host_path(target)))
    return tuple(mounts)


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
    fake_drive: Path | None = None
    mounts: tuple[tuple[str, str], ...] = ()
    kdf: KdfParams = field(default_factory=KdfParams)
    launcher_trash: bool = False
    launcher: bool = False
    blob_dir: Path | None = None
    blob_dir_host: str | None = None
    blob_dir_suggestion: str | None = None
    blob_backing: Path | None = None
    blob_backing_label: str | None = None
    serve: bool = False
    public_origin: str | None = None
    setup_code: str | None = None

    @property
    def vault_file(self) -> Path:
        return self.data_dir / "vault.json"

    @property
    def quit_trash_file(self) -> Path:
        return self.data_dir / ".quit-trash"

    @property
    def legacy_sources_file(self) -> Path:
        return self.data_dir / "sources.list"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    @property
    def launcher_conf(self) -> Path:
        return self.data_dir / "launcher.conf"

    @property
    def restart_flag(self) -> Path:
        return self.data_dir / ".restart-requested"

    @property
    def blobs_dir(self) -> Path:
        return self.blob_dir if self.blob_dir is not None else self.data_dir / "vault"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def central_folder_stores(self) -> Path:
        return self.data_dir / "folder-tags"

    @property
    def mount_roots(self) -> list[str]:
        return [host for host, _ in self.mounts]

    def source_root(self, host_path: str) -> SourceRoot:
        if not self.mounts:
            return SourceRoot.at(host_path)
        candidate = PurePosixPath(host_path)
        best: tuple[int, SourceRoot] | None = None
        for host, target in self.mounts:
            root = PurePosixPath(host)
            if candidate.is_relative_to(root) and (best is None or len(root.parts) > best[0]):
                best = (len(root.parts), SourceRoot.under(target, str(candidate.relative_to(root))))
        if best is None:
            raise OutsideMountError(host_path)
        return best[1]

    def container_path(self, host_path: str) -> Path:
        return self.source_root(host_path).path

    def host_path_for(self, container_path: Path) -> str | None:
        if not self.mounts:
            return str(container_path)
        candidate = PurePosixPath(container_path.as_posix())
        best: tuple[int, str] | None = None
        for host, target in self.mounts:
            target_root = PurePosixPath(target)
            if candidate.is_relative_to(target_root) and (best is None or len(target_root.parts) > best[0]):
                rel = candidate.relative_to(target_root)
                mapped = str(PurePosixPath(host) / rel) if str(rel) != "." else host
                best = (len(target_root.parts), mapped)
        return best[1] if best is not None else None

    @staticmethod
    def from_env() -> Config:
        env = os.environ
        mode: Mode = "dev" if env.get("TRIPTYCH_MODE") == "dev" else "normal"
        web_dist = env.get("TRIPTYCH_WEB_DIST")
        fake_drive = env.get("TRIPTYCH_FAKE_DRIVE") if mode == "dev" else None
        serve = env.get("TRIPTYCH_SERVE") == "1"
        token = env.get("TRIPTYCH_TOKEN", "")
        public_origin = env.get("TRIPTYCH_PUBLIC_ORIGIN") or None
        if serve and not public_origin:
            raise SystemExit("TRIPTYCH_PUBLIC_ORIGIN is required in server mode; start it with ./triptych serve")
        if not serve and not token:
            raise SystemExit("TRIPTYCH_TOKEN is required; start Triptych with the launcher")
        mounts = parse_mounts(env.get("TRIPTYCH_MOUNTS", ""))
        blob_dir = env.get("TRIPTYCH_BLOB_DIR")
        blob_backing = env.get("TRIPTYCH_BLOB_BACKING")
        return Config(
            data_dir=Path(env.get("TRIPTYCH_DATA", str(Path.home() / "Triptych"))),
            token=token,
            mode=mode,
            host=env.get("TRIPTYCH_HOST", "127.0.0.1"),
            port=int(env.get("TRIPTYCH_PORT", "8000")),
            web_dist=Path(web_dist) if web_dist else None,
            dev_passphrase=env.get("TRIPTYCH_DEV_PASSPHRASE") if mode == "dev" else None,
            fixture_library=env.get("TRIPTYCH_FIXTURE_LIBRARY") or None,
            fake_drive=Path(fake_drive) if fake_drive else None,
            mounts=mounts,
            launcher_trash=env.get("TRIPTYCH_LAUNCHER_TRASH") == "1",
            launcher=env.get("TRIPTYCH_LAUNCHER") == "1",
            blob_dir=Path(blob_dir) if blob_dir else None,
            blob_dir_host=env.get("TRIPTYCH_BLOB_HOST") or None,
            blob_dir_suggestion=env.get("TRIPTYCH_BLOB_SUGGEST") or None,
            blob_backing=Path(blob_backing) if blob_backing else None,
            blob_backing_label=env.get("TRIPTYCH_BLOB_BACKING_LABEL") or None,
            serve=serve,
            public_origin=public_origin.rstrip("/") if public_origin else None,
            setup_code=env.get("TRIPTYCH_SETUP_CODE") or None,
        )
