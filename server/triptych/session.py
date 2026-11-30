from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from triptych import settings as settings_mod
from triptych.blobs import BlobStore
from triptych.catalog.db import Catalog, Connection, connect, transaction
from triptych.catalog.files import catalog_path
from triptych.catalog.migrations import migrate
from triptych.config import Config, OutsideMountError, normalize_host_path
from triptych.contained import SourceRoot, UnsafePathError, open_contained_dir
from triptych.drive.client import DriveClient
from triptych.drive.fake import FakeDrive
from triptych.drive.outbox import Outbox
from triptych.drive.reader import DriveReader
from triptych.drive.sync import DrivePoller, DriveSync
from triptych.jobs import Priority, WorkQueue
from triptych.library.assets import Assets, ReelSettings
from triptych.library.folder_store import FolderStore, FolderUnavailableError, locate, open_vault, salt_id
from triptych.library.indexer import Indexer, ScanFolder, now_ms
from triptych.library.warmer import Warmer
from triptych.library.watcher import Watcher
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


class SourceNotFoundError(Exception):
    pass


class SourceOverlapError(Exception):
    pass


class FolderPassphraseError(Exception):
    pass


class SourceSymlinkError(Exception):
    pass


_DEV_FIXTURE_KEY = "dev_fixture_seeded"


@dataclass
class Services:
    key: SecretKey
    catalog: Catalog
    thumbs: BlobStore
    work: WorkQueue
    assets: Assets
    indexer: Indexer
    watcher: Watcher | None
    roots: dict[int, SourceRoot]
    folder_stores: dict[int, FolderStore]
    settings: dict[str, Any] = field(default_factory=dict[str, Any])
    edits: threading.RLock = field(default_factory=threading.RLock)
    drive: DriveClient | None = None
    drive_reader: DriveReader | None = None
    drive_sync: DriveSync | None = None
    drive_outbox: Outbox | None = None
    drive_poller: DrivePoller | None = None
    blobs: BlobStore | None = None
    warmer: Warmer | None = None

    def reel_settings(self) -> ReelSettings:
        return ReelSettings(int(self.settings["reel_clip_ms"]), int(self.settings["reel_max_clips"]))

    def close(self) -> None:
        if self.drive_poller is not None:
            self.drive_poller.stop()
        if self.watcher is not None:
            self.watcher.stop()
        self.indexer.stop()
        self.work.stop()
        self.catalog.close()
        self.thumbs.close()
        if self.blobs is not None:
            self.blobs.close()
        for store in self.folder_stores.values():
            store.close()
        self.key.wipe()


