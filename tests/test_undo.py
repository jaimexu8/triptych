from __future__ import annotations

import threading
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, index_all, open_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.library import actions, tags
from triptych.library.indexer import PathEvent
from triptych.session import AppState, Services


@pytest.fixture
def fixture_env(state: AppState, library: Path) -> tuple[AppState, Services, Path]:
    open_library(state, library)
    index_all(state)
    srv = state.services()
    return state, srv, library


def test_undo_rename_file(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    # Find first media item
    row = conn.execute("SELECT id, name, rel_path FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert row is not None
    mid = int(row["id"])
    orig_name = str(row["name"])
    orig_rel = str(row["rel_path"])

    assert (library / orig_rel).exists()

    # Rename
    res = actions.rename_item(srv, mid, None, "renamed_item.jpg")
    assert not (library / orig_rel).exists()
    assert (library / res["rel_path"]).exists()

    # Undo
    actions.undo_batch(srv, res["batch_id"])
    assert (library / orig_rel).exists()
    assert not (library / res["rel_path"]).exists()

    row_restored = conn.execute("SELECT name, rel_path FROM media WHERE id = ?", (mid,)).fetchone()
    assert row_restored["name"] == orig_name
    assert row_restored["rel_path"] == orig_rel


def test_undo_batch_rename(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    rows = conn.execute("SELECT id, name, rel_path FROM media WHERE status = 'ok' LIMIT 2").fetchall()
    assert len(rows) == 2
    mids = [int(r["id"]) for r in rows]
    orig_names = [str(r["name"]) for r in rows]
    orig_rels = [str(r["rel_path"]) for r in rows]

    results = actions.batch_rename(srv, mids, "batch_test_{n:02}")
    bid = results[0]["batch_id"]

    for res in results:
        assert (library / res["rel_path"]).exists()

    # Undo
    actions.undo_batch(srv, bid)
    for idx, mid in enumerate(mids):
        assert (library / orig_rels[idx]).exists()
        row_cur = conn.execute("SELECT name FROM media WHERE id = ?", (mid,)).fetchone()
        assert row_cur["name"] == orig_names[idx]


def test_undo_move(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    # Create target folder
    new_f = actions.create_folder(srv, None, "destination_folder")
    target_fid = int(new_f["folder_id"])

    m_row = conn.execute("SELECT id, rel_path, folder_id FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])
    orig_rel = str(m_row["rel_path"])
    orig_fid = m_row["folder_id"]

    # Move media
    move_res = actions.move_items(srv, [mid], [], target_folder_id=target_fid)
    assert not (library / orig_rel).exists()
    assert (library / "destination_folder" / Path(orig_rel).name).exists()

    # Undo
    actions.undo_batch(srv, move_res["batch_id"])
    assert (library / orig_rel).exists()
    assert not (library / "destination_folder" / Path(orig_rel).name).exists()
    m_restored = conn.execute("SELECT folder_id, rel_path FROM media WHERE id = ?", (mid,)).fetchone()
    assert m_restored["folder_id"] == orig_fid
    assert m_restored["rel_path"] == orig_rel


def test_undo_trash(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id, rel_path FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])
    orig_rel = str(m_row["rel_path"])

    # Trash media
    trash_res = actions.trash_items(srv, [mid], [])
    assert not (library / orig_rel).exists()
    assert conn.execute("SELECT status FROM media WHERE id = ?", (mid,)).fetchone()[0] == "missing"

    # Undo
    actions.undo_batch(srv, trash_res["batch_id"])
    assert (library / orig_rel).exists()
    assert conn.execute("SELECT status FROM media WHERE id = ?", (mid,)).fetchone()[0] == "ok"


def test_undo_new_folder(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    res = actions.create_folder(srv, None, "custom_subfolder")
    fid = int(res["folder_id"])
    assert (library / "custom_subfolder").is_dir()

    actions.undo_batch(srv, res["batch_id"])
    assert not (library / "custom_subfolder").exists()
    assert conn.execute("SELECT count(*) FROM folder WHERE id = ?", (fid,)).fetchone()[0] == 0


def test_undo_tags_and_importance(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, _ = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])

    # Tag action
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
    tags.assign_tags(conn, [mid], [tid], srv.folder_stores)
    assert len(tags.get_media_tags(conn, mid)) == 1

    # Undo
    actions.undo_batch(srv, bid)
    assert len(tags.get_media_tags(conn, mid)) == 0

    # Importance action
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
    tags.set_media_important(conn, [mid], True, srv.folder_stores)
    assert conn.execute("SELECT important FROM media WHERE id = ?", (mid,)).fetchone()[0] == 1

    # Undo
    actions.undo_batch(srv, bid2)
    assert conn.execute("SELECT important FROM media WHERE id = ?", (mid,)).fetchone()[0] == 0


def test_redo_action(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()

    m_row = conn.execute("SELECT id, rel_path, name FROM media WHERE status = 'ok' LIMIT 1").fetchone()
    assert m_row is not None
    mid = int(m_row["id"])
    orig_rel = str(m_row["rel_path"])

    res = actions.rename_item(srv, mid, None, "redo_test")
    bid = res["batch_id"]
    new_rel = res["rel_path"]
    renamed = res["name"]

    # Undo
    actions.undo_batch(srv, bid)
    assert (library / orig_rel).exists()
    assert not (library / new_rel).exists()

    # Redo
    actions.redo_batch(srv, bid)
    assert not (library / orig_rel).exists()
    assert (library / new_rel).exists()
    row = conn.execute("SELECT name FROM media WHERE id = ?", (mid,)).fetchone()
    assert row["name"] == renamed


def snapshot(srv: Services, library: Path) -> dict[str, object]:
    conn = srv.catalog.conn()
    folders = conn.execute(
        "SELECT id, parent_id, local_folder_id, rel_path, name, important FROM folder ORDER BY id"
    ).fetchall()
    media = conn.execute(
        """
        SELECT id, folder_id, local_folder_id, rel_path, name, status, important, important_effective
        FROM media ORDER BY id
        """
    ).fetchall()
    media_tags = conn.execute("SELECT media_id, tag_id FROM media_tag ORDER BY media_id, tag_id").fetchall()
    store_tags: list[tuple[object, ...]] = []
    for lf_id, store in sorted(srv.folder_stores.items()):
        s_conn = store.connect()
        try:
            rows = s_conn.execute("SELECT rel_path, tag_id FROM file_tag ORDER BY rel_path, tag_id").fetchall()
            store_tags.extend((lf_id, r["rel_path"], int(r["tag_id"])) for r in rows)
        finally:
            s_conn.close()
    files = sorted(
        str(p.relative_to(library)) for p in library.rglob("*") if ".triptych" not in p.relative_to(library).parts
    )
    return {
        "folders": [tuple(r) for r in folders],
        "media": [tuple(r) for r in media],
        "media_tags": [tuple(r) for r in media_tags],
        "store_tags": store_tags,
        "files": files,
    }


def folder_id(srv: Services, rel_path: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM folder WHERE rel_path = ?", (rel_path,)).fetchone()
    assert row is not None, rel_path
    return int(row["id"])


def media_id(srv: Services, rel_path: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE rel_path = ?", (rel_path,)).fetchone()
    assert row is not None, rel_path
    return int(row["id"])


def test_undo_folder_rename_restores_its_subtree(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    start = snapshot(srv, library)

    res = actions.rename_item(srv, None, folder_id(srv, "Family"), "Kin")
    assert (library / "Kin/Alice/garden.jpg").exists()
    assert (
        srv.catalog.conn().execute("SELECT count(*) FROM media WHERE rel_path = 'Kin/Alice/garden.jpg'").fetchone()[0]
        == 1
    )

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv, library) == start


def test_undo_folder_move_restores_its_subtree(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    start = snapshot(srv, library)

    res = actions.move_items(srv, [], [folder_id(srv, "Family/Alice")], folder_id(srv, "Paris"))
    assert (library / "Paris/Alice/garden.jpg").exists()

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv, library) == start


def test_trashed_folder_hides_its_media_and_undo_restores_it(
    fixture_env: tuple[AppState, Services, Path],
) -> None:
    _, srv, library = fixture_env
    conn = srv.catalog.conn()
    start = snapshot(srv, library)

    res = actions.trash_items(srv, [], [folder_id(srv, "Family")])
    assert not (library / "Family").exists()
    visible = conn.execute("SELECT count(*) FROM media WHERE rel_path LIKE 'Family/%' AND status = 'ok'").fetchone()[0]
    assert visible == 0

    actions.undo_batch(srv, res["batch_id"])
    assert snapshot(srv, library) == start


def test_redo_recreates_an_undone_folder(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    res = actions.create_folder(srv, None, "Fresh")
    after = snapshot(srv, library)

    actions.undo_batch(srv, res["batch_id"])
    assert not (library / "Fresh").exists()

    actions.redo_batch(srv, res["batch_id"])
    assert snapshot(srv, library) == after


def test_a_new_action_clears_the_redo_stack(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    first = actions.rename_item(srv, media_id(srv, "square.png"), None, "first.png")
    actions.undo_last(srv)
    actions.rename_item(srv, media_id(srv, "broken.jpg"), None, "second.jpg")
    actions.undo_last(srv)

    redone = actions.redo_last(srv)
    assert redone["batch_id"] != first["batch_id"]
    assert (library / "second.jpg").exists()
    assert not (library / "first.png").exists()
    assert actions.redo_last(srv)["batch_id"] is None


def test_undo_skips_files_changed_elsewhere(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    ids = [media_id(srv, "Paris/eiffel.png"), media_id(srv, "Paris/cafe.gif")]
    res = actions.move_items(srv, ids, [], folder_id(srv, "Trips"))
    (library / "Trips/cafe.gif").unlink()

    result = actions.undo_batch(srv, res["batch_id"])
    assert (library / "Paris/eiffel.png").exists()
    assert result["restored"] == 1
    assert [s["name"] for s in result["skipped"]] == ["cafe.gif"]
    assert result["skipped"][0]["reason"]


@pytest.fixture
def api(config: Config, state: AppState, library: Path) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        added = c.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE})
        assert added.status_code == 201, added.text
        index_all(state)
        yield c


def test_tagging_through_the_api_is_undoable(api: TestClient, state: AppState, library: Path) -> None:
    srv = state.services()
    mids = [media_id(srv, "Paris/eiffel.png"), media_id(srv, "Paris/cafe.gif")]
    tag = api.post("/api/tags", json={"name": "Keep"}).json()["id"]
    start = snapshot(srv, library)

    tagged = api.post("/api/tags/bulk", json={"media_ids": mids, "tag_id": tag}).json()
    assert tagged["batch_id"]
    assert snapshot(srv, library) != start

    undone = api.post("/api/actions/undo").json()
    assert undone["batch_id"] == tagged["batch_id"]
    assert undone["description"]
    assert snapshot(srv, library) == start


def test_importance_through_the_api_is_undoable(api: TestClient, state: AppState, library: Path) -> None:
    srv = state.services()
    mid = media_id(srv, "Paris/eiffel.png")
    fid = folder_id(srv, "Family")
    start = snapshot(srv, library)

    api.post("/api/media/important/bulk", json={"media_ids": [mid], "important": True})
    api.post("/api/folders/important", json={"folder_ids": [fid], "important": True})
    assert snapshot(srv, library) != start

    api.post("/api/actions/undo")
    api.post("/api/actions/undo")
    assert snapshot(srv, library) == start


def test_undo_with_a_batch_id_undoes_that_batch(api: TestClient, state: AppState, library: Path) -> None:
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
    assert (library / "square.png").exists()
    assert not (library / "broken.jpg").exists()


def test_undo_with_nothing_to_undo_says_so(api: TestClient) -> None:
    body = api.post("/api/actions/undo").json()
    assert body["batch_id"] is None
    assert api.post("/api/actions/redo").json()["batch_id"] is None


def test_watcher_echo_of_folder_rename_and_undo_keeps_ids(fixture_env: tuple[AppState, Services, Path]) -> None:
    state, srv, library = fixture_env
    lf_id = next(iter(srv.roots))
    fid = folder_id(srv, "Family")
    start = snapshot(srv, library)

    res = actions.rename_item(srv, None, fid, "Kin")
    srv.indexer.post(PathEvent(lf_id, "moved", "Family", True, "Kin"))
    index_all(state)
    assert folder_id(srv, "Kin") == fid

    actions.undo_batch(srv, res["batch_id"])
    srv.indexer.post(PathEvent(lf_id, "moved", "Kin", True, "Family"))
    index_all(state)
    assert snapshot(srv, library) == start


def test_trashed_media_survive_the_indexer_and_keep_tags_on_undo(
    fixture_env: tuple[AppState, Services, Path],
) -> None:
    state, srv, library = fixture_env
    lf_id = next(iter(srv.roots))
    mid = media_id(srv, "Paris/eiffel.png")
    tag = tags.create_tag(srv.catalog.conn(), "Keep")
    actions.change_tags(srv, [mid], tag, "assign")
    fid = folder_id(srv, "Family")
    start = snapshot(srv, library)

    single = actions.trash_items(srv, [mid], [])
    whole = actions.trash_items(srv, [], [fid])
    srv.indexer.post(PathEvent(lf_id, "deleted", "Paris/eiffel.png", False))
    srv.indexer.post(PathEvent(lf_id, "deleted", "Family", True))
    index_all(state)

    actions.undo_batch(srv, whole["batch_id"])
    actions.undo_batch(srv, single["batch_id"])
    srv.indexer.post(PathEvent(lf_id, "created", "Paris/eiffel.png", False))
    srv.indexer.post(PathEvent(lf_id, "created", "Family", True))
    index_all(state)
    assert snapshot(srv, library) == start


def test_concurrent_undos_each_undo_a_different_step(fixture_env: tuple[AppState, Services, Path]) -> None:
    _, srv, library = fixture_env
    start = snapshot(srv, library)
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
    assert snapshot(srv, library) == start
