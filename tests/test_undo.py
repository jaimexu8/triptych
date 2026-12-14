from __future__ import annotations

import threading
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all, open_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.library import actions, tags
from triptych.session import AppState, Services


@pytest.fixture
def fixture_env(state: AppState, library: Path) -> tuple[AppState, Services]:
    open_library(state, library)
    index_all(state)
    srv = state.services()
    return state, srv


def _has_media(srv: Services, rel: str) -> bool:
    row = (
        srv.catalog.conn().execute("SELECT 1 FROM media WHERE rel_path = ? AND status != 'missing'", (rel,)).fetchone()
    )
    return row is not None


def _has_folder(srv: Services, rel: str) -> bool:
    return srv.catalog.conn().execute("SELECT 1 FROM folder WHERE rel_path = ?", (rel,)).fetchone() is not None


def test_undo_rename_file(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    row = conn.execute("SELECT id, name, rel_path FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert row is not None
    mid = int(row["id"])
    orig_name = str(row["name"])
    orig_rel = str(row["rel_path"])

    res = actions.rename_item(srv, mid, None, "renamed_item.jpg")
    assert not _has_media(srv, orig_rel)
    assert _has_media(srv, res["rel_path"])

    actions.undo_batch(srv, res["batch_id"])
    assert _has_media(srv, orig_rel)
    assert not _has_media(srv, res["rel_path"])

    row_restored = conn.execute("SELECT name, rel_path FROM media WHERE id = ?", (mid,)).fetchone()
    assert row_restored["name"] == orig_name
    assert row_restored["rel_path"] == orig_rel


def test_undo_batch_rename(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    rows = conn.execute("SELECT id, name, rel_path FROM media WHERE status = 'ok' LIMIT 2").fetchall()
    assert len(rows) == 2
    mids = [int(r["id"]) for r in rows]
    orig_names = [str(r["name"]) for r in rows]
    orig_rels = [str(r["rel_path"]) for r in rows]

    results = actions.batch_rename(srv, mids, "batch_test_{n:02}")
    bid = results[0]["batch_id"]

    for res in results:
        assert _has_media(srv, res["rel_path"])

    actions.undo_batch(srv, bid)
    for idx, mid in enumerate(mids):
        assert _has_media(srv, orig_rels[idx])
        row_cur = conn.execute("SELECT name FROM media WHERE id = ?", (mid,)).fetchone()
        assert row_cur["name"] == orig_names[idx]


def test_undo_move(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    new_f = actions.create_folder(srv, None, "destination_folder")
    target_fid = int(new_f["folder_id"])

    m_row = conn.execute("SELECT id, rel_path, folder_id FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])
    orig_rel = str(m_row["rel_path"])
    orig_fid = m_row["folder_id"]

    move_res = actions.move_items(srv, [mid], [], target_folder_id=target_fid)
    assert not _has_media(srv, orig_rel)
    assert _has_media(srv, f"destination_folder/{Path(orig_rel).name}")

    actions.undo_batch(srv, move_res["batch_id"])
    assert _has_media(srv, orig_rel)
    assert not _has_media(srv, f"destination_folder/{Path(orig_rel).name}")
    m_restored = conn.execute("SELECT folder_id, rel_path FROM media WHERE id = ?", (mid,)).fetchone()
    assert m_restored["folder_id"] == orig_fid
    assert m_restored["rel_path"] == orig_rel


def test_undo_trash(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id, rel_path FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])

    trash_res = actions.trash_items(srv, [mid], [])
    assert conn.execute("SELECT status FROM media WHERE id = ?", (mid,)).fetchone()[0] == "missing"

    actions.undo_batch(srv, trash_res["batch_id"])
    assert conn.execute("SELECT status FROM media WHERE id = ?", (mid,)).fetchone()[0] == "ok"


def test_undo_new_folder(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    res = actions.create_folder(srv, None, "custom_subfolder")
    fid = int(res["folder_id"])
    assert _has_folder(srv, "custom_subfolder")

    actions.undo_batch(srv, res["batch_id"])
    assert not _has_folder(srv, "custom_subfolder")
    assert conn.execute("SELECT count(*) FROM folder WHERE id = ?", (fid,)).fetchone()[0] == 0


def test_undo_tags_and_importance(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])

    tid = tags.create_tag(conn, "HolidayTag")
    bid = actions.generate_batch_id()
    actions.log_action(
        conn,
        bid,
        "tag",
        mid,
        None,
        before={"media_id": mid, "tag_ids": []},
        after={"media_id": mid, "tag_ids": [tid]},
    )
    tags.assign_tags(conn, [mid], [tid])
    assert len(tags.get_media_tags(conn, mid)) == 1

    actions.undo_batch(srv, bid)
    assert len(tags.get_media_tags(conn, mid)) == 0

    bid2 = actions.generate_batch_id()
    actions.log_action(
        conn,
        bid2,
        "important",
        mid,
        None,
        before={"media_id": mid, "important": False},
        after={"media_id": mid, "important": True},
    )
    tags.set_media_important(conn, [mid], True)
    assert conn.execute("SELECT important FROM media WHERE id = ?", (mid,)).fetchone()[0] == 1

    actions.undo_batch(srv, bid2)
    assert conn.execute("SELECT important FROM media WHERE id = ?", (mid,)).fetchone()[0] == 0


def test_redo_action(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id, rel_path, name FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])
    orig_rel = str(m_row["rel_path"])

    res = actions.rename_item(srv, mid, None, "redo_test")
    bid = res["batch_id"]
    new_rel = res["rel_path"]
    renamed = res["name"]

    actions.undo_batch(srv, bid)
    assert _has_media(srv, orig_rel)
    assert not _has_media(srv, new_rel)

    actions.redo_batch(srv, bid)
    assert not _has_media(srv, orig_rel)
    assert _has_media(srv, new_rel)
    row = conn.execute("SELECT name FROM media WHERE id = ?", (mid,)).fetchone()
    assert row["name"] == renamed


def snapshot(srv: Services) -> dict[str, object]:
    conn = srv.catalog.conn()
    folders = conn.execute("SELECT id, parent_id, rel_path, name, important FROM folder ORDER BY id").fetchall()
    media = conn.execute(
        """
        SELECT id, folder_id, rel_path, name, status, important, important_effective
        FROM media ORDER BY id
        """
    ).fetchall()
    media_tags = conn.execute("SELECT media_id, tag_id FROM media_tag ORDER BY media_id, tag_id").fetchall()
    return {
        "folders": [tuple(r) for r in folders],
        "media": [tuple(r) for r in media],
        "media_tags": [tuple(r) for r in media_tags],
    }


def folder_id(srv: Services, rel_path: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM folder WHERE rel_path = ?", (rel_path,)).fetchone()
    assert row is not None, rel_path
    return int(row["id"])


def media_id(srv: Services, rel_path: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE rel_path = ?", (rel_path,)).fetchone()
    assert row is not None, rel_path
    return int(row["id"])


def test_undo_folder_rename_restores_its_subtree(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    start = snapshot(srv)

    res = actions.rename_item(srv, None, folder_id(srv, "Family"), "Kin")
    assert _has_media(srv, "Kin/Alice/garden.jpg")

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv) == start


def test_undo_folder_move_restores_its_subtree(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    start = snapshot(srv)

    res = actions.move_items(srv, [], [folder_id(srv, "Family/Alice")], folder_id(srv, "Paris"))
    assert _has_media(srv, "Paris/Alice/garden.jpg")

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv) == start


def test_trashed_folder_hides_its_media_and_undo_restores_it(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    conn = srv.catalog.conn()
    start = snapshot(srv)

    res = actions.trash_items(srv, [], [folder_id(srv, "Family")])
    assert not _has_folder(srv, "Family")
    visible = conn.execute("SELECT count(*) FROM media WHERE rel_path LIKE 'Family/%' AND status = 'ok'").fetchone()[0]
    assert visible == 0

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv) == start


def test_redo_recreates_an_undone_folder(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    res = actions.create_folder(srv, None, "Fresh")
    after = snapshot(srv)

    actions.undo_batch(srv, res["batch_id"])
    assert not _has_folder(srv, "Fresh")

    actions.redo_batch(srv, res["batch_id"])
    assert snapshot(srv) == after


def test_a_new_action_clears_the_redo_stack(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    first = actions.rename_item(srv, media_id(srv, "square.png"), None, "first.png")
    actions.undo_last(srv)
    actions.rename_item(srv, media_id(srv, "broken.jpg"), None, "second.jpg")
    actions.undo_last(srv)

    redone = actions.redo_last(srv)
    assert redone["batch_id"] != first["batch_id"]
    assert _has_media(srv, "second.jpg")
    assert not _has_media(srv, "first.png")
    assert actions.redo_last(srv)["batch_id"] is None


def test_undo_skips_files_changed_elsewhere(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    paris = folder_id(srv, "Paris")
    ids = [media_id(srv, "Paris/eiffel.png"), media_id(srv, "Paris/cafe.gif")]
    res = actions.move_items(srv, ids, [], folder_id(srv, "Trips"))
    actions.move_items(srv, [media_id(srv, "square.png")], [], paris)
    actions.rename_item(srv, media_id(srv, "Paris/square.png"), None, "eiffel.png")

    result = actions.undo_batch(srv, res["batch_id"])
    assert _has_media(srv, "Paris/cafe.gif")
    assert result["restored"] == 1
    assert [s["name"] for s in result["skipped"]] == ["eiffel.png"]
    assert result["skipped"][0]["reason"]


@pytest.fixture
def state(config: Config, clock: FakeClock, library: Path) -> Generator[AppState]:
    fake = FakeDrive()
    fake.seed(library)
    app_state = AppState(config, clock=clock, start_background=False, drive=fake)
    yield app_state
    app_state.lock()


@pytest.fixture
def api(config: Config, state: AppState) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(state)
        yield c


def test_tagging_through_the_api_is_undoable(api: TestClient, state: AppState) -> None:
    srv = state.services()
    mids = [media_id(srv, "Paris/eiffel.png"), media_id(srv, "Paris/cafe.gif")]
    tag = api.post("/api/tags", json={"name": "Keep"}).json()["id"]
    start = snapshot(srv)

    tagged = api.post("/api/tags/bulk", json={"media_ids": mids, "tag_id": tag}).json()
    assert tagged["batch_id"]
    assert snapshot(srv) != start

    undone = api.post("/api/actions/undo").json()
    assert undone["batch_id"] == tagged["batch_id"]
    assert undone["description"]
    assert snapshot(srv) == start


def test_importance_through_the_api_is_undoable(api: TestClient, state: AppState) -> None:
    srv = state.services()
    mid = media_id(srv, "Paris/eiffel.png")
    fid = folder_id(srv, "Family")
    start = snapshot(srv)

    api.post("/api/media/important/bulk", json={"media_ids": [mid], "important": True})
    api.post("/api/folders/important", json={"folder_ids": [fid], "important": True})
    assert snapshot(srv) != start

    api.post("/api/actions/undo")
    api.post("/api/actions/undo")
    assert snapshot(srv) == start


def test_undo_with_a_batch_id_undoes_that_batch(api: TestClient, state: AppState) -> None:
    srv = state.services()
    moved = api.post(
        "/api/actions/move",
        json={"media_ids": [media_id(srv, "square.png")], "target_folder_id": folder_id(srv, "Paris")},
    ).json()
    assert moved["moved_count"] == 1
    trashed = api.post("/api/actions/trash", json={"media_ids": [media_id(srv, "broken.jpg")]}).json()
    assert trashed["trashed_count"] == 1

    undone = api.post("/api/actions/undo", json={"batch_id": moved["batch_id"]}).json()
    assert undone["batch_id"] == moved["batch_id"]
    assert _has_media(srv, "square.png")
    assert not _has_media(srv, "broken.jpg")


def test_undo_with_nothing_to_undo_says_so(api: TestClient) -> None:
    body = api.post("/api/actions/undo").json()
    assert body["batch_id"] is None
    assert api.post("/api/actions/redo").json()["batch_id"] is None


def test_concurrent_undos_each_undo_a_different_step(fixture_env: tuple[AppState, Services]) -> None:
    _, srv = fixture_env
    start = snapshot(srv)
    for name in ("square.png", "broken.jpg", "wide_panorama.jpg"):
        actions.rename_item(srv, media_id(srv, name), None, f"renamed_{name}")

    barrier = threading.Barrier(3)

    def undo_one() -> None:
        barrier.wait()
        actions.undo_last(srv)

    threads = [threading.Thread(target=undo_one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert snapshot(srv) == start
