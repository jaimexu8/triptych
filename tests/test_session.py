from __future__ import annotations

import io
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image

from conftest import PASSPHRASE, FakeClock, open_library
from triptych import session as session_mod
from triptych.catalog.db import Connection
from triptych.catalog.migrations import Migration, load_migrations
from triptych.config import Config, OutsideMountError, normalize_host_path, parse_mounts
from triptych.drive.fake import FakeDrive
from triptych.drive.model import ChangesPage, FilesPage
from triptych.drive.sync import DrivePoller
from triptych.jobs import Priority
from triptych.library import actions
from triptych.session import (
    AlreadySetUpError,
    AppState,
    LockedError,
    Services,
    ThrottledError,
)
from triptych.vault import SecretKey, WrongPassphraseError


def test_setup_then_lock_and_unlock(state: AppState) -> None:
    assert state.state == "setup"
    state.setup(PASSPHRASE)
    assert state.state == "unlocked"
    key = state.services().key
    state.lock()
    assert state.state == "locked"
    assert key.wiped
    with pytest.raises(LockedError):
        state.services()
    with pytest.raises(AlreadySetUpError):
        state.setup("another passphrase")
    state.unlock(PASSPHRASE)
    assert state.state == "unlocked"


def test_unlock_returns_before_background_warm_finishes(
    config: Config, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow_warm(self: object) -> int:
        started.set()
        assert release.wait(5)
        return 0

    def no_sweep(self: object) -> int:
        return 0

    monkeypatch.setattr("triptych.library.warmer.Warmer.warm_all", slow_warm)
    monkeypatch.setattr("triptych.library.assets.Assets.sweep_orphans", no_sweep)
    state = AppState(config, clock=clock, start_background=True)
    try:
        state.setup(PASSPHRASE)
        state.lock()
        state.unlock(PASSPHRASE)
        assert state.state == "unlocked"
        assert started.wait(2)
        assert state.state == "unlocked"
        release.set()
    finally:
        release.set()
        state.lock(keep_syncing=False)


def test_opening_reports_an_update_while_unlock_migrates(state: AppState, monkeypatch: pytest.MonkeyPatch) -> None:
    state.setup(PASSPHRASE)
    state.lock()
    seen: list[str | None] = []
    real_migrate = session_mod.migrate

    def watching(conn: Connection, key: SecretKey, backups_dir: Path) -> list[int]:
        seen.append(state.opening)
        return real_migrate(conn, key, backups_dir)

    def one_pending(conn: Connection) -> list[Migration]:
        return load_migrations()[-1:]

    monkeypatch.setattr(session_mod, "migrate", watching)
    state.unlock(PASSPHRASE)
    state.lock()
    monkeypatch.setattr(session_mod, "pending_migrations", one_pending)
    state.unlock(PASSPHRASE)
    assert seen == ["unlocking", "updating"]
    assert state.opening is None


def test_wrong_passphrases_are_throttled_after_five(state: AppState, clock: FakeClock) -> None:
    state.setup(PASSPHRASE)
    state.lock()
    for _ in range(5):
        with pytest.raises(WrongPassphraseError):
            state.unlock("nope nope")
    assert state.retry_after() == pytest.approx(2.0)
    with pytest.raises(ThrottledError):
        state.unlock(PASSPHRASE)
    clock.advance(2.0)
    with pytest.raises(WrongPassphraseError):
        state.unlock("still wrong")
    assert state.retry_after() == pytest.approx(4.0)
    clock.advance(4.0)
    state.unlock(PASSPHRASE)
    assert state.state == "unlocked"
    assert state.retry_after() == 0


def test_auto_unlock_prefix_extensions_do_not_throttle_while_unrelated_guesses_do(state: AppState) -> None:
    long_pass = "correct-horse-battery-staple"
    state.setup(long_pass)
    state.lock()
    # Typing progressively from 8 chars up to the full 28-char passphrase never trips throttling.
    for length in range(8, len(long_pass)):
        with pytest.raises(WrongPassphraseError):
            state.unlock(long_pass[:length], auto=True)
        assert state.retry_after() == 0
    state.unlock(long_pass, auto=True)
    assert state.state == "unlocked"

    # Unrelated auto guesses still throttle after 5 attempts.
    state.lock()
    for i in range(5):
        with pytest.raises(WrongPassphraseError):
            state.unlock(f"unrelated-{i}", auto=True)
    assert state.retry_after() == pytest.approx(2.0)
    with pytest.raises(ThrottledError):
        state.unlock(long_pass, auto=True)


def test_auto_lock_after_idle(state: AppState, clock: FakeClock) -> None:
    state.setup(PASSPHRASE)
    state.update_settings({"auto_lock_minutes": 2})
    clock.advance(100)
    assert not state.check_idle()
    state.touch()
    clock.advance(119)
    assert not state.check_idle()
    clock.advance(1)
    assert state.check_idle()
    assert state.state == "locked"


def test_auto_lock_waits_until_queued_work_is_done(state: AppState, clock: FakeClock) -> None:
    state.setup(PASSPHRASE)
    state.update_settings({"auto_lock_minutes": 2})
    state.services().work.submit("extract", Priority.USER_JOB, lambda: None)
    clock.advance(600)
    assert not state.check_idle()
    state.services().work.drain()
    assert state.check_idle()
    assert state.state == "locked"


def _png_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 40, 40)).save(out, "PNG")
    return out.getvalue()


