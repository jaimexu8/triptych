from __future__ import annotations

import json

from triptych.catalog.db import Connection

ARCHIVE_NAME = "Archive"

_LOW = f"'{ARCHIVE_NAME}/'"
_HIGH = f"'{ARCHIVE_NAME}0'"
_FULLY_LOCAL = (
    "EXISTS (SELECT 1 FROM drive_state s, json_each(COALESCE(s.pinned_folders, '[]')) j "
    "WHERE s.id = 1 AND j.value = '*')"
)


def archived_media(alias: str = "m") -> str:
    return f"({alias}.source = 'drive' AND {alias}.rel_path >= {_LOW} AND {alias}.rel_path < {_HIGH})"


def archived_folder(alias: str = "f") -> str:
    return (
        f"({alias}.source = 'drive' AND ({alias}.rel_path = '{ARCHIVE_NAME}' "
        f"OR ({alias}.rel_path >= {_LOW} AND {alias}.rel_path < {_HIGH})))"
    )


def deferred_media(alias: str = "m") -> str:
    return f"({archived_media(alias)} AND NOT {_FULLY_LOCAL})"


def is_archived_path(source: str, rel_path: str) -> bool:
    return source == "drive" and (rel_path == ARCHIVE_NAME or rel_path.startswith(f"{ARCHIVE_NAME}/"))


def archive_folder_id(conn: Connection) -> int | None:
    row = conn.execute(
        "SELECT id FROM folder WHERE source = 'drive' AND rel_path = ? ORDER BY id LIMIT 1", (ARCHIVE_NAME,)
    ).fetchone()
    return int(row["id"]) if row else None


def drive_fully_local(conn: Connection) -> bool:
    row = conn.execute("SELECT pinned_folders FROM drive_state WHERE id = 1").fetchone()
    return bool(row and row["pinned_folders"] and "*" in json.loads(row["pinned_folders"]))
