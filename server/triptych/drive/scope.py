from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal, cast

from triptych.catalog.db import Connection, transaction
from triptych.library.archive_scope import archived_media
from triptych.library.search_compiler import tagged_condition

SyncMode = Literal["remote", "selected", "everything"]
SYNC_MODES: tuple[SyncMode, ...] = ("remote", "selected", "everything")


@dataclass(frozen=True)
class SyncScope:
    mode: SyncMode = "remote"
    favorites: bool = False
    tag_ids: tuple[int, ...] = ()
    include_archive: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "favorites": self.favorites,
            "tag_ids": list(self.tag_ids),
            "include_archive": self.include_archive,
        }


def load_scope(conn: Connection) -> SyncScope:
    row = conn.execute(
        "SELECT sync_mode, sync_favorites, sync_tags, sync_include_archive FROM drive_state WHERE id = 1"
    ).fetchone()
    if row is None:
        return SyncScope()
    tag_ids = cast(list[int], json.loads(row["sync_tags"] or "[]"))
    return SyncScope(
        mode=cast(SyncMode, row["sync_mode"]),
        favorites=bool(row["sync_favorites"]),
        tag_ids=tuple(int(t) for t in tag_ids),
        include_archive=bool(row["sync_include_archive"]),
    )


def save_scope(conn: Connection, scope: SyncScope) -> SyncScope:
    known = {int(r[0]) for r in conn.execute("SELECT id FROM tag")}
    kept = SyncScope(
        mode=scope.mode,
        favorites=scope.favorites,
        tag_ids=tuple(sorted({t for t in scope.tag_ids if t in known})),
        include_archive=scope.include_archive,
    )
    conn.execute(
        "UPDATE drive_state SET sync_mode = ?, sync_favorites = ?, sync_tags = ?, sync_include_archive = ? "
        "WHERE id = 1",
        (kept.mode, int(kept.favorites), json.dumps(list(kept.tag_ids)), int(kept.include_archive)),
    )
    return kept


def pinned_folders(conn: Connection) -> list[str]:
    row = conn.execute("SELECT pinned_folders FROM drive_state WHERE id = 1").fetchone()
    return cast(list[str], json.loads(row["pinned_folders"])) if row and row["pinned_folders"] else []


def _pinned_drive_folder_ids(conn: Connection) -> list[str]:
    roots: set[str] = set()
    for entry in pinned_folders(conn):
        if entry.isdigit():
            row = conn.execute(
                "SELECT drive_folder_id FROM folder WHERE id = ? AND source = 'drive'", (int(entry),)
            ).fetchone()
            if row and row["drive_folder_id"]:
                roots.add(str(row["drive_folder_id"]))
        else:
            roots.add(entry)
    if not roots:
        return []
    children: dict[str, list[str]] = {}
    for r in conn.execute(
        "SELECT drive_folder_id, drive_parent_id FROM folder WHERE source = 'drive' AND drive_folder_id IS NOT NULL"
    ):
        if r["drive_parent_id"]:
            children.setdefault(str(r["drive_parent_id"]), []).append(str(r["drive_folder_id"]))
    found = set(roots)
    stack = list(roots)
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in found:
                found.add(child)
                stack.append(child)
    return sorted(found)


def scope_condition(conn: Connection, scope: SyncScope | None = None, alias: str = "m") -> tuple[str, list[Any]]:
    current = scope if scope is not None else load_scope(conn)
    params: list[Any] = []
    rules: str | None = None
    if current.mode == "everything":
        rules = "1"
    elif current.mode == "selected":
        picks: list[str] = []
        if current.favorites:
            picks.append(f"{alias}.important_effective = 1")
        if current.tag_ids:
            sql, tag_params = tagged_condition(list(current.tag_ids), alias)
            picks.append(sql)
            params.extend(tag_params)
        if picks:
            rules = f"({' OR '.join(picks)})"
    clauses: list[str] = []
    if rules is not None:
        clauses.append(rules if current.include_archive else f"({rules} AND NOT {archived_media(alias)})")
    folders = _pinned_drive_folder_ids(conn)
    if folders:
        clauses.append(f"{alias}.drive_parent_id IN ({','.join('?' for _ in folders)})")
        params.extend(folders)
    if not clauses:
        return "0", []
    return f"({' OR '.join(clauses)})", params


def apply_scope(conn: Connection) -> int:
    where, params = scope_condition(conn)
    with transaction(conn):
        added = conn.execute(
            f"UPDATE media AS m SET sync_state = 'pinned' "
            f"WHERE m.source = 'drive' AND m.status != 'missing' AND m.sync_state != 'pinned' AND {where}",
            params,
        ).rowcount
        conn.execute(
            f"UPDATE media AS m SET sync_state = CASE WHEN m.blob_id IS NULL THEN 'cloud' ELSE 'cached' END "
            f"WHERE m.source = 'drive' AND m.sync_state = 'pinned' AND NOT {where}",
            params,
        )
    return added


def estimate(conn: Connection, scope: SyncScope | None = None) -> dict[str, int]:
    where, params = scope_condition(conn, scope)
    row = conn.execute(
        f"""
        SELECT count(*) AS files,
               COALESCE(sum(m.size_bytes), 0) AS total,
               COALESCE(sum(CASE WHEN m.blob_id IS NOT NULL THEN m.size_bytes ELSE 0 END), 0) AS local,
               COALESCE(sum(CASE WHEN m.blob_id IS NULL THEN m.size_bytes ELSE 0 END), 0) AS remaining,
               COALESCE(sum(CASE WHEN {archived_media()} THEN 1 ELSE 0 END), 0) AS archive_files,
               COALESCE(sum(CASE WHEN {archived_media()} THEN m.size_bytes ELSE 0 END), 0) AS archive_bytes
        FROM media m
        WHERE m.source = 'drive' AND m.status != 'missing' AND {where}
        """,
        params,
    ).fetchone()
    drive = conn.execute(
        f"""
        SELECT COALESCE(sum(m.size_bytes), 0) AS total,
               COALESCE(sum(CASE WHEN {archived_media()} THEN m.size_bytes ELSE 0 END), 0) AS archive
        FROM media m WHERE m.source = 'drive' AND m.status != 'missing'
        """
    ).fetchone()
    return {
        "files": int(row["files"]),
        "total_bytes": int(row["total"]),
        "local_bytes": int(row["local"]),
        "remaining_bytes": int(row["remaining"]),
        "archive_files": int(row["archive_files"]),
        "archive_bytes": int(row["archive_bytes"]),
        "drive_bytes": int(drive["total"]),
        "drive_archive_bytes": int(drive["archive"]),
    }
