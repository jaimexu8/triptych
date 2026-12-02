from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.drive.props import decode_tags
from triptych.library import actions, browse, tags
from triptych.library.search_compiler import compile_query
from triptych.session import AppState, Services


@pytest.fixture
def indexed(services: Services) -> Services:
    services.indexer.run_until_idle()
    return services


def _folder(srv: Services, source: str, rel: str) -> int:
    row = (
        srv.catalog.conn().execute("SELECT id FROM folder WHERE source = ? AND rel_path = ?", (source, rel)).fetchone()
    )
    assert row is not None, rel
    return int(row["id"])


def _tag_ids(srv: Services, folder_id: int) -> list[int]:
    return tags.folder_tag_ids(srv.catalog.conn(), [folder_id])[folder_id]


def _search(srv: Services, query: str) -> set[str]:
    conn = srv.catalog.conn()
    where, params = compile_query(query, conn)
    return {str(r[0]) for r in conn.execute(f"SELECT m.rel_path FROM media m WHERE {where}", params)}


def test_tagging_a_local_folder_toggles_logs_and_undoes(indexed: Services) -> None:
    services = indexed
    conn = services.catalog.conn()
    tid = tags.create_tag(conn, "trip")
    trips = _folder(services, "local", "Trips")

    first = actions.change_tags(services, [], tid, "toggle", folder_ids=[trips])
    assert first["assigned"] is True
    assert _tag_ids(services, trips) == [tid]
    assert "Trips/2023/beach_1.jpg" in _search(services, "tag:trip")
    assert tags.selection_state(conn, [], [trips]) == ([tid], [])

    actions.undo_batch(services, first["batch_id"])
    assert _tag_ids(services, trips) == []

    actions.redo_batch(services, first["batch_id"])
    assert _tag_ids(services, trips) == [tid]

    second = actions.change_tags(services, [], tid, "toggle", folder_ids=[trips])
    assert second["assigned"] is False
    assert _tag_ids(services, trips) == []


def test_mixed_selection_toggles_files_and_folders_together(indexed: Services) -> None:
    services = indexed
    conn = services.catalog.conn()
    tid = tags.create_tag(conn, "keep")
    alice = _folder(services, "local", "Family/Alice")
    media = int(conn.execute("SELECT id FROM media WHERE rel_path = 'Family/Bob/graduation.png'").fetchone()["id"])

    actions.change_tags(services, [media], tid, "assign")
    assert tags.selection_state(conn, [media], [alice]) == ([], [tid])

    res = actions.change_tags(services, [media], tid, "toggle", folder_ids=[alice])
    assert res["assigned"] is True
    assert tags.selection_state(conn, [media], [alice]) == ([tid], [])


def test_exclusive_groups_apply_to_folders(indexed: Services) -> None:
    services = indexed
    conn = services.catalog.conn()
    group = tags.create_group(conn, "Rating", exclusive=True)
    good = tags.create_tag(conn, "good", group_id=group)
    bad = tags.create_tag(conn, "bad", group_id=group)
    trips = _folder(services, "local", "Trips")

    actions.change_tags(services, [], good, "assign", folder_ids=[trips])
    actions.change_tags(services, [], bad, "assign", folder_ids=[trips])

    assert _tag_ids(services, trips) == [bad]


def test_folder_tags_survive_trash_and_restore(indexed: Services) -> None:
    services = indexed
    conn = services.catalog.conn()
    tid = tags.create_tag(conn, "trip")
    trips = _folder(services, "local", "Trips/2024")
    actions.change_tags(services, [], tid, "assign", folder_ids=[trips])

    trashed = actions.trash_items(services, [], [trips])
    assert conn.execute("SELECT count(*) FROM folder_tag").fetchone()[0] == 0

    actions.undo_batch(services, trashed["batch_id"])
    assert _tag_ids(services, trips) == [tid]


def test_browse_reports_folder_tag_counts(indexed: Services) -> None:
    services = indexed
    conn = services.catalog.conn()
    tid = tags.create_tag(conn, "trip")
    trips = _folder(services, "local", "Trips")
    actions.change_tags(services, [], tid, "assign", folder_ids=[trips])
    root = int(conn.execute("SELECT id FROM folder WHERE parent_id IS NULL AND source = 'local'").fetchone()["id"])

    items = browse.page(conn, browse.BrowseQuery(view="folder", folder_id=root), 0, 50)

    counts = {i["name"]: i["tag_count"] for i in items if i["kind"] == "folder"}
    assert counts["Trips"] == 1
    assert counts["Family"] == 0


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


def _flush(srv: Services) -> None:
    assert srv.drive_outbox is not None and srv.drive_sync is not None
    srv.drive_outbox.flush()
    srv.drive_sync.run_once()


def test_drive_folder_tags_are_stored_on_drive_and_read_back(srv: Services, drive: FakeDrive) -> None:
    conn = srv.catalog.conn()
    tid = tags.create_tag(conn, "trip")
    _flush(srv)
    uid = str(conn.execute("SELECT uid FROM tag WHERE id = ?", (tid,)).fetchone()["uid"])
    trips = _folder(srv, "drive", "Trips")

    actions.change_tags(srv, [], tid, "assign", folder_ids=[trips])
    _flush(srv)

    remote = next(f for f in drive.list_all() if f.name == "Trips" and f.is_folder)
    assert decode_tags(remote.app_properties) == {uid}

    conn.execute("DELETE FROM folder_tag")
    drive.set_properties(remote.id, {"t0": None})
    drive.set_properties(remote.id, {"t0": uid})
    _flush(srv)
    assert _tag_ids(srv, trips) == [tid]


def test_bulk_tag_api_accepts_folders(config: Config, clock: FakeClock, library: Path) -> None:
    state = AppState(config, clock=clock, start_background=False)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        assert c.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE}).status_code == 201
        srv = state.services()
        srv.indexer.run_until_idle()
        tid = c.post("/api/tags", json={"name": "trip"}).json()["id"]
        trips = _folder(srv, "local", "Trips")

        res = c.post("/api/tags/bulk", json={"media_ids": [], "folder_ids": [trips], "tag_id": tid})
        assert res.status_code == 200
        assert res.json()["action"] == "assigned"
        state_res = c.post("/api/tags/state", json={"media_ids": [], "folder_ids": [trips]})
        assert state_res.json() == {"all": [tid], "some": []}
        info = c.get(f"/api/folders/{trips}").json()
        assert [t["name"] for t in info["tags"]] == ["trip"]