class ListingDrive(FakeDrive):
    def __init__(self) -> None:
        super().__init__()
        self.listing = threading.Event()
        self.release = threading.Event()

    def list_files(self, page_token: str | None) -> FilesPage:
        self.listing.set()
        assert self.release.wait(10)
        return super().list_files(page_token)


def test_auto_lock_waits_for_a_drive_index_in_progress(config: Config, clock: FakeClock) -> None:
    drive = ListingDrive()
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    state.setup(PASSPHRASE)
    state.update_settings({"auto_lock_minutes": 2})
    services = state.services()
    assert services.drive_sync is not None
    assert services.drive_outbox is not None
    poller = DrivePoller(services.drive_sync, services.drive_outbox, lambda: 3600.0)
    services.drive_poller = poller
    poller.start()
    try:
        assert drive.listing.wait(10)
        clock.advance(600)
        assert not state.check_idle()
    finally:
        drive.release.set()
    poller.stop()
    assert not poller.busy()
    assert state.check_idle()
    assert state.state == "locked"


PNG = _png_bytes()


class CountingDrive(FakeDrive):
    def __init__(self, outbox_pending: Callable[[], int]) -> None:
        super().__init__()
        self.outbox_pending = outbox_pending
        self.pending_at_check: int | None = None
        self.checked = threading.Event()

    def changes(self, page_token: str) -> ChangesPage:
        if not self.checked.is_set():
            self.pending_at_check = self.outbox_pending()
            self.checked.set()
        return super().changes(page_token)


def test_drive_changes_are_read_between_batches_of_a_long_upload_backlog(config: Config, clock: FakeClock) -> None:
    holder: list[Services] = []
    drive = CountingDrive(lambda: holder[0].drive_outbox.counts()[0] if holder[0].drive_outbox else 0)
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    state.setup(PASSPHRASE)
    services = state.services()
    holder.append(services)
    assert services.drive_sync is not None
    assert services.drive_outbox is not None
    services.drive_sync.run_once()
    root = (
        services.catalog.conn()
        .execute(
            "SELECT f.id FROM folder f JOIN drive_state s ON s.id = 1 "
            "WHERE f.source = 'drive' AND f.drive_folder_id = s.root_folder_id"
        )
        .fetchone()
    )
    for i in range(12):
        actions.upload_file(services, int(root["id"]), f"photo_{i}.png", PNG)
    poller = DrivePoller(services.drive_sync, services.drive_outbox, lambda: 3600.0, flush_per_pass=4)
    poller.start()
    try:
        assert drive.checked.wait(10)
    finally:
        poller.stop()
    assert drive.pending_at_check is not None
    assert drive.pending_at_check > 0
    state.lock()


def test_container_path_maps_under_the_mount() -> None:
    config = Config(
        data_dir=Path("/data"),
        token="t",
        mounts=(("/Users/me", "/host/0"), ("/Volumes", "/host/1"), ("/Users/me/Shared", "/host/2")),
    )
    assert config.container_path("/Users/me/Pictures/Trips") == Path("/host/0/Pictures/Trips")
    assert config.container_path("/Volumes/CARD/DCIM") == Path("/host/1/CARD/DCIM")
    assert config.container_path("/Users/me/Shared/x") == Path("/host/2/x")
    assert parse_mounts("/Users/me=/host/0;/Volumes=/host/1") == (("/Users/me", "/host/0"), ("/Volumes", "/host/1"))
    with pytest.raises(OutsideMountError):
        config.container_path("/Users/meg/Pictures")
    with pytest.raises(ValueError, match=r"\.\."):
        normalize_host_path("/Users/me/../other")


def test_change_passphrase_rewraps_vault(state: AppState, library: Path) -> None:
    open_library(state, library)
    with pytest.raises(WrongPassphraseError):
        state.change_passphrase("wrong", "brand new passphrase")
    state.change_passphrase(PASSPHRASE, "brand new passphrase")
    state.lock()
    with pytest.raises(WrongPassphraseError):
        state.unlock(PASSPHRASE)
    state.unlock("brand new passphrase")
    state.lock()


def _all_keys_wiped(st: AppState) -> tuple[list[object], Callable[[], bool]]:
    services = st.services()
    holders: list[object] = [services.catalog, services.thumbs]
    key = services.key

    def check() -> bool:
        return key.wiped and services.catalog.key_wiped and services.thumbs.key_wiped

    return holders, check


def test_lock_wipes_every_derived_key(state: AppState, library: Path) -> None:
    open_library(state, library)
    holders, check = _all_keys_wiped(state)
    assert len(holders) == 2
    assert not check()
    state.lock()
    assert check()


def test_auto_lock_wipes_every_derived_key(state: AppState, library: Path, clock: FakeClock) -> None:
    open_library(state, library)
    _, check = _all_keys_wiped(state)
    clock.advance(5 * 60)
    assert state.check_idle()
    assert check()
