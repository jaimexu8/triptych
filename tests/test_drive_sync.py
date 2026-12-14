from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlcipher3.dbapi2 import OperationalError

from conftest import PASSPHRASE
from triptych.catalog.db import Catalog, connect
from triptych.catalog.migrations import load_migrations, migrate
from triptych.drive.client import DriveOfflineError
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.drive.sync import DrivePoller, DriveSync
from triptych.session import AppState
from triptych.vault import SecretKey


@pytest.fixture
def catalog(state: AppState) -> Catalog:
    state.setup(PASSPHRASE)
    return state.services().catalog


@pytest.fixture
def drive(library: Path) -> FakeDrive:
    fake = FakeDrive(page_size=4)
    fake.seed(library)
    return fake


def media(catalog: Catalog) -> dict[str, dict[str, object]]:
    rows = catalog.conn().execute("SELECT * FROM media WHERE source = 'drive' AND status != 'missing'")
    return {r["rel_path"]: dict(r) for r in rows}


def folders(catalog: Catalog) -> dict[str, int]:
    rows = catalog.conn().execute("SELECT rel_path, id FROM folder WHERE source = 'drive'")
    return {r["rel_path"]: r["id"] for r in rows}


def find(drive: FakeDrive, name: str) -> str:
    return next(f.id for f in drive.list_all() if f.name == name)


def test_full_index_builds_the_tree_from_pages_in_any_order(catalog: Catalog, drive: FakeDrive) -> None:
    changes: list[int] = []
    result = DriveSync(catalog, drive, lambda: changes.append(1)).run_once()
    assert result.full
    files = media(catalog)
    assert "Paris/eiffel.png" in files
    assert "Trips/2023/beach_1.jpg" in files
    assert "notes.txt" not in files
    eiffel = files["Paris/eiffel.png"]
    assert eiffel["sync_state"] == "cloud"
    assert eiffel["status"] == "ok"
    assert eiffel["width"] and eiffel["height"]
    assert eiffel["folder_id"] == folders(catalog)["Paris"]
    assert folders(catalog)[""] is not None
    root = (
        catalog.conn().execute("SELECT name, parent_id FROM folder WHERE rel_path = '' AND source = 'drive'").fetchone()
    )
    assert (root["name"], root["parent_id"]) == ("My Drive", None)
    state = catalog.conn().execute("SELECT changes_token, account FROM drive_state").fetchone()
    assert state["changes_token"] is not None
    assert state["account"] == "fake@example.com"
    assert len(changes) > 2


def test_catch_up_applies_renames_moves_trash_and_new_files(catalog: Catalog, drive: FakeDrive, library: Path) -> None:
    sync = DriveSync(catalog, drive, lambda: None)
    sync.run_once()
    drive.update(find(drive, "eiffel.png"), name="tower.png")
    drive.update(find(drive, "cafe.gif"), parent=find(drive, "Family"))
    drive.update(find(drive, "Trips"), name="Journeys")
    drive.update(find(drive, "louvre.webp"), trashed=True)
    drive.update(find(drive, "Bob"), trashed=True)
    drive.add_file("new.png", (library / "square.png").read_bytes(), find(drive, "Paris"))
    drive.add_file("readme.txt", b"hello", ROOT_ID)

    result = sync.run_once()
    assert not result.full
    files = media(catalog)
    assert "Paris/tower.png" in files
    assert "Paris/eiffel.png" not in files
    assert "Family/cafe.gif" in files
    assert "Journeys/2023/beach_1.jpg" in files
    assert not any(p.startswith("Trips/") for p in files)
    assert "Paris/louvre.webp" not in files
    assert "Family/Bob/hike.jpg" not in files
    assert "Family/Bob" not in folders(catalog)
    assert "Paris/new.png" in files
    assert "readme.txt" not in files
    assert files["Journeys/2023/beach_1.jpg"]["folder_id"] == folders(catalog)["Journeys/2023"]


def test_an_expired_token_triggers_a_full_reindex(catalog: Catalog, drive: FakeDrive) -> None:
    sync = DriveSync(catalog, drive, lambda: None)
    sync.run_once()
    drive.delete(find(drive, "square.png"))
    drive.expire_tokens()
    assert sync.run_once().full
    assert "square.png" not in media(catalog)


