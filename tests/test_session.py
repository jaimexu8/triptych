from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from conftest import FAST_KDF, PASSPHRASE, FakeClock, index_all
from triptych.config import Config
from triptych.library.folder_store import STORE_DIR
from triptych.session import AlreadySetUpError, AppState, LockedError, ThrottledError
from triptych.sources import write_sources
from triptych.vault import WrongPassphraseError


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


def test_folder_store_is_created_and_travels_with_folder(state: AppState, library: Path, tmp_path: Path) -> None:
    state.setup(PASSPHRASE)
    store_dir = library / STORE_DIR
    assert (store_dir / "tags.db").is_file()
    assert (store_dir / "vault.json").is_file()
    assert (store_dir / "trash").is_dir()
    assert not (store_dir / "tags.db").read_bytes().startswith(b"SQLite format 3")
    state.lock()

    other = Config(data_dir=tmp_path / "other-computer", token="t", kdf=FAST_KDF)
    write_sources(other.sources_file, [str(library)])
    second = AppState(other, start_background=False)
    second.setup(PASSPHRASE)
    lf = second.services().catalog.conn().execute("SELECT state, tags_location FROM local_folder").fetchone()
    assert (lf["state"], lf["tags_location"]) == ("new", "folder")
    second.lock()

    third = Config(data_dir=tmp_path / "third", token="t", kdf=FAST_KDF)
    write_sources(third.sources_file, [str(library)])
    stranger = AppState(third, start_background=False)
    stranger.setup("a different passphrase")
    row = stranger.services().catalog.conn().execute("SELECT state FROM local_folder").fetchone()
    assert row["state"] == "unavailable"
    stranger.lock()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_read_only_folder_keeps_tags_centrally(config: Config, library: Path, tmp_path: Path) -> None:
    readonly = tmp_path / "camera-card"
    shutil.copytree(library / "Paris", readonly)
    readonly.chmod(0o555)
    try:
        write_sources(config.sources_file, [str(readonly)])
        st = AppState(config, start_background=False)
        st.setup(PASSPHRASE)
        lf = st.services().catalog.conn().execute("SELECT read_only, tags_location FROM local_folder").fetchone()
        assert (lf["read_only"], lf["tags_location"]) == (1, "central")
        assert not (readonly / STORE_DIR).exists()
        central = list(config.central_folder_stores.iterdir())
        assert len(central) == 1
        assert (central[0] / "tags.db").is_file()
        index_all(st)
        count = st.services().catalog.conn().execute("SELECT count(*) FROM media WHERE status = 'ok'").fetchone()[0]
        assert count == 4
        st.lock()
    finally:
        readonly.chmod(0o755)


def test_removed_source_is_dropped_on_unlock(state: AppState, config: Config, library: Path) -> None:
    state.setup(PASSPHRASE)
    index_all(state)
    state.lock()
    write_sources(config.sources_file, [])
    state.unlock(PASSPHRASE)
    conn = state.services().catalog.conn()
    assert conn.execute("SELECT count(*) FROM local_folder").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM media").fetchone()[0] == 0


def test_change_passphrase_rewraps_vault_and_folders(state: AppState, library: Path, tmp_path: Path) -> None:
    state.setup(PASSPHRASE)
    with pytest.raises(WrongPassphraseError):
        state.change_passphrase("wrong", "brand new passphrase")
    state.change_passphrase(PASSPHRASE, "brand new passphrase")
    state.lock()
    with pytest.raises(WrongPassphraseError):
        state.unlock(PASSPHRASE)
    state.unlock("brand new passphrase")
    state.lock()
    other = Config(data_dir=tmp_path / "elsewhere", token="t", kdf=FAST_KDF)
    write_sources(other.sources_file, [str(library)])
    fresh = AppState(other, start_background=False)
    fresh.setup("brand new passphrase")
    row = fresh.services().catalog.conn().execute("SELECT state FROM local_folder").fetchone()
    assert row["state"] != "unavailable"
    fresh.lock()
