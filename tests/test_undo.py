from __future__ import annotations

from pathlib import Path

import pytest

from conftest import index_all, open_library
from triptych.library import actions, tags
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

    res = actions.rename_item(srv, mid, None, "redo_test.jpg")
    bid = res["batch_id"]
    new_rel = res["rel_path"]

    # Undo
    actions.undo_batch(srv, bid)
    assert (library / orig_rel).exists()
    assert not (library / new_rel).exists()

    # Redo
    actions.redo_batch(srv, bid)
    assert not (library / orig_rel).exists()
    assert (library / new_rel).exists()
    row = conn.execute("SELECT name FROM media WHERE id = ?", (mid,)).fetchone()
    assert row["name"] == "redo_test.jpg"