class AppState:
    def __init__(
        self,
        config: Config,
        clock: Callable[[], float] = time.monotonic,
        start_background: bool = True,
        drive: DriveClient | None = None,
    ) -> None:
        self.config = config
        self._drive = drive
        if drive is None and config.fake_drive is not None:
            fake = FakeDrive()
            fake.seed(config.fake_drive)
            self._drive = fake
        self._clock = clock
        self._start_background = start_background
        self._lock = threading.RLock()
        self._services: Services | None = None
        self._failures = 0
        self._next_attempt = 0.0
        self._last_activity = clock()
        self._history_started = False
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
            self._open(self._check_passphrase(passphrase), passphrase)

    def _check_passphrase(self, passphrase: str) -> SecretKey:
        wait = self.retry_after()
        if wait > 0:
            raise ThrottledError(wait)
        try:
            key = VaultFile.load(self.config.vault_file).unlock(passphrase)
        except WrongPassphraseError:
            self._failures += 1
            if self._failures >= FREE_ATTEMPTS:
                self._next_attempt = self._clock() + THROTTLE_STEP_S * (self._failures - FREE_ATTEMPTS + 1)
            raise
        self._failures = 0
        self._next_attempt = 0.0
        return key

    def change_passphrase(self, old: str, new: str) -> None:
        with self._lock:
            services = self.services()
            self._check_passphrase(old).wipe()
            vault = VaultFile.load(self.config.vault_file)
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
                    conn.execute("DELETE FROM folder_key WHERE salt = ?", (salt_id(folder_vault),))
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
        roots, stores = self._open_sources(catalog, passphrase)
        work = WorkQueue(config.workers if self._start_background else 0)
        thumbs = BlobStore(config.thumbs_dir, key.derive("thumbs"))
        reader = DriveReader(self._drive) if self._drive is not None else None
        assets = Assets(
            catalog,
            thumbs,
            work=work,
            roots=roots,
            drive=self._drive,
            drive_reader=reader,
            reel_settings=lambda: self.services().reel_settings(),
            on_change=self.bump,
        )
        assets.sweep_orphans()

        def on_indexed(media_id: int, media_type: str) -> None:
            assets.ensure(media_id, "thumb", Priority.UPKEEP)
            if media_type == "video":
                assets.ensure(media_id, "reel", Priority.UPKEEP)

        indexer = Indexer(catalog, roots, self.bump, on_indexed)
        watcher = Watcher({k: r.path for k, r in roots.items()}, indexer.post) if self._start_background else None
        blobs = BlobStore(config.blobs_dir, key.derive("blobs"))
        warmer = Warmer(catalog, assets, self.bump)
        services = Services(
            key,
            catalog,
            thumbs,
            work,
            assets,
            indexer,
            watcher,
            roots,
            stores,
            current_settings,
            blobs=blobs,
            warmer=warmer,
        )
        if self._drive is not None:
            services.drive = self._drive
            services.drive_reader = reader
            services.drive_sync = DriveSync(catalog, self._drive, self.bump)
            services.drive_outbox = Outbox(catalog, self._drive, self.bump, services.drive_sync.refresh_one)
            if self._start_background:
                services.drive_poller = DrivePoller(
                    services.drive_sync, services.drive_outbox, lambda: float(services.settings["drive_poll_seconds"])
                )
        if not self._history_started:
            _clear_history(catalog)
            self._history_started = True
        self._services = services
        self._last_activity = self._clock()
        if self._start_background:
            indexer.start()
            if watcher is not None:
                watcher.start()
            if services.drive_poller is not None:
                services.drive_poller.start()
            warmer.warm_all()
        for lf_id in roots:
            indexer.post(ScanFolder(lf_id))
        self._queue_missing_thumbs(services)
        self.bump()

    def _queue_missing_thumbs(self, services: Services) -> None:
        rows = (
            services.catalog.conn()
            .execute(
                "SELECT m.id, m.type FROM media m LEFT JOIN asset a ON a.media_id = m.id AND a.kind = 'thumb' "
                "WHERE m.status = 'ok' AND m.source = 'local' AND m.type IN ('image', 'video') AND a.id IS NULL"
            )
            .fetchall()
        )
        for row in rows:
            services.assets.ensure(int(row["id"]), "thumb", Priority.UPKEEP)

    def _import_legacy_sources(self, conn: Connection) -> None:
        legacy = self.config.legacy_sources_file
        if not legacy.is_file():
            return
        entries: list[str] = []
        for line in legacy.read_text("utf-8").splitlines():
            entry = line.strip()
            if not entry or entry.startswith("#"):
                continue
            try:
                entries.append(normalize_host_path(entry))
            except ValueError:
                continue
        with transaction(conn):
            for host_path in entries:
                conn.execute(
                    "INSERT OR IGNORE INTO local_folder (host_path, added_at) VALUES (?, ?)", (host_path, now_ms())
                )
        try:
            legacy.unlink()
        except OSError as exc:
            log.warning("could not delete the legacy sources list: %s", type(exc).__name__)

    def _seed_dev_fixture(self, conn: Connection) -> None:
        fixture = self.config.fixture_library
        if self.config.mode != "dev" or fixture is None:
            return
        seeded = conn.execute("SELECT 1 FROM setting WHERE key = ?", (_DEV_FIXTURE_KEY,)).fetchone()
        if seeded is not None:
            return
        with transaction(conn):
            conn.execute(
                "INSERT OR IGNORE INTO local_folder (host_path, added_at) VALUES (?, ?)",
                (normalize_host_path(fixture), now_ms()),
            )
            conn.execute("INSERT INTO setting (key, value) VALUES (?, 'true')", (_DEV_FIXTURE_KEY,))

    def _open_sources(
        self, catalog: Catalog, passphrase: str | None
    ) -> tuple[dict[int, SourceRoot], dict[int, FolderStore]]:
        conn = catalog.conn()
        self._import_legacy_sources(conn)
        self._seed_dev_fixture(conn)
        cached = {r["salt"]: SecretKey(r["key"]) for r in conn.execute("SELECT salt, key FROM folder_key")}
        roots: dict[int, SourceRoot] = {}
        stores: dict[int, FolderStore] = {}
        for row in conn.execute("SELECT id, host_path FROM local_folder ORDER BY id").fetchall():
            lf_id, host_path = int(row["id"]), str(row["host_path"])
            try:
                root, store = self._attach(conn, lf_id, host_path, passphrase, cached)
            except (FolderUnavailableError, WrongPassphraseError, OutsideMountError, UnsafePathError, OSError) as exc:
                log.warning("local folder %s is unavailable: %s", lf_id, type(exc).__name__)
                conn.execute("UPDATE local_folder SET state = 'unavailable' WHERE id = ?", (lf_id,))
                continue
            roots[lf_id] = root
            stores[lf_id] = store
        for key in cached.values():
            key.wipe()
        return roots, stores

    def _attach(
        self, conn: Connection, lf_id: int, host_path: str, passphrase: str | None, cached: dict[str, SecretKey]
    ) -> tuple[SourceRoot, FolderStore]:
        config = self.config
        root = config.source_root(host_path)
        dir_fd = open_contained_dir(root)
        try:
            location = locate(root.path, host_path, config.central_folder_stores, dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
        vault, folder_key = open_vault(location, passphrase, config.kdf, cached)
        with transaction(conn):
            conn.execute(
                "INSERT OR IGNORE INTO folder_key (salt, key) VALUES (?, ?)", (salt_id(vault), folder_key.raw())
            )
            conn.execute(
                "UPDATE local_folder SET read_only = ?, tags_location = ?, state = "
                "CASE WHEN state = 'unavailable' THEN 'new' ELSE state END WHERE id = ?",
                (int(location.central), "central" if location.central else "folder", lf_id),
            )
        store = FolderStore(location, folder_key)
        folder_key.wipe()
        return root, store

    def add_source(self, raw_path: str, passphrase: str) -> int:
        with self._lock:
            services = self.services()
            host_path = normalize_host_path(raw_path)
            self._check_passphrase(passphrase).wipe()
            root = self.config.source_root(host_path)
            try:
                os.close(open_contained_dir(root))
            except FileNotFoundError as exc:
                raise SourceNotFoundError(host_path) from exc
            except UnsafePathError as exc:
                if not root.path.is_dir():
                    raise SourceNotFoundError(host_path) from exc
                raise SourceSymlinkError(host_path) from exc
            conn = services.catalog.conn()
            for row in conn.execute("SELECT host_path FROM local_folder"):
                existing = PurePosixPath(row["host_path"])
                candidate = PurePosixPath(host_path)
                if candidate == existing or candidate.is_relative_to(existing) or existing.is_relative_to(candidate):
                    raise SourceOverlapError(str(existing))
            with transaction(conn):
                cur = conn.execute(
                    "INSERT INTO local_folder (host_path, added_at) VALUES (?, ?)", (host_path, now_ms())
                )
            lf_id = int(cur.lastrowid or 0)
            try:
                root, store = self._attach(conn, lf_id, host_path, passphrase, {})
            except WrongPassphraseError as exc:
                with transaction(conn):
                    conn.execute("DELETE FROM local_folder WHERE id = ?", (lf_id,))
                raise FolderPassphraseError(host_path) from exc
            except BaseException:
                with transaction(conn):
                    conn.execute("DELETE FROM local_folder WHERE id = ?", (lf_id,))
                raise
            services.roots[lf_id] = root
            services.folder_stores[lf_id] = store
            if services.watcher is not None:
                services.watcher.watch(lf_id, root.path)
            services.indexer.post(ScanFolder(lf_id))
            self.bump()
            return lf_id

    def source_id_for(self, raw_path: str) -> int:
        host_path = normalize_host_path(raw_path)
        row = (
            self.services()
            .catalog.conn()
            .execute("SELECT id FROM local_folder WHERE host_path = ?", (host_path,))
            .fetchone()
        )
        if row is None:
            raise SourceNotFoundError(host_path)
        return int(row["id"])

    def remove_source(self, lf_id: int) -> None:
        with self._lock:
            services = self.services()
            conn = services.catalog.conn()
            with transaction(conn):
                cur = conn.execute("DELETE FROM local_folder WHERE id = ?", (lf_id,))
            if cur.rowcount == 0:
                raise SourceNotFoundError(str(lf_id))
            services.roots.pop(lf_id, None)
            if services.watcher is not None:
                services.watcher.unwatch(lf_id)
            store = services.folder_stores.pop(lf_id, None)
            if store is not None:
                store.close()
            self.bump()

    def quit(self) -> None:
        with self._lock:
            if self._services is not None:
                _clear_history(self._services.catalog)
            self.lock()

    def lock(self) -> None:
        with self._lock:
            services = self._services
            if services is None:
                return
            self._services = None
            store_dirs = [store.location.directory for store in services.folder_stores.values()]
            services.close()
            self._settle_disk(store_dirs)
            self.bump()

    def _settle_disk(self, store_dirs: list[Path]) -> None:
        entries = list(self.config.data_dir.glob("catalog*.db*"))
        entries += list(self.config.backups_dir.glob("*"))
        for directory in [self.config.central_folder_stores, *store_dirs]:
            if directory.is_dir():
                entries += [directory, *directory.rglob("*")]
        for entry in entries:
            try:
                os.utime(entry, (FIXED_MTIME, FIXED_MTIME), follow_symlinks=False)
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


def _clear_history(catalog: Catalog) -> None:
    with transaction(catalog.conn()) as conn:
        conn.execute("DELETE FROM action_log")
