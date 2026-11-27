from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from triptych import settings as settings_mod
from triptych.blobs import BlobStore
from triptych.catalog.db import Catalog, connect, transaction
from triptych.catalog.files import catalog_path
from triptych.catalog.migrations import migrate
from triptych.config import Config
from triptych.jobs import Priority, WorkQueue
from triptych.library.assets import Assets, ReelSettings
from triptych.library.folder_store import FolderStore, FolderUnavailableError, locate, open_vault, salt_id
from triptych.library.indexer import Indexer, ScanFolder, now_ms
from triptych.library.watcher import Watcher
from triptych.sources import read_sources
from triptych.vault import FIXED_MTIME, SecretKey, VaultFile, WrongPassphraseError

log = logging.getLogger(__name__)

State = Literal["setup", "locked", "unlocked"]
FREE_ATTEMPTS = 5
THROTTLE_STEP_S = 2.0


class LockedError(Exception):
    pass


class ThrottledError(Exception):
    def __init__(self, retry_after_s: float) -> None:
        super().__init__(f"retry in {retry_after_s:.1f}s")
        self.retry_after_s = retry_after_s


class AlreadySetUpError(Exception):
    pass


@dataclass
class Services:
    key: SecretKey
    catalog: Catalog
    thumbs: BlobStore
    work: WorkQueue
    assets: Assets
    indexer: Indexer
    watcher: Watcher | None
    roots: dict[int, Path]
    folder_stores: dict[int, FolderStore]
    settings: dict[str, Any] = field(default_factory=dict[str, Any])

    def reel_settings(self) -> ReelSettings:
        return ReelSettings(int(self.settings["reel_clip_ms"]), int(self.settings["reel_max_clips"]))

    def close(self) -> None:
        if self.watcher is not None:
            self.watcher.stop()
        self.indexer.stop()
        self.work.stop()
        self.catalog.close()
        for store in self.folder_stores.values():
            store.close()
        self.key.wipe()


