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
    # Insert some tag groups and tags
    with conn:
        conn.execute("INSERT INTO tag_group (id, name, color, exclusive) VALUES (1, 'People', '#ff0000', 0)")
        conn.execute(
            "INSERT INTO tag_group (id, parent_id, name, color, exclusive) VALUES (2, 1, 'Family', '#ff00ff', 0)"
        )
        conn.execute("INSERT INTO tag (id, group_id, name) VALUES (1, 2, 'Alice')")
        conn.execute("INSERT INTO tag_group (id, name, exclusive) VALUES (3, 'Rating', 1)")
        conn.execute("INSERT INTO tag (id, group_id, name) VALUES (2, 3, '1')")
    yield conn
    conn.close()
    key.wipe()


def test_compile_plain_text(catalog_conn: Connection) -> None:
    where, params = compile_query("beach", catalog_conn)
    assert "media_fts MATCH ?" in where
    assert params == ['"beach"*']


def test_compile_tag_path_and_shortened(catalog_conn: Connection) -> None:
    # Shortened unique ending
    where, params = compile_query("tag:alice", catalog_conn)
    assert "media_tag WHERE tag_id IN (?)" in where
    assert params == [1]

    # Full tag path
    where2, params2 = compile_query("tag:People/Family/Alice", catalog_conn)
    assert "media_tag WHERE tag_id IN (?)" in where2
    assert params2 == [1]


def test_compile_tag_group(catalog_conn: Connection) -> None:
    where, params = compile_query("group:People", catalog_conn)
    assert "media_tag WHERE tag_id IN (?)" in where
    assert params == [1]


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
