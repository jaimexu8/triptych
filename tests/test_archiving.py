from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from conftest import PASSPHRASE, FakeClock
from triptych.catalog.db import transaction
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.drive.scope import SyncScope, apply_scope, save_scope
from triptych.library import actions, archiving, batch_jobs, browse, duplicates
from triptych.library.archive_scope import archive_folder_id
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
    services.indexer.run_until_idle()
    services.work.drain()
    assert services.drive_sync is not None
    services.drive_sync.run_once()
    return services


def flush(srv: Services) -> None:
    assert srv.drive_outbox is not None and srv.drive_sync is not None
    srv.drive_outbox.flush()
    srv.drive_sync.run_once()


def row_id(srv: Services, table: str, source: str, rel: str) -> int:
    status = " AND status != 'missing'" if table == "media" else ""
    row = (
        srv.catalog.conn()
        .execute(f"SELECT id FROM {table} WHERE source = ? AND rel_path = ?{status}", (source, rel))
        .fetchone()
    )
    assert row is not None, rel
    return int(row["id"])


def listed(srv: Services, q: browse.BrowseQuery) -> set[str]:
    conn = srv.catalog.conn()
    return {str(i["name"]) for i in browse.page(conn, q, 0, 10_000)}


def remote_parent(drive: FakeDrive, name: str) -> list[tuple[str, bool]]:
    found = [f for f in drive.list_all() if f.name == name]
    return sorted((drive.peek(f.parent).name if f.parent else "", f.trashed) for f in found)


def test_archiving_a_drive_file_moves_it_into_archive_and_out_of_normal_views(srv: Services, drive: FakeDrive) -> None:
    mid = row_id(srv, "media", "drive", "Paris/eiffel.png")
    all_view = browse.BrowseQuery(view="all", flat=True)
    assert "eiffel.png" in listed(srv, all_view)

    res = archiving.archive_items(srv, [mid], [])
    assert res["count"] == 1
    conn = srv.catalog.conn()
    archive = archive_folder_id(conn)
    assert archive is not None
    assert row_id(srv, "media", "drive", "Archive/eiffel.png") == mid

    flush(srv)
    assert remote_parent(drive, "eiffel.png") == [("Archive", False)]
    assert archive_folder_id(conn) == archive
    assert row_id(srv, "media", "drive", "Archive/eiffel.png") == mid

    drive_root = row_id(srv, "folder", "drive", "")
    assert "Archive" not in listed(srv, browse.BrowseQuery(view="folder", folder_id=drive_root))
    assert mid not in {i["id"] for i in browse.page(conn, all_view, 0, 10_000) if i["kind"] == "media"}
    assert mid not in {
        i["id"]
        for i in browse.page(conn, browse.BrowseQuery(view="folder", folder_id=drive_root, flat=True), 0, 10_000)
        if i["kind"] == "media"
    }

    inside = browse.page(conn, browse.BrowseQuery(view="folder", folder_id=archive), 0, 100)
    assert [(i["name"], i["archived"], i["defer_load"]) for i in inside] == [("eiffel.png", True, True)]

    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    assert remote_parent(drive, "eiffel.png") == [("Paris", False)]
    assert row_id(srv, "media", "drive", "Paris/eiffel.png") == mid


@pytest.mark.parametrize(("include_archive", "deferred"), [(True, False), (False, True)])
def test_archived_files_load_normally_only_when_local_sync_includes_the_archive(
    srv: Services, include_archive: bool, deferred: bool
) -> None:
    mid = row_id(srv, "media", "drive", "square.png")
    archiving.archive_items(srv, [mid], [])
    conn = srv.catalog.conn()
    archive = archive_folder_id(conn)
    with transaction(conn):
        save_scope(conn, SyncScope(mode="everything", include_archive=include_archive))
    apply_scope(conn)
    inside = browse.page(conn, browse.BrowseQuery(view="folder", folder_id=archive), 0, 100)
    assert [(i["name"], i["defer_load"]) for i in inside] == [("square.png", deferred)]


