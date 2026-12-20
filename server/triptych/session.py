from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from triptych import blob_dir
from triptych import settings as settings_mod
from triptych.blobs import BlobStore, SealedWriter
from triptych.catalog.db import Catalog, connect, transaction
from triptych.catalog.files import catalog_path
from triptych.catalog.migrations import migrate
from triptych.config import Config
from triptych.drive.client import DriveClient
from triptych.drive.downloader import SyncDownloader
from triptych.drive.fake import FakeDrive
from triptych.drive.google import GoogleDriveClient, fetch_account_and_root
from triptych.drive.locked_sync import LockedSync, Wanted, apply_journal
from triptych.drive.oauth import (
    FLOW_TTL_S,
    HttpTransport,
    OAuthError,
    OAuthRecord,
    PendingOAuthFlow,
    UrllibTransport,
    build_auth_flow,
    delete_oauth_record,
    exchange_code,
    load_oauth_record,
    parse_client_config,
    revoke_token,
    save_oauth_record,
    update_oauth_tokens,
)
from triptych.drive.outbox import Outbox
from triptych.drive.reader import DriveReader
from triptych.drive.sync import DrivePoller, DriveSync, reset_drive_catalog
from triptych.jobs import WorkQueue
from triptych.lanes import Lanes, Performance
from triptych.library import batch_jobs as batch_jobs_mod
from triptych.library import exporter
from triptych.library.assets import Assets, ReelSettings
from triptych.library.batch_jobs import BatchJobManager
from triptych.library.downloads import DownloadTickets
from triptych.library.warmer import Warmer
from triptych.lru import LruBytes
from triptych.notify import Notifier
from triptych.vault import FIXED_MTIME, SecretKey, VaultFile, WrongPassphraseError

log = logging.getLogger(__name__)

State = Literal["setup", "locked", "unlocked"]
FREE_ATTEMPTS = 5
THROTTLE_STEP_S = 2.0
MAX_AUTO_PREFIX_STEPS = 64


class LockedError(Exception):
    pass


@dataclass(frozen=True)
class BrowserSession:
    label: str
    created_at: float


class ThrottledError(Exception):
    def __init__(self, retry_after_s: float) -> None:
        super().__init__(f"retry in {retry_after_s:.1f}s")
        self.retry_after_s = retry_after_s


class AlreadySetUpError(Exception):
    pass


class LruCache[V]:
    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._items: OrderedDict[Hashable, V] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> V | None:
        with self._lock:
            found = self._items.get(key)
            if found is not None:
                self._items.move_to_end(key)
            return found

    def put(self, key: Hashable, value: V) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


def sweep_orphan_blobs(catalog: Catalog, blobs: BlobStore) -> int:
    candidates = blobs.all_ids()
    if not candidates:
        return 0
    conn = catalog.conn()
    referenced: set[str] = {str(r[0]) for r in conn.execute("SELECT blob_id FROM media WHERE blob_id IS NOT NULL")}
    referenced.update(
        str(r[0])
        for r in conn.execute(
            "SELECT json_extract(payload, '$.blob') FROM sync_queue "
            "WHERE op = 'upload' AND status IN ('pending', 'failed') "
            "AND json_extract(payload, '$.blob') IS NOT NULL"
        )
    )
    removed = 0
    for blob_id in candidates - referenced:
        blobs.delete(blob_id)
        removed += 1
    return removed


