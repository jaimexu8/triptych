from __future__ import annotations

from pathlib import Path

import pytest

from conftest import PASSPHRASE, FakeClock
from triptych.config import Config
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.drive.projects_shared import PREFIX as PROJECT_PREFIX
from triptych.drive.props import decode_important, decode_tags
from triptych.drive.shared import DEFINITIONS
from triptych.library import actions, exporter, projects, tags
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


def test_drive_file_tag_sync_and_undo(srv: Services, drive: FakeDrive) -> None:
    tid = tags.create_tag(srv.catalog.conn(), "Favorite")
    flush(srv)
    assert DEFINITIONS in drive.appdata

    mid = media_id(srv, "Paris/eiffel.png")
    res = actions.change_tags(srv, [mid], tid, "assign")
    assert pending(srv) == 1
    flush(srv)
    assert pending(srv) == 0

    drive_file = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    tag_uids = decode_tags(drive_file.app_properties)
    tag_row = srv.catalog.conn().execute("SELECT uid FROM tag WHERE id = ?", (tid,)).fetchone()
    assert tag_row["uid"] in tag_uids

    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    drive_file = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    assert not decode_tags(drive_file.app_properties)


def test_drive_importance_sync_and_undo(srv: Services, drive: FakeDrive) -> None:
    mid = media_id(srv, "Paris/eiffel.png")
    res1 = actions.set_importance(srv, "media", [mid], True)
    fid = folder_id(srv, "Paris")
    res2 = actions.set_importance(srv, "folder", [fid], True)
    flush(srv)

    file_obj = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    folder_obj = drive.peek(next(f.id for f in drive.list_all() if f.name == "Paris"))
    assert decode_important(file_obj.app_properties)
    assert decode_important(folder_obj.app_properties)

    actions.undo_batch(srv, res1["batch_id"])
    actions.undo_batch(srv, res2["batch_id"])
    flush(srv)

    file_obj = drive.peek(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    folder_obj = drive.peek(next(f.id for f in drive.list_all() if f.name == "Paris"))
    assert not decode_important(file_obj.app_properties)
    assert not decode_important(folder_obj.app_properties)


def test_drive_shared_definitions_sync_across_computers(
    config: Config, clock: FakeClock, drive: FakeDrive, srv: Services
) -> None:
    gid = tags.create_tag(srv.catalog.conn(), "Ratings", exclusive=True)
    tid = tags.create_tag(srv.catalog.conn(), "5-Star", parent_id=gid)
    mid = media_id(srv, "Paris/eiffel.png")
    actions.change_tags(srv, [mid], tid, "assign")
    flush(srv)

    # Set up second machine sharing the same Drive
    state2_path = config.data_dir / "second_machine"
    state2_path.mkdir(parents=True, exist_ok=True)
    cfg2 = Config(data_dir=state2_path, token="test-token-2", kdf=config.kdf)
    state2 = AppState(cfg2, clock=clock, start_background=False, drive=drive)
    state2.setup(PASSPHRASE)
    srv2 = state2.services()
    assert srv2.drive_sync is not None
    srv2.drive_sync.run_once()

    group2 = srv2.catalog.conn().execute("SELECT * FROM tag WHERE name = 'Ratings'").fetchone()
    assert group2 is not None and bool(group2["exclusive"])
    tag2 = srv2.catalog.conn().execute("SELECT * FROM tag WHERE name = '5-Star'").fetchone()
    assert tag2 is not None
    assert tag2["parent_id"] == group2["id"]

    tag1 = srv.catalog.conn().execute("SELECT uid FROM tag WHERE id = ?", (tid,)).fetchone()
    assert tag2["uid"] == tag1["uid"]

    mid2 = media_id(srv2, "Paris/eiffel.png")
    tags_on_file = [
        r["tag_id"]
        for r in srv2.catalog.conn().execute("SELECT tag_id FROM media_tag WHERE media_id = ?", (mid2,)).fetchall()
    ]
    assert tag2["id"] in tags_on_file


def _second_machine(config: Config, clock: FakeClock, drive: FakeDrive) -> Services:
    state2_path = config.data_dir / "second_machine"
    state2_path.mkdir(parents=True, exist_ok=True)
    cfg2 = Config(data_dir=state2_path, token="test-token-2", kdf=config.kdf)
    state2 = AppState(cfg2, clock=clock, start_background=False, drive=drive)
    state2.setup(PASSPHRASE)
    srv2 = state2.services()
    assert srv2.drive_sync is not None
    srv2.drive_sync.run_once()
    flush(srv2)
    return srv2


def test_drive_project_sync_across_computers(config: Config, clock: FakeClock, drive: FakeDrive, srv: Services) -> None:
    mid = media_id(srv, "Paris/eiffel.png")
    created = projects.create_project(srv.catalog.conn(), "Trip")
    projects.place_media_in_panel(srv.catalog.conn(), created["id"], created["slides"][0]["panels"][0]["id"], mid)
    flush(srv)

    project_files = [name for name in drive.appdata if name.startswith(PROJECT_PREFIX)]
    assert len(project_files) == 1

    srv2 = _second_machine(config, clock, drive)
    remote = srv2.catalog.conn().execute("SELECT * FROM project WHERE name = 'Trip'").fetchone()
    assert remote is not None
    uid1 = srv.catalog.conn().execute("SELECT uid FROM project WHERE id = ?", (created["id"],)).fetchone()
    assert remote["uid"] == uid1["uid"]

    mid2 = media_id(srv2, "Paris/eiffel.png")
    panel = (
        srv2.catalog.conn()
        .execute(
            """
        SELECT pa.media_id FROM panel pa
        JOIN slide s ON s.id = pa.slide_id
        WHERE s.project_id = ? AND pa.panel_index = 0
        """,
            (remote["id"],),
        )
        .fetchone()
    )
    assert panel is not None and int(panel["media_id"]) == mid2


def test_drive_project_conflict_keeps_conflicted_copy(
    config: Config, clock: FakeClock, drive: FakeDrive, srv: Services
) -> None:
    created = projects.create_project(srv.catalog.conn(), "Shared")
    flush(srv)
    srv2 = _second_machine(config, clock, drive)
    row2 = srv2.catalog.conn().execute("SELECT id FROM project WHERE name = 'Shared'").fetchone()
    assert row2 is not None

    projects.update_project_settings(srv.catalog.conn(), created["id"], {"name": "From A"})
    # Force A's unpublished edit older than B's so the remote save wins on sync.
    conn = srv.catalog.conn()
    local_updated = int(
        conn.execute("SELECT updated_at FROM project WHERE id = ?", (created["id"],)).fetchone()["updated_at"]
    )
    conn.execute(
        "UPDATE project SET updated_at = ?, published = 0 WHERE id = ?",
        (local_updated - 10_000, created["id"]),
    )
    projects.update_project_settings(srv2.catalog.conn(), int(row2["id"]), {"name": "From B"})
    flush(srv2)

    # B's save is on Drive while A's edit is still unpublished locally.
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    flush(srv)

    names = {r["name"] for r in srv.catalog.conn().execute("SELECT name FROM project").fetchall()}
    assert "From B" in names
    assert "From A (conflicted copy)" in names


def test_drive_project_delete_removes_appdata(srv: Services, drive: FakeDrive) -> None:
    created = projects.create_project(srv.catalog.conn(), "Temp")
    flush(srv)
    assert any(name.startswith(PROJECT_PREFIX) for name in drive.appdata)

    projects.delete_project(srv.catalog.conn(), created["id"])
    flush(srv)
    assert not any(name.startswith(PROJECT_PREFIX) for name in drive.appdata)


def test_export_failure_logs_land_as_text_files_in_one_drive_folder(srv: Services, drive: FakeDrive) -> None:
    conn = srv.catalog.conn()
    project = projects.get_project(conn, projects.create_project(conn, "Movie")["id"])
    for job_id in (7, 8):
        job = {"id": job_id, "format": "mp4", "stage": "encoding", "settings": {"fps": 30}}
        exporter.queue_failure_log(conn, job, project, exporter.ExportError(f"ffmpeg failed for job {job_id}"))
    flush(srv)

    (folder,) = [f for f in drive.list_all() if f.name == exporter.LOG_FOLDER]
    assert folder.parent == ROOT_ID and folder.is_folder
    logs = sorted((f for f in drive.list_all() if f.parent == folder.id), key=lambda f: f.name)
    assert [f.name.endswith(f"_job{n}.txt") for f, n in zip(logs, (7, 8), strict=True)] == [True, True]
    text = drive.download(logs[0].id, 0, logs[0].size - 1).decode("utf-8")
    assert "Export job: 7" in text
    assert "Project: Movie" in text
    assert "ExportError: ffmpeg failed for job 7" in text
