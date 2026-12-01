from __future__ import annotations

import base64
import contextlib
import errno
import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from triptych.catalog.db import Connection, connect, transaction
from triptych.vault import KdfParams, SecretKey, VaultFile

STORE_DIR = ".triptych"
TAGS_DB = "tags.db"
TRASH_DIR = "trash"
FOLDER_SCHEMA = 2

_FOLDER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS file_tag (
    rel_path TEXT NOT NULL,
    content_hash TEXT,
    tag_id TEXT NOT NULL,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (rel_path, tag_id)
);
CREATE INDEX IF NOT EXISTS file_tag_hash ON file_tag (content_hash);
CREATE TABLE IF NOT EXISTS file_flag (
    rel_path TEXT PRIMARY KEY,
    content_hash TEXT,
    important INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tag_def (
    uid TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    color TEXT
);
"""


class FolderUnavailableError(Exception):
    pass


@dataclass(frozen=True)
class StoreLocation:
    directory: Path
    central: bool


def central_dir(central_root: Path, host_path: str) -> Path:
    return central_root / hashlib.sha256(host_path.encode()).hexdigest()[:24]


def locate(folder: Path, host_path: str, central_root: Path, dir_fd: int | None = None) -> StoreLocation:
    if dir_fd is not None:
        info = os.fstat(dir_fd)
        if not stat.S_ISDIR(info.st_mode):
            raise FolderUnavailableError(host_path)
        try:
            with contextlib.suppress(FileExistsError):
                os.mkdir(STORE_DIR, dir_fd=dir_fd)
            store_fd = os.open(STORE_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            try:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(TRASH_DIR, dir_fd=store_fd)
                test_fd = os.open(".write-test", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, dir_fd=store_fd)
                os.close(test_fd)
                os.unlink(".write-test", dir_fd=store_fd)
                return StoreLocation(folder / STORE_DIR, central=False)
            finally:
                os.close(store_fd)
        except OSError as exc:
            if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
                raise
        return StoreLocation(central_dir(central_root, host_path), central=True)

    if not folder.is_dir():
        raise FolderUnavailableError(host_path)
    in_folder = folder / STORE_DIR
    try:
        in_folder.mkdir(exist_ok=True)
        (in_folder / TRASH_DIR).mkdir(exist_ok=True)
        probe = in_folder / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return StoreLocation(in_folder, central=False)
    except OSError as exc:
        if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
            raise
    return StoreLocation(central_dir(central_root, host_path), central=True)


def salt_id(vault: VaultFile) -> str:
    return base64.b64encode(vault.salt).decode("ascii")


class FolderStore:
    def __init__(self, location: StoreLocation, key: SecretKey) -> None:
        self.location = location
        self._key = key.derive("folder tags")
        self.path = location.directory / TAGS_DB
        conn = self._connect()
        try:
            if int(conn.execute("PRAGMA user_version").fetchone()[0]) < FOLDER_SCHEMA:
                with transaction(conn):
                    for stmt in _FOLDER_SCHEMA_SQL.split(";"):
                        if stmt.strip():
                            conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {FOLDER_SCHEMA}")
        finally:
            conn.close()

    def _connect(self) -> Connection:
        return connect(self.path, self._key)

    def connect(self) -> Connection:
        return self._connect()

    @property
    def trash_dir(self) -> Path:
        return self.location.directory / TRASH_DIR

    def close(self) -> None:
        self._key.wipe()

    @property
    def key_wiped(self) -> bool:
        return self._key.wiped


def open_vault(
    location: StoreLocation, passphrase: str | None, params: KdfParams, cached: dict[str, SecretKey]
) -> tuple[VaultFile, SecretKey]:
    vault_path = location.directory / "vault.json"
    location.directory.mkdir(parents=True, exist_ok=True)
    if VaultFile.exists(vault_path):
        vault = VaultFile.load(vault_path)
        hit = cached.get(salt_id(vault))
        if hit is not None:
            return vault, hit
        if passphrase is None:
            raise FolderUnavailableError("folder key is not cached and no passphrase is available")
        return vault, vault.unlock(passphrase)
    if passphrase is None:
        raise FolderUnavailableError("a new folder store needs the passphrase")
    return VaultFile.create(vault_path, passphrase, params)
