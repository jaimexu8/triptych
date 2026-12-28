from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from triptych.catalog.db import Connection, connect
from triptych.catalog.migrations import migrate
from triptych.library.search_compiler import compile_query
from triptych.vault import SecretKey


@pytest.fixture
def catalog_conn(tmp_path: Path) -> Generator[Connection]:
    key = SecretKey.generate()
    db_path = tmp_path / "catalog.db"
    conn = connect(db_path, key)
    migrate(conn, key, tmp_path / "backups")
    with conn:
        # People -> Family -> Alice ; Rating(exclusive) -> 1
        conn.execute(
            "INSERT INTO tag (id, parent_id, name, color, exclusive) VALUES "
            "(10, NULL, 'People', '#ff0000', 0), "
            "(11, 10, 'Family', '#ff00ff', 0), "
            "(1, 11, 'Alice', NULL, 0), "
            "(12, NULL, 'Rating', NULL, 1), "
            "(2, 12, '1', NULL, 0)"
        )
    yield conn
    conn.close()
    key.wipe()


def test_compile_plain_text(catalog_conn: Connection) -> None:
    where, params = compile_query("beach", catalog_conn)
    assert "media_fts MATCH ?" in where
    assert params == ['"beach"*']


def test_compile_tag_path_and_shortened(catalog_conn: Connection) -> None:
    where, params = compile_query("tag:alice", catalog_conn)
    assert "media_tag WHERE tag_id IN (?)" in where
    assert set(params) == {1}

    where2, params2 = compile_query("tag:People/Family/Alice", catalog_conn)
    assert "media_tag WHERE tag_id IN (?)" in where2
    assert set(params2) == {1}

    _, params3 = compile_query("tag:Family/Alice", catalog_conn)
    assert set(params3) == {1}


def test_compile_tag_inclusive_and_exact(catalog_conn: Connection) -> None:
    _, params = compile_query("tag:People", catalog_conn)
    assert set(params) == {10, 11, 1}

    where_exact, params_exact = compile_query("tag:=People", catalog_conn)
    assert set(params_exact) == {10}
    assert "media_tag WHERE tag_id IN (?)" in where_exact


def test_compile_tag_group_alias(catalog_conn: Connection) -> None:
    where, params = compile_query("group:People", catalog_conn)
    assert set(params) == {10, 11, 1}
    assert "media_tag WHERE tag_id IN" in where


def test_compile_tag_wildcard_children(catalog_conn: Connection) -> None:
    where, params = compile_query("tag:People/*", catalog_conn)
    assert set(params) == {11}
    assert "media_tag WHERE tag_id IN (?)" in where


def test_compile_size_and_duration(catalog_conn: Connection) -> None:
    where, params = compile_query("size>500MB duration:10s..2m", catalog_conn)
    assert "m.size_bytes > ?" in where
    assert 500 * 1024 * 1024 in params
    assert "m.duration_ms >= ?" in where
    assert 10000 in params
    assert 120000 in params


def test_compile_flags(catalog_conn: Connection) -> None:
    where, _params = compile_query("is:important -is:video", catalog_conn)
    assert "m.important_effective = 1" in where
    assert "NOT (m.type = 'video')" in where


def test_compile_negated_quoted_tag_excludes_tagged_media(catalog_conn: Connection) -> None:
    with catalog_conn:
        catalog_conn.execute("INSERT INTO tag (id, name) VALUES (3, 'New York')")
        catalog_conn.execute(
            "INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime) "
            "VALUES (1, 'local', 'a.jpg', 'central_park.jpg', 'central_park.jpg', 'image', 'jpg', 1), "
            "(2, 'local', 'b.jpg', 'beach.jpg', 'beach.jpg', 'image', 'jpg', 2), "
            "(3, 'local', 'c.jpg', 'untagged.jpg', 'untagged.jpg', 'image', 'jpg', 3)"
        )
        catalog_conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (1, 3), (2, 1)")

    expected_where, expected_params = compile_query('NOT tag:"New York"', catalog_conn)
    for query in ('-tag:"New York"', '!tag:"New York"', 'NOT tag:"New York"'):
        where, params = compile_query(query, catalog_conn)
        assert where == expected_where
        assert params == expected_params
        assert "media_fts" not in where
        assert "media_tag WHERE tag_id IN (?)" in where
        assert set(params) == {3}
        rows = catalog_conn.execute(
            f"SELECT m.id FROM media m WHERE {where} ORDER BY m.id",
            params,
        ).fetchall()
        assert [int(r["id"]) for r in rows] == [2, 3]


def test_tag_filter_matches_files_inside_a_tagged_folder(catalog_conn: Connection) -> None:
    with catalog_conn:
        catalog_conn.execute("INSERT INTO tag (id, name) VALUES (9, 'trip')")
        catalog_conn.execute(
            "INSERT INTO folder (id, source, rel_path, name, name_key) VALUES "
            "(50, 'drive', 'Trips', 'Trips', 'trips'), (51, 'drive', 'Trips/Rome', 'Rome', 'rome'), "
            "(52, 'drive', 'Tripsy', 'Tripsy', 'tripsy')"
        )
        catalog_conn.execute("INSERT INTO folder_tag (folder_id, tag_id) VALUES (50, 9)")
        catalog_conn.execute(
            "INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime, tag_count) VALUES "
            "(10, 'drive', 'Trips/Rome/a.jpg', 'a.jpg', 'a.jpg', 'image', 'jpg', 1, 0), "
            "(11, 'drive', 'Tripsy/b.jpg', 'b.jpg', 'b.jpg', 'image', 'jpg', 1, 0), "
            "(12, 'local', 'Trips/c.jpg', 'c.jpg', 'c.jpg', 'image', 'jpg', 1, 0)"
        )

    def ids(query: str) -> list[int]:
        where, params = compile_query(query, catalog_conn)
        return [
            int(r[0]) for r in catalog_conn.execute(f"SELECT m.id FROM media m WHERE {where} ORDER BY m.id", params)
        ]

    assert ids("tag:trip") == [10]
    assert ids("-tag:trip") == [11, 12]
    assert ids("is:untagged") == [10, 11, 12]


def test_tag_on_a_root_folder_matches_every_file_of_that_source(catalog_conn: Connection) -> None:
    with catalog_conn:
        catalog_conn.execute("INSERT INTO tag (id, name) VALUES (9, 'mine')")
        catalog_conn.execute(
            "INSERT INTO folder (id, source, rel_path, name, name_key) VALUES (60, 'drive', '', 'Drive', 'drive')"
        )
        catalog_conn.execute("INSERT INTO folder_tag (folder_id, tag_id) VALUES (60, 9)")
        catalog_conn.execute(
            "INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime) VALUES "
            "(20, 'drive', 'top.jpg', 'top.jpg', 'top.jpg', 'image', 'jpg', 1), "
            "(21, 'drive', 'a/b/deep.jpg', 'deep.jpg', 'deep.jpg', 'image', 'jpg', 1), "
            "(22, 'local', 'top.jpg', 'top.jpg', 'top.jpg', 'image', 'jpg', 1)"
        )
    where, params = compile_query("tag:mine", catalog_conn)
    rows = catalog_conn.execute(f"SELECT m.id FROM media m WHERE {where} ORDER BY m.id", params).fetchall()
    assert [int(r[0]) for r in rows] == [20, 21]