def test_archive_renames_on_name_clash_and_skips_already_archived_items(
    srv: Services, drive: FakeDrive, library: Path
) -> None:
    first = row_id(srv, "media", "drive", "Family/Alice/garden.jpg")
    archiving.archive_items(srv, [first], [])
    drive.add_file("garden.jpg", (library / "Family/Alice/garden.jpg").read_bytes(), drive.root_id())
    flush(srv)
    second = row_id(srv, "media", "drive", "garden.jpg")

    res = archiving.archive_items(srv, [second, first], [])
    assert res["count"] == 1
    assert row_id(srv, "media", "drive", "Archive/garden copy.jpg") == second
    assert row_id(srv, "media", "drive", "Archive/garden.jpg") == first


def test_archiving_a_drive_folder_hides_its_files_from_duplicates(srv: Services) -> None:
    conn = srv.catalog.conn()
    before = {g.content_hash for g in duplicates.list_duplicate_groups(conn)}
    assert before, "fixture library is seeded both locally and on Drive, so every file has a duplicate"
    archiving.archive_items(srv, [], [row_id(srv, "folder", "drive", "Family")])
    hashes = {
        str(r["content_hash"])
        for r in conn.execute("SELECT content_hash FROM media WHERE source = 'drive' AND rel_path LIKE 'Archive/%'")
    }
    after = {g.content_hash for g in duplicates.list_duplicate_groups(conn)}
    assert hashes & before
    assert not (hashes & after)


def test_archiving_local_items_uploads_them_and_trashes_the_originals(
    srv: Services, drive: FakeDrive, library: Path
) -> None:
    mid = row_id(srv, "media", "local", "square.png")
    fid = row_id(srv, "folder", "local", "Family/Bob")
    original = (library / "square.png").read_bytes()

    res = archiving.archive_items(srv, [mid], [fid])
    assert res["failed"] == []
    assert res["count"] == 2
    assert not (library / "square.png").exists()
    assert not (library / "Family/Bob").exists()

    conn = srv.catalog.conn()
    uploaded = row_id(srv, "media", "drive", "Archive/square.png")
    assert row_id(srv, "media", "drive", "Archive/Bob/hike.jpg")
    remote = drive.peek(str(conn.execute("SELECT drive_file_id FROM media WHERE id = ?", (uploaded,)).fetchone()[0]))
    assert drive.download(remote.id, 0, remote.size) == original

    actions.undo_batch(srv, res["batch_id"])
    flush(srv)
    assert (library / "square.png").read_bytes() == original
    assert (library / "Family/Bob/hike.jpg").exists()
    assert remote_parent(drive, "Bob") == [("Archive", True), ("Family", False)]


def test_archive_needs_drive(services: Services) -> None:
    with pytest.raises(ValueError, match="Connect Google Drive"):
        archiving.archive_items(services, [1], [])


def test_extract_then_archive_moves_the_zip_into_archive(srv: Services, drive: FakeDrive, library: Path) -> None:
    with zipfile.ZipFile(library / "pack.zip", "w") as zf:
        zf.writestr("pack/one.png", (library / "square.png").read_bytes())
    conn = srv.catalog.conn()
    lf_id = int(conn.execute("SELECT id FROM local_folder").fetchone()["id"])
    srv.indexer.scan(conn, lf_id)
    srv.indexer.run_until_idle()
    zip_id = row_id(srv, "media", "local", "pack.zip")

    job = batch_jobs.enqueue_extract(srv, [zip_id], media_only=True, archive=True, password=None)
    assert job["total"] == 2
    srv.work.drain()
    assert srv.batch_jobs is not None
    done = srv.batch_jobs.get(job["id"])
    assert done is not None
    assert done["status"] == "completed"
    assert done["result"] == {
        "extracted": [{"media_id": zip_id, "folder_name": "pack", "files": 1}],
        "failed": [],
        "archive_failed": [],
    }

    assert (library / "pack" / "one.png").is_file()
    assert not (library / "pack.zip").exists()
    flush(srv)
    assert remote_parent(drive, "pack.zip") == [("Archive", False)]
