from __future__ import annotations

from triptych.catalog.db import Connection
from triptych.catalog.migrations import load_migrations


def _cols(conn: Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}


def _nest_tags(conn: Connection) -> None:
    nested = next(m for m in load_migrations() if m.name == "0021_nested_tags.py")
    if nested.run is None:
        raise RuntimeError("0021_nested_tags.py has no run")
    nested.run(conn)


def apply(conn: Connection) -> None:
    # Catalogs built while this migration was numbered 0021 skipped 0021_nested_tags.
    if "group_id" in _cols(conn, "tag"):
        _nest_tags(conn)
    if "origin" not in _cols(conn, "export_job"):
        conn.execute("ALTER TABLE export_job ADD COLUMN origin TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_extract (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_id INTEGER NOT NULL,
            media_only INTEGER NOT NULL CHECK (media_only IN (0, 1)),
            archive INTEGER NOT NULL CHECK (archive IN (0, 1)),
            password TEXT,
            origin TEXT,
            folder_id INTEGER,
            created_at INTEGER NOT NULL
        )
        """
    )
