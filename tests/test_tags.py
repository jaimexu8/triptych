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
    # Insert dummy media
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


def test_tag_groups_and_inheritance(catalog_conn: Connection) -> None:
    gid_people = tags.create_group(catalog_conn, "People", color="#ff0000")
    gid_family = tags.create_group(catalog_conn, "Family", parent_id=gid_people)
    tid_alice = tags.create_tag(catalog_conn, "Alice", group_id=gid_family)
    tid_bob = tags.create_tag(catalog_conn, "Bob", group_id=gid_family, color="#00ff00")

    alice_path = tags.get_tag_path(catalog_conn, tid_alice)
    assert alice_path == "People/Family/Alice"

    # Alice inherits color from People (via Family)
    alice_color = tags.effective_tag_color(catalog_conn, tid_alice)
    assert alice_color == "#ff0000"

    # Bob has custom color
    bob_color = tags.effective_tag_color(catalog_conn, tid_bob)
    assert bob_color == "#00ff00"


def test_exclusive_groups_replace_previous_tag(catalog_conn: Connection) -> None:
    gid_rating = tags.create_group(catalog_conn, "Rating", exclusive=True)
    tid_r1 = tags.create_tag(catalog_conn, "1", group_id=gid_rating)
    tid_r2 = tags.create_tag(catalog_conn, "2", group_id=gid_rating)

    # Assign Rating 1 to media 1
    tags.assign_tags(catalog_conn, [1], [tid_r1])
    mt = tags.get_media_tags(catalog_conn, 1)
    assert len(mt) == 1
    assert mt[0]["id"] == tid_r1

    # Assign Rating 2 to media 1 -> should replace Rating 1!
    tags.assign_tags(catalog_conn, [1], [tid_r2])
    mt2 = tags.get_media_tags(catalog_conn, 1)
    assert len(mt2) == 1
    assert mt2[0]["id"] == tid_r2


def test_implies_important_marks_media(catalog_conn: Connection) -> None:
    tid_fav = tags.create_tag(catalog_conn, "Portfolio", implies_important=True)
    tags.assign_tags(catalog_conn, [1], [tid_fav])

    row = catalog_conn.execute(
        "SELECT important, important_effective, important_reason FROM media WHERE id = 1"
    ).fetchone()
    assert row["important"] == 0
    assert row["important_effective"] == 1
    assert row["important_reason"] == "Important via tag Portfolio"

    # Direct importance takes precedence
    tags.set_media_important(catalog_conn, [1], True)
    row2 = catalog_conn.execute(
        "SELECT important, important_effective, important_reason FROM media WHERE id = 1"
    ).fetchone()
    assert row2["important"] == 1
    assert row2["important_effective"] == 1
    assert row2["important_reason"] == "Important directly"


def test_bulk_tagging_and_toggle(catalog_conn: Connection) -> None:
    tid = tags.create_tag(catalog_conn, "Nature")
    # Toggle on [1, 2] -> neither has it, so adds to both
    res1 = tags.toggle_tag(catalog_conn, [1, 2], tid)
    assert res1 is True
    assert len(tags.get_media_tags(catalog_conn, 1)) == 1
    assert len(tags.get_media_tags(catalog_conn, 2)) == 1

    # Toggle again -> both have it, so removes from both
    res2 = tags.toggle_tag(catalog_conn, [1, 2], tid)
    assert res2 is False
    assert len(tags.get_media_tags(catalog_conn, 1)) == 0
    assert len(tags.get_media_tags(catalog_conn, 2)) == 0


def test_merge_and_delete_tags(catalog_conn: Connection) -> None:
    t1 = tags.create_tag(catalog_conn, "Tag1")
    t2 = tags.create_tag(catalog_conn, "Tag2")
    tags.assign_tags(catalog_conn, [1], [t1])
    tags.assign_tags(catalog_conn, [2], [t2])

    # Merge Tag2 into Tag1
    tags.merge_tags(catalog_conn, t2, t1)
    assert len(tags.get_media_tags(catalog_conn, 1)) == 1
    assert len(tags.get_media_tags(catalog_conn, 2)) == 1
    assert tags.get_media_tags(catalog_conn, 2)[0]["id"] == t1

    # Delete Tag1
    affected = tags.delete_tag(catalog_conn, t1)
    assert affected == 2
    assert len(tags.get_media_tags(catalog_conn, 1)) == 0