def test_offline_keeps_the_saved_token_and_records_the_error(catalog: Catalog, drive: FakeDrive) -> None:
    sync = DriveSync(catalog, drive, lambda: None)
    sync.run_once()
    token = catalog.conn().execute("SELECT changes_token FROM drive_state").fetchone()[0]
    drive.offline = True
    with pytest.raises(DriveOfflineError):
        sync.run_once()
    row = catalog.conn().execute("SELECT changes_token, last_error FROM drive_state").fetchone()
    assert (row["changes_token"], row["last_error"]) == (token, "DriveOfflineError")
    drive.offline = False
    sync.run_once()
    assert catalog.conn().execute("SELECT last_error FROM drive_state").fetchone()[0] is None


def test_a_restarted_fake_drive_reindexes_from_scratch(catalog: Catalog, library: Path) -> None:
    first = FakeDrive()
    first.seed(library)
    first.add_folder("Extra")
    DriveSync(catalog, first, lambda: None).run_once()
    fresh = FakeDrive()
    fresh.seed(library)
    assert DriveSync(catalog, fresh, lambda: None).run_once().full
    assert "Extra" not in folders(catalog)


def test_migration_0018_reindexes_drive_to_pick_up_photo_rotation(tmp_path: Path) -> None:
    key = SecretKey.generate()
    db = connect(tmp_path / "catalog.db", key)
    for m in load_migrations()[:17]:
        db.executescript(f"BEGIN IMMEDIATE;\n{m.sql}\nPRAGMA user_version = {m.version};\nCOMMIT;")
    db.execute("UPDATE drive_state SET changes_token = 'tok-41' WHERE id = 1")

    assert 18 in migrate(db, key, tmp_path / "backups")

    assert db.execute("SELECT changes_token FROM drive_state WHERE id = 1").fetchone()[0] is None


def test_seeding_skips_everything_inside_hidden_folders(tmp_path: Path) -> None:
    (tmp_path / ".triptych" / "trash").mkdir(parents=True)
    (tmp_path / ".triptych" / "tags.db").write_bytes(b"x")
    (tmp_path / ".triptych" / "trash" / "old.png").write_bytes(b"x")
    (tmp_path / "keep.png").write_bytes(b"x")
    fake = FakeDrive()
    fake.seed(tmp_path)
    assert sorted(f.name for f in fake.list_all()) == ["My Drive", "keep.png"]


def test_drive_poller_keeps_running_after_a_locked_catalog() -> None:
    calls = {"n": 0}
    sync = MagicMock()
    outbox = MagicMock()
    outbox.next_attempt_in.return_value = None

    def once() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("database is locked")

    sync.run_once.side_effect = once
    poller = DrivePoller(sync, outbox, interval_s=lambda: 0.05)
    poller.start()
    deadline = time.monotonic() + 2
    while calls["n"] < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    poller.stop()
    assert calls["n"] >= 2


def test_sync_definitions_does_not_overwrite_pending_local_tag_edits(catalog: Catalog, drive: FakeDrive) -> None:
    from triptych.drive.outbox import Outbox
    from triptych.drive.shared import DEFINITIONS
    from triptych.library import tags as tag_lib

    sync = DriveSync(catalog, drive, lambda: None)
    outbox = Outbox(catalog, drive, lambda: None, sync.refresh_one)
    sync.run_once()

    conn = catalog.conn()
    tid = tag_lib.create_tag(conn, "OldName")
    outbox.flush()
    assert drive.read_appdata(DEFINITIONS) is not None

    tag_lib.update_tag(conn, tid, name="NewName")

    sync.run_once()
    row = conn.execute("SELECT name FROM tag WHERE id = ?", (tid,)).fetchone()
    assert row["name"] == "NewName"

    outbox.flush()
    sync.run_once()
    row = conn.execute("SELECT name FROM tag WHERE id = ?", (tid,)).fetchone()
    assert row["name"] == "NewName"
    raw = drive.read_appdata(DEFINITIONS)
    assert raw is not None and b"NewName" in raw