class AppState:
    def __init__(
        self,
        config: Config,
        clock: Callable[[], float] = time.monotonic,
        start_background: bool = True,
    ) -> None:
        self.config = config
        self._clock = clock
        self._start_background = start_background
        self._lock = threading.RLock()
        self._services: Services | None = None
        self._failures = 0
        self._next_attempt = 0.0
        self._last_activity = clock()
        self.generation = 0

    @property
    def state(self) -> State:
        if self._services is not None:
            return "unlocked"
        return "locked" if VaultFile.exists(self.config.vault_file) else "setup"

    def retry_after(self) -> float:
        return max(0.0, self._next_attempt - self._clock())

    def bump(self) -> None:
        self.generation += 1

    def services(self) -> Services:
        current = self._services
        if current is None:
            raise LockedError
        return current

    def touch(self) -> None:
        self._last_activity = self._clock()

    def setup(self, passphrase: str) -> None:
        with self._lock:
            if VaultFile.exists(self.config.vault_file):
                raise AlreadySetUpError
            self.config.data_dir.mkdir(parents=True, exist_ok=True)
            _, key = VaultFile.create(self.config.vault_file, passphrase, self.config.kdf)
            self._open(key, passphrase)

    def unlock(self, passphrase: str) -> None:
        with self._lock:
            if self._services is not None:
                return
            wait = self.retry_after()
            if wait > 0:
                raise ThrottledError(wait)
            vault = VaultFile.load(self.config.vault_file)
            try:
                key = vault.unlock(passphrase)
            except WrongPassphraseError:
                self._failures += 1
                if self._failures >= FREE_ATTEMPTS:
                    self._next_attempt = self._clock() + THROTTLE_STEP_S * (self._failures - FREE_ATTEMPTS + 1)
                raise
            self._failures = 0
            self._next_attempt = 0.0
            self._open(key, passphrase)

    def change_passphrase(self, old: str, new: str) -> None:
        with self._lock:
            services = self.services()
            vault = VaultFile.load(self.config.vault_file)
            vault.unlock(old).wipe()
            vault.rewrap(services.key, new, self.config.kdf)
            for lf_id, store in services.folder_stores.items():
                folder_vault = VaultFile.load(store.location.directory / "vault.json")
                cached = (
                    services.catalog.conn()
                    .execute("SELECT key FROM folder_key WHERE salt = ?", (salt_id(folder_vault),))
                    .fetchone()
                )
                if cached is None:
                    log.warning("folder %s key is not cached; it keeps the old passphrase", lf_id)
                    continue
                folder_key = SecretKey(cached["key"])
                rewrapped = folder_vault.rewrap(folder_key, new, self.config.kdf)
                with transaction(services.catalog.conn()) as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO folder_key (salt, key) VALUES (?, ?)",
                        (salt_id(rewrapped), folder_key.raw()),
                    )
                folder_key.wipe()

    def _open(self, key: SecretKey, passphrase: str | None) -> None:
        config = self.config
        catalog_key = key.derive("catalog")
        path = catalog_path(config.data_dir, versioned=config.mode == "dev")
        conn = connect(path, catalog_key)
        try:
            migrate(conn, catalog_key, config.backups_dir)
        finally:
            conn.close()
        catalog = Catalog(path, catalog_key)
        current_settings = settings_mod.load_all(catalog.conn())
        roots, stores = self._reconcile_sources(catalog, passphrase)
        work = WorkQueue(config.workers if self._start_background else 0)
        thumbs = BlobStore(config.thumbs_dir, key.derive("thumbs"))
        assets = Assets(
            catalog,
            thumbs,
            work=work,
            roots=roots,
            reel_settings=lambda: self.services().reel_settings(),
            on_change=self.bump,
        )
        assets.sweep_orphans()

        def on_indexed(media_id: int, media_type: str) -> None:
            assets.ensure(media_id, "thumb", Priority.UPKEEP)
            if media_type == "video":
                assets.ensure(media_id, "reel", Priority.UPKEEP)

        indexer = Indexer(catalog, roots, self.bump, on_indexed)
        watcher = Watcher(roots, indexer.post) if self._start_background else None
        services = Services(key, catalog, thumbs, work, assets, indexer, watcher, roots, stores, current_settings)
        self._services = services
        self._last_activity = self._clock()
        if self._start_background:
            indexer.start()
            if watcher is not None:
                watcher.start()
        for lf_id in roots:
            indexer.post(ScanFolder(lf_id))
        self._queue_missing_thumbs(services)
        self.bump()

    def _queue_missing_thumbs(self, services: Services) -> None:
        rows = (
            services.catalog.conn()
            .execute(
                "SELECT m.id, m.type FROM media m LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'thumb' "
                "WHERE m.status = 'ok' AND m.type IN ('image', 'video') AND a.id IS NULL"
            )
            .fetchall()
        )
        for row in rows:
            services.assets.ensure(int(row["id"]), "thumb", Priority.UPKEEP)

    def _reconcile_sources(
        self, catalog: Catalog, passphrase: str | None
    ) -> tuple[dict[int, Path], dict[int, FolderStore]]:
        config = self.config
        conn = catalog.conn()
        listed = read_sources(config.sources_file)
        with transaction(conn):
            known = {r["host_path"]: int(r["id"]) for r in conn.execute("SELECT id, host_path FROM local_folder")}
            for host_path, lf_id in known.items():
                if host_path not in listed:
                    conn.execute("DELETE FROM local_folder WHERE id = ?", (lf_id,))
            for host_path in listed:
                if host_path not in known:
                    conn.execute("INSERT INTO local_folder (host_path, added_at) VALUES (?, ?)", (host_path, now_ms()))
        cached = {r["salt"]: SecretKey(r["key"]) for r in conn.execute("SELECT salt, key FROM folder_key")}
        roots: dict[int, Path] = {}
        stores: dict[int, FolderStore] = {}
        for row in conn.execute("SELECT id, host_path FROM local_folder ORDER BY id").fetchall():
            lf_id, host_path = int(row["id"]), str(row["host_path"])
            root = config.container_path(host_path)
            try:
                location = locate(root, host_path, config.central_folder_stores)
                vault, folder_key = open_vault(location, passphrase, config.kdf, cached)
                with transaction(conn):
                    conn.execute(
                        "INSERT OR IGNORE INTO folder_key (salt, key) VALUES (?, ?)",
                        (salt_id(vault), folder_key.raw()),
                    )
                    conn.execute(
                        "UPDATE local_folder SET read_only = ?, tags_location = ?, state = "
                        "CASE WHEN state = 'unavailable' THEN 'new' ELSE state END WHERE id = ?",
                        (int(location.central), "central" if location.central else "folder", lf_id),
                    )
                stores[lf_id] = FolderStore(location, folder_key)
                roots[lf_id] = root
            except (FolderUnavailableError, WrongPassphraseError, OSError) as exc:
                log.warning("local folder %s is unavailable: %s", lf_id, type(exc).__name__)
                conn.execute("UPDATE local_folder SET state = 'unavailable' WHERE id = ?", (lf_id,))
        for key in cached.values():
            key.wipe()
        return roots, stores

    def lock(self) -> None:
        with self._lock:
            services = self._services
            if services is None:
                return
            self._services = None
            services.close()
            self._settle_disk()
            self.bump()

    def _settle_disk(self) -> None:
        for entry in self.config.data_dir.glob("catalog*.db*"):
            try:
                os.utime(entry, (FIXED_MTIME, FIXED_MTIME))
            except OSError:
                continue

    def check_idle(self) -> bool:
        services = self._services
        if services is None:
            return False
        limit = float(services.settings["auto_lock_minutes"]) * 60
        if self._clock() - self._last_activity >= limit:
            self.lock()
            return True
        return False

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        services = self.services()
        services.settings = settings_mod.save(services.catalog.conn(), changes)
        return services.settings
