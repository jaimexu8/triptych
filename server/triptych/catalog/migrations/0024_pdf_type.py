from __future__ import annotations

from triptych.catalog.db import Connection

OLD_CHECK = "CHECK (type IN ('image', 'video', 'zip', 'other'))"
NEW_CHECK = "CHECK (type IN ('image', 'video', 'zip', 'pdf', 'other'))"


def apply(conn: Connection) -> None:
    # Widening a CHECK keeps every stored row valid, so SQLite's documented schema edit is safe here
    # and avoids rebuilding media, which every other table references.
    row = conn.execute("SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = 'media'").fetchone()
    if row is None or OLD_CHECK not in str(row[0]):
        raise RuntimeError("media table does not have the expected type check")
    version = int(conn.execute("PRAGMA schema_version").fetchone()[0])
    conn.execute("PRAGMA writable_schema = ON")
    try:
        conn.execute(
            "UPDATE sqlite_schema SET sql = replace(sql, ?, ?) WHERE type = 'table' AND name = 'media'",
            (OLD_CHECK, NEW_CHECK),
        )
        conn.execute(f"PRAGMA schema_version = {version + 1}")
    finally:
        conn.execute("PRAGMA writable_schema = OFF")
    conn.execute("UPDATE drive_state SET changes_token = NULL WHERE id = 1")
