from __future__ import annotations

import io
import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image

from conftest import FAST_KDF, PASSPHRASE, FakeClock, index_all, open_library
from triptych.config import Config, OutsideMountError, normalize_host_path, parse_mounts
from triptych.drive.fake import FakeDrive
from triptych.drive.model import ChangesPage, FilesPage
from triptych.drive.sync import DrivePoller
from triptych.jobs import Priority
from triptych.library import actions
from triptych.library.folder_store import STORE_DIR
from triptych.session import (
    AlreadySetUpError,
    AppState,
    FolderPassphraseError,
    LockedError,
    Services,
    SourceNotFoundError,
    SourceOverlapError,
    ThrottledError,
)
from triptych.vault import FIXED_MTIME, WrongPassphraseError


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


def test_folder_store_is_created_and_travels_with_folder(state: AppState, library: Path, tmp_path: Path) -> None:
    open_library(state, library)
    store_dir = library / STORE_DIR
    assert (store_dir / "tags.db").is_file()
    assert (store_dir / "vault.json").is_file()
    assert (store_dir / "trash").is_dir()
    assert not (store_dir / "tags.db").read_bytes().startswith(b"SQLite format 3")
    state.lock()

    second = AppState(Config(data_dir=tmp_path / "other-computer", token="t", kdf=FAST_KDF), start_background=False)
    open_library(second, library)
    lf = second.services().catalog.conn().execute("SELECT state, tags_location FROM local_folder").fetchone()
    assert (lf["state"], lf["tags_location"]) == ("new", "folder")
    second.lock()

    stranger = AppState(Config(data_dir=tmp_path / "third", token="t", kdf=FAST_KDF), start_background=False)
    stranger.setup("a different passphrase")
    with pytest.raises(FolderPassphraseError):
        stranger.add_source(str(library), "a different passphrase")
    assert stranger.services().catalog.conn().execute("SELECT count(*) FROM local_folder").fetchone()[0] == 0
    stranger.lock()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_read_only_folder_keeps_tags_centrally(state: AppState, config: Config, library: Path, tmp_path: Path) -> None:
    readonly = tmp_path / "camera-card"
    shutil.copytree(library / "Paris", readonly)
    readonly.chmod(0o555)
    try:
        open_library(state, readonly)
        lf = state.services().catalog.conn().execute("SELECT read_only, tags_location FROM local_folder").fetchone()
        assert (lf["read_only"], lf["tags_location"]) == (1, "central")
        assert not (readonly / STORE_DIR).exists()
        central = list(config.central_folder_stores.iterdir())
        assert len(central) == 1
        assert (central[0] / "tags.db").is_file()
        index_all(state)
        count = state.services().catalog.conn().execute("SELECT count(*) FROM media WHERE status = 'ok'").fetchone()[0]
        assert count == 4
        state.lock()
        assert {int(p.stat().st_mtime) for p in central[0].rglob("*")} == {FIXED_MTIME}
    finally:
        readonly.chmod(0o755)


def test_sources_persist_across_lock_and_can_be_removed(state: AppState, library: Path) -> None:
    lf_id = open_library(state, library)
    index_all(state)
    state.lock()
    state.unlock(PASSPHRASE)
    services = state.services()
    assert list(services.roots) == [lf_id]
    state.remove_source(lf_id)
    conn = services.catalog.conn()
    assert conn.execute("SELECT count(*) FROM local_folder").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM media").fetchone()[0] == 0
    assert services.roots == {}
    with pytest.raises(SourceNotFoundError):
        state.remove_source(lf_id)


def test_add_source_validates_path_and_passphrase(state: AppState, library: Path, tmp_path: Path) -> None:
    open_library(state, library)
    with pytest.raises(WrongPassphraseError):
        state.add_source(str(tmp_path), "wrong passphrase")
    with pytest.raises(ValueError, match="absolute"):
        state.add_source("relative/path", PASSPHRASE)
    with pytest.raises(SourceNotFoundError):
        state.add_source(str(tmp_path / "missing"), PASSPHRASE)
    with pytest.raises(SourceOverlapError):
        state.add_source(str(library / "Paris"), PASSPHRASE)
    with pytest.raises(SourceOverlapError):
        state.add_source(str(library), PASSPHRASE)


def test_folders_outside_the_mount_root_are_refused(tmp_path: Path, library: Path) -> None:
    mounted = Config(
        data_dir=tmp_path / "data",
        token="t",
        kdf=FAST_KDF,
        mounts=((str(library.parent), str(library.parent)),),
    )
    st = AppState(mounted, start_background=False)
    st.setup(PASSPHRASE)
    with pytest.raises(OutsideMountError):
        st.add_source("/somewhere/else", PASSPHRASE)
    st.add_source(str(library), PASSPHRASE)
    st.lock()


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


def test_change_passphrase_rewraps_vault_and_folders(state: AppState, library: Path, tmp_path: Path) -> None:
    open_library(state, library)
    with pytest.raises(WrongPassphraseError):
        state.change_passphrase("wrong", "brand new passphrase")
    state.change_passphrase(PASSPHRASE, "brand new passphrase")
    state.lock()
    with pytest.raises(WrongPassphraseError):
        state.unlock(PASSPHRASE)
    state.unlock("brand new passphrase")
    state.lock()
    fresh = AppState(Config(data_dir=tmp_path / "elsewhere", token="t", kdf=FAST_KDF), start_background=False)
    fresh.setup("brand new passphrase")
    fresh.add_source(str(library), "brand new passphrase")
    row = fresh.services().catalog.conn().execute("SELECT state FROM local_folder").fetchone()
    assert row["state"] != "unavailable"
    fresh.lock()


def _all_keys_wiped(st: AppState) -> tuple[list[object], Callable[[], bool]]:
    services = st.services()
    holders: list[object] = [services.catalog, services.thumbs, *services.folder_stores.values()]
    key = services.key

    def check() -> bool:
        return (
            key.wiped
            and services.catalog.key_wiped
            and services.thumbs.key_wiped
            and all(store.key_wiped for store in services.folder_stores.values())
        )

    return holders, check


def test_lock_wipes_every_derived_key(state: AppState, library: Path) -> None:
    open_library(state, library)
    holders, check = _all_keys_wiped(state)
    assert len(holders) == 3
    assert not check()
    state.lock()
    assert check()


def test_auto_lock_wipes_every_derived_key(state: AppState, library: Path, clock: FakeClock) -> None:
    open_library(state, library)
    _, check = _all_keys_wiped(state)
    clock.advance(5 * 60)
    assert state.check_idle()
    assert check()


def test_source_root_is_named_after_the_host_folder(tmp_path: Path, library: Path) -> None:
    host_side = tmp_path / "Pictures"
    mounted = Config(data_dir=tmp_path / "data", token="t", kdf=FAST_KDF, mounts=((str(host_side), str(library)),))
    st = AppState(mounted, start_background=False)
    st.setup(PASSPHRASE)
    st.add_source(str(host_side), PASSPHRASE)
    index_all(st)
    root = st.services().catalog.conn().execute("SELECT name FROM folder WHERE parent_id IS NULL").fetchone()
    assert library.name != "Pictures"
    assert root["name"] == "Pictures"
    st.lock()


def test_change_passphrase_drops_the_old_folder_key(state: AppState, library: Path) -> None:
    open_library(state, library)
    state.change_passphrase(PASSPHRASE, "brand new passphrase")
    rows = state.services().catalog.conn().execute("SELECT count(*) FROM folder_key").fetchone()[0]
    assert rows == 1