@dataclass
class Services:
    key: SecretKey
    catalog: Catalog
    thumbs: BlobStore
    work: WorkQueue
    assets: Assets
    settings: dict[str, Any] = field(default_factory=dict[str, Any])
    edits: threading.RLock = field(default_factory=threading.RLock)
    drive: DriveClient | None = None
    drive_reader: DriveReader | None = None
    drive_sync: DriveSync | None = None
    drive_outbox: Outbox | None = None
    drive_poller: DrivePoller | None = None
    blobs: BlobStore | None = None
    warmer: Warmer | None = None
    batch_jobs: BatchJobManager | None = None
    zip_thumbs: LruBytes = field(default_factory=lambda: LruBytes(512))
    pdf_page_cache: LruBytes = field(default_factory=lambda: LruBytes(64))
    pdf_size_cache: LruCache[list[dict[str, float]]] = field(
        default_factory=lambda: LruCache[list[dict[str, float]]](256)
    )
    lanes: Lanes = field(default_factory=Lanes)
    drive_downloader: SyncDownloader | None = None
    downloads: DownloadTickets = field(default_factory=DownloadTickets)
    stopping: threading.Event = field(default_factory=threading.Event)

    def has_work(self) -> bool:
        return (
            self.work.pending() > 0
            or (self.drive_poller is not None and self.drive_poller.busy())
            or (self.drive_downloader is not None and self.drive_downloader.busy())
        )

    def reel_settings(self) -> ReelSettings:
        return ReelSettings(int(self.settings["reel_clip_ms"]), int(self.settings["reel_max_clips"]))

    def sweep_orphan_blobs(self) -> int:
        if self.blobs is None:
            return 0
        return sweep_orphan_blobs(self.catalog, self.blobs)

    def close(self) -> None:
        self.stopping.set()
        if self.batch_jobs is not None:
            self.batch_jobs.cancel_all()
        if self.drive_poller is not None:
            self.drive_poller.stop()
        if self.drive_downloader is not None:
            self.drive_downloader.stop()
        if self.drive_outbox is not None:
            self.drive_outbox.close()
        self.lanes.stop()
        self.work.stop()
        self.assets.close()
        self.catalog.close()
        self.thumbs.close()
        if self.blobs is not None:
            self.blobs.close()
        self.zip_thumbs.clear()
        self.pdf_page_cache.clear()
        self.pdf_size_cache.clear()
        self.downloads.clear()
        self.key.wipe()


