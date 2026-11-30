from __future__ import annotations

from pathlib import Path

import pytest

from conftest import PASSPHRASE, FakeClock
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.library import actions
from triptych.session import AppState, Services


@pytest.fixture
def drive(library: Path) -> FakeDrive:
    fake = FakeDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def srv(config: Config, clock: FakeClock, drive: FakeDrive, library: Path) -> Services:
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    state.setup(PASSPHRASE)
    state.add_source(str(library), PASSPHRASE)
    services = state.services()
    assert services.drive_sync is not None
    services.drive_sync.run_once()
    return services


def flush(srv: Services) -> None:
    assert srv.drive_outbox is not None and srv.drive_sync is not None
    srv.drive_outbox.flush()
    srv.drive_sync.run_once()


def media_id(srv: Services, rel: str) -> int:
    row = (
        srv.catalog.conn()
        .execute("SELECT id FROM media WHERE source = 'drive' AND rel_path = ? AND status != 'missing'", (rel,))
        .fetchone()
    )
    assert row is not None, rel
    return int(row["id"])


def folder_id(srv: Services, rel: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM folder WHERE source = 'drive' AND rel_path = ?", (rel,)).fetchone()
    assert row is not None, rel
    return int(row["id"])


def remote(drive: FakeDrive, name: str) -> list[tuple[str, str, bool]]:
    found = [f for f in drive.list_all() if f.name == name]
    return [(f.name, drive.peek(f.parent).name if f.parent else "", f.trashed) for f in found]


def pending(srv: Services) -> int:
    assert srv.drive_outbox is not None
    return srv.drive_outbox.counts()[0]


def test_rename_shows_at_once_and_syncs_to_drive(srv: Services, drive: FakeDrive) -> None:
    mid = media_id(srv, "Paris/eiffel.png")
    actions.rename_item(srv, mid, None, "tower")
    assert media_id(srv, "Paris/tower.png") == mid
    assert pending(srv) == 1
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    assert media_id(srv, "Paris/tower.png") == mid
    flush(srv)
    assert pending(srv) == 0
    assert remote(drive, "tower.png") == [("tower.png", "Paris", False)]


def test_changes_queue_while_offline_and_apply_in_order(srv: Services, drive: FakeDrive) -> None:
    drive.offline = True
    made = actions.create_folder(srv, folder_id(srv, ""), "Picks")
    actions.move_items(srv, [media_id(srv, "Paris/cafe.gif")], [], made["folder_id"])
    actions.rename_item(srv, None, folder_id(srv, "Trips/2024"), "Year 2024")
    assert media_id(srv, "Picks/cafe.gif")
    assert pending(srv) == 3
    assert srv.drive_outbox is not None
    assert srv.drive_outbox.flush() == 0
    assert pending(srv) == 3

    drive.offline = False
    srv.catalog.conn().execute("UPDATE sync_queue SET next_attempt_at = 0")
    flush(srv)
    assert pending(srv) == 0
    assert remote(drive, "cafe.gif") == [("cafe.gif", "Picks", False)]
    assert remote(drive, "Year 2024") == [("Year 2024", "Trips", False)]
    assert media_id(srv, "Trips/Year 2024/img1.jpg")
    assert media_id(srv, "Picks/cafe.gif")


def test_trash_and_undo_on_drive(srv: Services, drive: FakeDrive) -> None:
    mid = media_id(srv, "square.png")
    res = actions.trash_items(srv, [mid], [])
    flush(srv)
    assert remote(drive, "square.png") == [("square.png", "My Drive", True)]
    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    assert remote(drive, "square.png") == [("square.png", "My Drive", False)]
    assert media_id(srv, "square.png") == mid


def test_trash_a_drive_folder_and_undo(srv: Services, drive: FakeDrive) -> None:
    res = actions.trash_items(srv, [], [folder_id(srv, "Family")])
    flush(srv)
    with pytest.raises(AssertionError):
        media_id(srv, "Family/Alice/garden.jpg")
    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    assert media_id(srv, "Family/Alice/garden.jpg")
    assert remote(drive, "Family") == [("Family", "My Drive", False)]


def test_copy_a_file_and_a_folder_on_drive(srv: Services, drive: FakeDrive) -> None:
    target = folder_id(srv, "Paris")
    res = actions.copy_items(srv, [media_id(srv, "Paris/eiffel.png")], [folder_id(srv, "Family/Bob")], target)
    assert media_id(srv, "Paris/eiffel copy.png")
    assert media_id(srv, "Paris/Bob/hike.jpg")
    flush(srv)
    assert sorted(remote(drive, "eiffel copy.png")) == [("eiffel copy.png", "Paris", False)]
    assert sorted(remote(drive, "hike.jpg")) == [("hike.jpg", "Bob", False), ("hike.jpg", "Bob", False)]
    copy = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel copy.png"))
    original = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    assert drive.download(copy.id, 0, copy.size) == drive.download(original.id, 0, original.size)

    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    assert remote(drive, "eiffel copy.png") == [("eiffel copy.png", "Paris", True)]


def test_drive_and_local_items_dont_mix(srv: Services) -> None:
    srv.indexer.run_until_idle()
    local = srv.catalog.conn().execute("SELECT id FROM media WHERE source = 'local' LIMIT 1").fetchone()[0]
    with pytest.raises(ValueError, match="isn't supported"):
        actions.move_items(srv, [local], [], folder_id(srv, "Paris"))


def test_names_clash_inside_a_drive_folder(srv: Services) -> None:
    with pytest.raises(FileExistsError):
        actions.rename_item(srv, media_id(srv, "Trips/2023/beach_1.jpg"), None, "beach_2")


def test_a_change_drive_refuses_is_not_applied_and_drive_wins(srv: Services, drive: FakeDrive) -> None:
    mid = media_id(srv, "Paris/night.heic")
    actions.rename_item(srv, mid, None, "evening")
    drive.delete(next(f.id for f in drive.list_all() if f.name == "night.heic"))
    flush(srv)
    assert srv.drive_outbox is not None
    assert srv.drive_outbox.counts() == (0, 1)
    gone = srv.catalog.conn().execute("SELECT status FROM media WHERE id = ?", (mid,)).fetchone()[0]
    assert gone == "missing"
