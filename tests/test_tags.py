from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from triptych.catalog.db import Connection, connect
from triptych.catalog.migrations import migrate
from triptych.library import tags
from triptych.vault import SecretKey


@pytest.fixture
def catalog_conn(tmp_path: Path) -> Generator[Connection]:
    key = SecretKey.generate()
    db_path = tmp_path / "catalog.db"
    conn = connect(db_path, key)
    migrate(conn, key, tmp_path / "backups")
    with conn:
        conn.execute(
            """
            INSERT INTO media (id, source, rel_path, name, name_key, type, ext, size_bytes, mtime)
            VALUES (1, 'local', 'test.jpg', 'test.jpg', 'test.jpg', 'image', 'jpg', 1000, 1000)
            """
        )
        conn.execute(
            """
            INSERT INTO media (id, source, rel_path, name, name_key, type, ext, size_bytes, mtime)
            VALUES (2, 'local', 'video.mp4', 'video.mp4', 'video.mp4', 'video', 'mp4', 5000, 2000)
            """
        )
    yield conn
    conn.close()
    key.wipe()


def test_nested_tags_and_inheritance(catalog_conn: Connection) -> None:
    tid_people = tags.create_tag(catalog_conn, "People", color="#ff0000")
    tid_family = tags.create_tag(catalog_conn, "Family", parent_id=tid_people)
    tid_alice = tags.create_tag(catalog_conn, "Alice", parent_id=tid_family)
    tid_bob = tags.create_tag(catalog_conn, "Bob", parent_id=tid_family, color="#00ff00")

    assert tags.get_tag_path(catalog_conn, tid_alice) == "People/Family/Alice"
    assert tags.effective_tag_color(catalog_conn, tid_alice) == "#ff0000"
    assert tags.effective_tag_color(catalog_conn, tid_bob) == "#00ff00"


def test_global_names_are_unique(catalog_conn: Connection) -> None:
    tags.create_tag(catalog_conn, "Alice")
    with pytest.raises(ValueError, match="already exists"):
        tags.create_tag(catalog_conn, "alice")
    parent = tags.create_tag(catalog_conn, "People")
    with pytest.raises(ValueError, match="already exists"):
        tags.create_tag(catalog_conn, "Alice", parent_id=parent)


def test_exclusive_parent_replaces_sibling(catalog_conn: Connection) -> None:
    tid_rating = tags.create_tag(catalog_conn, "Rating", exclusive=True)
    tid_r1 = tags.create_tag(catalog_conn, "1", parent_id=tid_rating)
    tid_r2 = tags.create_tag(catalog_conn, "2", parent_id=tid_rating)

    tags.assign_tags(catalog_conn, [1], [tid_r1])
    mt = tags.get_media_tags(catalog_conn, 1)
    assert len(mt) == 1
    assert mt[0]["id"] == tid_r1

    tags.assign_tags(catalog_conn, [1], [tid_r2])
    mt2 = tags.get_media_tags(catalog_conn, 1)
    assert len(mt2) == 1
    assert mt2[0]["id"] == tid_r2


def test_implies_important_walks_ancestors(catalog_conn: Connection) -> None:
    parent = tags.create_tag(catalog_conn, "Portfolio", implies_important=True)
    child = tags.create_tag(catalog_conn, "Print", parent_id=parent)
    tags.assign_tags(catalog_conn, [1], [child])

    row = catalog_conn.execute(
        "SELECT important, important_effective, important_reason FROM media WHERE id = 1"
    ).fetchone()
    assert row["important"] == 0
    assert row["important_effective"] == 1
    assert row["important_reason"] == "Favorite via tag Print"

    tags.set_media_important(catalog_conn, [1], True)
    row2 = catalog_conn.execute(
        "SELECT important, important_effective, important_reason FROM media WHERE id = 1"
    ).fetchone()
    assert row2["important"] == 1
    assert row2["important_effective"] == 1
    assert row2["important_reason"] == "Favorite directly"


def test_bulk_tagging_and_toggle(catalog_conn: Connection) -> None:
    tid = tags.create_tag(catalog_conn, "Nature")
    res1 = tags.toggle_tag(catalog_conn, [1, 2], tid)
    assert res1 is True
    assert len(tags.get_media_tags(catalog_conn, 1)) == 1
    assert len(tags.get_media_tags(catalog_conn, 2)) == 1

    res2 = tags.toggle_tag(catalog_conn, [1, 2], tid)
    assert res2 is False
    assert len(tags.get_media_tags(catalog_conn, 1)) == 0
    assert len(tags.get_media_tags(catalog_conn, 2)) == 0


def test_merge_and_delete_tags(catalog_conn: Connection) -> None:
    t1 = tags.create_tag(catalog_conn, "Tag1")
    t2 = tags.create_tag(catalog_conn, "Tag2")
    tags.assign_tags(catalog_conn, [1], [t1])
    tags.assign_tags(catalog_conn, [2], [t2])

    tags.merge_tags(catalog_conn, t2, t1)
    assert len(tags.get_media_tags(catalog_conn, 1)) == 1
    assert len(tags.get_media_tags(catalog_conn, 2)) == 1
    assert tags.get_media_tags(catalog_conn, 2)[0]["id"] == t1

    affected = tags.delete_tag(catalog_conn, t1)
    assert affected == 2
    assert len(tags.get_media_tags(catalog_conn, 1)) == 0


def test_delete_reparents_children(catalog_conn: Connection) -> None:
    root = tags.create_tag(catalog_conn, "Root")
    mid = tags.create_tag(catalog_conn, "Mid", parent_id=root)
    leaf = tags.create_tag(catalog_conn, "Leaf", parent_id=mid)
    tags.delete_tag(catalog_conn, mid, mode="reparent_children")
    row = catalog_conn.execute("SELECT parent_id FROM tag WHERE id = ?", (leaf,)).fetchone()
    assert row["parent_id"] == root


def test_update_tag_rename_reparent_and_importance(catalog_conn: Connection) -> None:
    parent = tags.create_tag(catalog_conn, "Portfolio", implies_important=True)
    other = tags.create_tag(catalog_conn, "Other")
    child = tags.create_tag(catalog_conn, "Print")
    tags.assign_tags(catalog_conn, [1], [child])

    row = catalog_conn.execute("SELECT important_effective, important_reason FROM media WHERE id = 1").fetchone()
    assert row["important_effective"] == 0

    tags.update_tag(catalog_conn, child, name="FinalPrint", parent_id=parent, color="#df3c85", exclusive=True)
    row = catalog_conn.execute("SELECT important_effective, important_reason FROM media WHERE id = 1").fetchone()
    assert row["important_effective"] == 1
    assert row["important_reason"] == "Favorite via tag FinalPrint"
    assert tags.get_tag_path(catalog_conn, child) == "Portfolio/FinalPrint"
    assert tags.effective_tag_color(catalog_conn, child) == "#df3c85"

    tags.update_tag(catalog_conn, child, color="")
    assert tags.effective_tag_color(catalog_conn, child) is None

    tags.update_tag(catalog_conn, child, parent_id=other)
    row = catalog_conn.execute("SELECT important_effective, important_reason FROM media WHERE id = 1").fetchone()
    assert row["important_effective"] == 0
    assert row["important_reason"] is None

    tags.update_tag(catalog_conn, child, parent_id=0)
    assert tags.get_tag_path(catalog_conn, child) == "FinalPrint"