class AppState:
    def __init__(
        self,
        config: Config,
        clock: Callable[[], float] = time.monotonic,
        start_background: bool = True,
        drive: DriveClient | None = None,
        drive_transport: HttpTransport | None = None,
    ) -> None:
        self.config = config
        self._drive = drive
        self._drive_transport: HttpTransport = drive_transport or UrllibTransport()
        self._pending_oauth: PendingOAuthFlow | None = None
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
        self._auto_prefix_hash: bytes | None = None
        self._auto_prefix_len = 0
        self._auto_prefix_steps = 0
        self._last_activity = clock()
        self._history_started = False
        self._locked_sync: LockedSync | None = None
        self._browser_sessions: dict[str, BrowserSession] = {}
        self.generation = 0
        self.changes = Notifier()

    @property
    def has_drive(self) -> bool:
        return self._drive is not None

    def set_drive(self, drive: DriveClient) -> None:
        with self._lock:
            self._drive = drive
            if self._services is not None:
                self._attach_drive_services(self._services, drive)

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
            self._open(key)

    def unlock(self, passphrase: str, *, auto: bool = False) -> None:
        with self._lock:
            if self._services is not None:
                return
            self._open(self._check_passphrase(passphrase, auto=auto))

    def setup_session(self, passphrase: str, label: str) -> str:
        with self._lock:
            self.setup(passphrase)
            return self._new_session(label)

    def sign_in(self, passphrase: str, label: str, *, auto: bool = False) -> str:
        with self._lock:
            key = self._check_passphrase(passphrase, auto=auto)
            if self._services is None:
                self._open(key)
            else:
                key.wipe()
                self._last_activity = self._clock()
            return self._new_session(label)

    def _new_session(self, label: str) -> str:
        session_id = secrets.token_urlsafe(32)
        self._browser_sessions[session_id] = BrowserSession(label, self._clock())
        self.changes.notify()
        return session_id

    def session_label(self, session_id: str | None) -> str | None:
        if not session_id or self._services is None:
            return None
        found = self._browser_sessions.get(session_id)
        return found.label if found is not None else None

    def _clear_auto_prefix(self) -> None:
        self._auto_prefix_hash = None
        self._auto_prefix_len = 0
        self._auto_prefix_steps = 0

    def _is_auto_prefix_extension(self, passphrase: str) -> bool:
        if (
            self._auto_prefix_hash is None
            or len(passphrase) <= self._auto_prefix_len
            or self._auto_prefix_steps >= MAX_AUTO_PREFIX_STEPS
        ):
            return False
        prefix_hash = hashlib.sha256(passphrase[: self._auto_prefix_len].encode("utf-8")).digest()
        return hmac.compare_digest(prefix_hash, self._auto_prefix_hash)

    def _check_passphrase(self, passphrase: str, *, auto: bool = False) -> SecretKey:
        wait = self.retry_after()
        if wait > 0:
            raise ThrottledError(wait)
        try:
            key = VaultFile.load(self.config.vault_file).unlock(passphrase)
        except WrongPassphraseError:
            if auto and self._is_auto_prefix_extension(passphrase):
                self._auto_prefix_steps += 1
                self._auto_prefix_hash = hashlib.sha256(passphrase.encode("utf-8")).digest()
                self._auto_prefix_len = len(passphrase)
                raise
            self._failures += 1
            if auto:
                self._auto_prefix_hash = hashlib.sha256(passphrase.encode("utf-8")).digest()
                self._auto_prefix_len = len(passphrase)
                self._auto_prefix_steps = 0
            else:
                self._clear_auto_prefix()
            if self._failures >= FREE_ATTEMPTS:
                self._next_attempt = self._clock() + THROTTLE_STEP_S * (self._failures - FREE_ATTEMPTS + 1)
            raise
        self._failures = 0
        self._next_attempt = 0.0
        self._clear_auto_prefix()
        return key

    def change_passphrase(self, old: str, new: str) -> None:
        with self._lock:
            services = self.services()
            self._check_passphrase(old).wipe()
            vault = VaultFile.load(self.config.vault_file)
            vault.rewrap(services.key, new, self.config.kdf)

    def _open(self, key: SecretKey) -> None:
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
        lanes = Lanes(_performance(current_settings))
        background = self._start_background
        work = WorkQueue(
            lanes.cpu.limit if background else 0,
            interactive_workers=1 if background else 0,
            transcode_workers=lanes.transcode.limit if background else 0,
        )
        lanes.cpu_demand = work.pending
        if background:
            lanes.on_cpu_limit = work.resize
            lanes.on_transcode_limit = lambda limit: work.resize_pool("transcode", limit)
        thumbs = BlobStore(config.thumbs_dir, key.derive("thumbs"))
        blobs = BlobStore(config.blobs_dir, key.derive("blobs"))
        self._stop_locked_sync()
        apply_journal(catalog, blobs, self.journal_path)
        active_drive = self._drive or self._load_google_drive(catalog)
        reader = DriveReader(active_drive) if active_drive is not None else None
        assets = Assets(
            catalog,
            thumbs,
            work=work,
            transcode=lanes.transcode,
            drive=active_drive,
            drive_reader=reader,
            file_blobs=blobs,
            reel_settings=lambda: self.services().reel_settings(),
            on_change=self.bump,
        )
        warmer = Warmer(catalog, assets, self.bump)
        batch_jobs = BatchJobManager(work, self.bump)
        services = Services(
            key,
            catalog,
            thumbs,
            work,
            assets,
            current_settings,
            blobs=blobs,
            warmer=warmer,
            batch_jobs=batch_jobs,
            lanes=lanes,
            downloads=DownloadTickets(self._clock),
        )
        if active_drive is not None:
            self._attach_drive_services(services, active_drive, reader)
        if not self._history_started:
            _clear_history(catalog)
            self._history_started = True
        self._services = services
        self._last_activity = self._clock()
        if self._start_background:
            lanes.start()
            if services.drive_poller is not None:
                services.drive_poller.start()
            if services.drive_downloader is not None:
                services.drive_downloader.start()
            exporter.resume_export_jobs(services, config)
            batch_jobs_mod.resume_extractions(services)
        self.bump()
        self.changes.notify()
        if self._start_background:
            threading.Thread(target=self._finish_open, args=(services,), name="unlock-warm", daemon=True).start()
        else:
            assets.sweep_orphans()
            services.sweep_orphan_blobs()
            warmer.warm_all()

    def _finish_open(self, services: Services) -> None:
        try:
            if self._services is not services:
                return
            services.assets.sweep_orphans()
            if self._services is not services:
                return
            services.sweep_orphan_blobs()
            if self._services is not services:
                return
            if services.warmer is not None:
                services.warmer.warm_all()
            if self._services is services:
                self.bump()
        except Exception:
            log.exception("post-unlock warm failed")

    def _load_google_drive(self, catalog: Catalog) -> GoogleDriveClient | None:
        record = load_oauth_record(catalog.conn())
        if record is None:
            return None
        return self._build_google_client(catalog, record)

    def _build_google_client(self, catalog: Catalog, record: OAuthRecord) -> GoogleDriveClient:
        def persist_tokens(access: str, refresh: str, expires_at: int) -> None:
            try:
                update_oauth_tokens(catalog.conn(), access, refresh, expires_at)
            except RuntimeError:
                return

        return GoogleDriveClient(
            oauth_config=record.client_config,
            access_token=record.access_token,
            refresh_token=record.refresh_token,
            expires_at=record.expires_at,
            account_email=record.account,
            root_folder_id=record.root_folder_id,
            transport=self._drive_transport,
            on_token_refresh=persist_tokens,
        )

    def _attach_drive_services(
        self, services: Services, client: DriveClient, reader: DriveReader | None = None
    ) -> None:
        drive_reader = reader or DriveReader(client)
        services.drive = client
        services.drive_reader = drive_reader
        services.assets.set_drive(client, drive_reader)
        services.drive_sync = DriveSync(
            services.catalog,
            client,
            self.bump,
            blobs=services.blobs,
            thumbs=services.thumbs,
            reader=drive_reader,
        )
        if services.drive_outbox is not None:
            services.drive_outbox.close()
        services.drive_outbox = Outbox(
            services.catalog,
            client,
            self.bump,
            services.drive_sync.refresh_one,
            blobs=services.blobs,
            lanes=services.lanes,
        )
        if services.drive_downloader is not None:
            services.drive_downloader.stop()
            services.drive_downloader = None
        if services.blobs is not None:
            config = self.config
            warmer = services.warmer
            services.drive_downloader = SyncDownloader(
                services.catalog,
                client,
                services.blobs,
                services.lanes,
                self.bump,
                free_space=lambda: _free_bytes(config),
                after_fetch=None if warmer is None else warmer.warm_media,
            )
        if self._start_background:
            downloader = services.drive_downloader
            services.drive_poller = DrivePoller(
                services.drive_sync,
                services.drive_outbox,
                lambda: float(services.settings["drive_poll_seconds"]),
                after_sync=downloader.poke if downloader is not None else None,
            )

    def start_drive_oauth(self, raw_config: str | dict[str, Any], redirect_uri: str) -> str:
        with self._lock:
            self.services()
            oauth_cfg = parse_client_config(raw_config)
            flow, auth_url = build_auth_flow(oauth_cfg, redirect_uri, now=self._clock())
            self._pending_oauth = flow
            return auth_url

    def complete_drive_oauth(self, state: str, code: str) -> str:
        with self._lock:
            services = self.services()
            flow = self._pending_oauth
            if flow is None or not state or not hmac.compare_digest(flow.state, state):
                raise OAuthError("invalid or expired OAuth state")
            if self._clock() - flow.created_at > FLOW_TTL_S:
                self._pending_oauth = None
                raise OAuthError("OAuth sign-in timed out; try again")
            self._pending_oauth = None
        tokens = exchange_code(flow, code, self._drive_transport)
        account, root_id = fetch_account_and_root(tokens.access_token, self._drive_transport)
        record = OAuthRecord(
            client_id=flow.config.client_id,
            client_secret=flow.config.client_secret,
            token_uri=flow.config.token_uri,
            refresh_token=tokens.refresh_token,
            access_token=tokens.access_token,
            expires_at=tokens.expires_at,
            account=account,
            root_folder_id=root_id,
            scopes=tokens.scopes,
        )
        with self._lock:
            services = self.services()
            if services.drive_poller is not None:
                services.drive_poller.stop()
                services.drive_poller = None
            conn = services.catalog.conn()
            existing = conn.execute("SELECT account, root_folder_id FROM drive_state WHERE id = 1").fetchone()
            if existing is not None and (
                (existing["account"] and existing["account"] != record.account)
                or (existing["root_folder_id"] and existing["root_folder_id"] != record.root_folder_id)
            ):
                reset_drive_catalog(conn, blobs=services.blobs, thumbs=services.thumbs)
            save_oauth_record(conn, record)
            client = self._build_google_client(services.catalog, record)
            self._attach_drive_services(services, client)
            if services.drive_poller is not None:
                services.drive_poller.start()
                services.drive_poller.poke()
            if services.drive_downloader is not None and self._start_background:
                services.drive_downloader.start()
            self.bump()
        return account

    def disconnect_drive(self) -> None:
        with self._lock:
            services = self.services()
            if services.drive_poller is not None:
                services.drive_poller.stop()
                services.drive_poller = None
            conn = services.catalog.conn()
            record = load_oauth_record(conn)
            delete_oauth_record(conn)
            reset_drive_catalog(conn, blobs=services.blobs, thumbs=services.thumbs)
            self._drive = None
            if services.drive_downloader is not None:
                services.drive_downloader.stop()
                services.drive_downloader = None
            services.drive = None
            services.drive_reader = None
            services.drive_sync = None
            if services.drive_outbox is not None:
                services.drive_outbox.close()
            services.drive_outbox = None
            services.assets.set_drive(None, None)
            self.bump()
        if record is not None:
            revoke_token(record.refresh_token, self._drive_transport)

    def quit(self) -> None:
        with self._lock:
            if self._services is not None:
                _clear_history(self._services.catalog)
            self.lock(keep_syncing=False)

    def lock(self, *, keep_syncing: bool = True) -> None:
        with self._lock:
            self._pending_oauth = None
            self._clear_auto_prefix()
            self._browser_sessions.clear()
            services = self._services
            if services is None:
                if not keep_syncing:
                    self._stop_locked_sync()
                self.changes.notify()
                return
            self._services = None
            locked_sync = self._prepare_locked_sync(services) if keep_syncing else None
            services.close()
            self._settle_disk()
            if locked_sync is not None:
                self._locked_sync = locked_sync
                if self._start_background:
                    locked_sync.start()
            self.bump()
            self.changes.notify()

    def shutdown(self) -> None:
        self.lock(keep_syncing=False)

    @property
    def journal_path(self) -> Path:
        return self.config.data_dir / "locked-sync.journal"

    @property
    def locked_sync(self) -> LockedSync | None:
        return self._locked_sync

    def _stop_locked_sync(self) -> None:
        current = self._locked_sync
        self._locked_sync = None
        if current is not None:
            current.stop()

    def _prepare_locked_sync(self, services: Services) -> LockedSync | None:
        downloader, client, blobs = services.drive_downloader, services.drive, services.blobs
        if downloader is None or client is None or blobs is None:
            return None
        if not services.settings.get("sync_while_locked", True) or downloader.paused():
            return None
        downloader.stop()
        rows = (
            services.catalog.conn()
            .execute(
                "SELECT id, drive_file_id, size_bytes FROM media WHERE source = 'drive' AND sync_state = 'pinned' "
                "AND blob_id IS NULL AND status != 'missing' AND drive_file_id NOT LIKE 'pending:%' "
                "ORDER BY important_effective DESC, size_bytes ASC, id ASC"
            )
            .fetchall()
        )
        if not rows:
            return None
        wanted = [Wanted(int(r["id"]), str(r["drive_file_id"]), int(r["size_bytes"])) for r in rows]
        config = self.config
        return LockedSync(
            client,
            SealedWriter(blobs.root, blobs.public_key()),
            self.journal_path,
            wanted,
            free_space=lambda: _free_bytes(config),
            on_change=self.bump,
        )

    def _settle_disk(self) -> None:
        entries = list(self.config.data_dir.glob("catalog*.db*"))
        entries += list(self.config.backups_dir.glob("*"))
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
        if self._clock() - self._last_activity >= limit and not services.has_work():
            self.lock()
            return True
        return False

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        services = self.services()
        services.settings = settings_mod.save(services.catalog.conn(), changes)
        if "performance" in changes:
            services.lanes.set_policy(_performance(services.settings))
        return services.settings


def _free_bytes(config: Config) -> int | None:
    usage = blob_dir.blob_volume(config)
    return usage[0] if usage else None


def _performance(values: dict[str, Any]) -> Performance:
    return "throughput" if values.get("performance") == "throughput" else "reserve"


def _clear_history(catalog: Catalog) -> None:
    with transaction(catalog.conn()) as conn:
        conn.execute("DELETE FROM action_log")
