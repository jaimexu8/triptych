from __future__ import annotations

import json
import secrets
from typing import Any, Literal

from triptych.catalog.db import Connection
from triptych.drive.outbox import enqueue

DEFINITIONS = "triptych-tags.json"
FORMAT = 1


def _uid() -> str:
    return secrets.token_hex(5)


def _fill_uids(conn: Connection) -> None:
    for table in ("tag", "tag_group", "saved_view"):
        for row in conn.execute(f"SELECT id FROM {table} WHERE uid IS NULL").fetchall():
            conn.execute(f"UPDATE {table} SET uid = ? WHERE id = ?", (_uid(), row["id"]))


def export_definitions(conn: Connection) -> bytes:
    _fill_uids(conn)
    group_uid = {r["id"]: r["uid"] for r in conn.execute("SELECT id, uid FROM tag_group")}
    groups = [
        {
            "uid": r["uid"],
            "name": r["name"],
            "parent": group_uid.get(r["parent_id"]),
            "color": r["color"],
            "exclusive": bool(r["exclusive"]),
            "implies_important": bool(r["implies_important"]),
            "position": r["position"],
        }
        for r in conn.execute("SELECT * FROM tag_group ORDER BY id")
    ]
    tags = [
        {
            "uid": r["uid"],
            "name": r["name"],
            "group": group_uid.get(r["group_id"]),
            "color": r["color"],
            "pinned_slot": r["pinned_slot"],
            "implies_important": bool(r["implies_important"]),
        }
        for r in conn.execute("SELECT * FROM tag ORDER BY id")
    ]
    views = [
        {
            "uid": r["uid"],
            "name": r["name"],
            "sort": r["sort"],
            "desc": bool(r["desc"]),
            "query": r["filter_rule"],
            "important": bool(r["important"]),
        }
        for r in conn.execute("SELECT * FROM saved_view ORDER BY id")
    ]
    for table in ("tag", "tag_group", "saved_view"):
        conn.execute(f"UPDATE {table} SET published = 1")
    return json.dumps({"format": FORMAT, "groups": groups, "tags": tags, "saved_views": views}).encode()


def import_definitions(conn: Connection, data: bytes) -> bool:
    """Merge shared definitions into the catalog. Returns True when local items still need publishing."""
    doc: dict[str, Any] = json.loads(data)
    groups: list[dict[str, Any]] = doc.get("groups", [])
    tags: list[dict[str, Any]] = doc.get("tags", [])
    views: list[dict[str, Any]] = doc.get("saved_views", [])

    remaining = list(groups)
    placed: dict[str, int] = {}
    while remaining:
        progress = False
        for g in list(remaining):
            parent_uid = g.get("parent")
            if parent_uid and parent_uid not in placed:
                continue
            placed[g["uid"]] = _upsert_group(conn, g, placed.get(parent_uid) if parent_uid else None)
            remaining.remove(g)
            progress = True
        if not progress:
            for g in remaining:
                placed[g["uid"]] = _upsert_group(conn, g, None)
            break

    seen_tags = {t["uid"] for t in tags}
    for t in tags:
        _upsert_tag(conn, t, placed.get(t["group"]) if t.get("group") else None)
    for v in views:
        _upsert_view(conn, v)

    _delete_missing(conn, "tag", seen_tags)
    _delete_missing(conn, "tag_group", set(placed))
    _delete_missing(conn, "saved_view", {v["uid"] for v in views})
    return any(
        conn.execute(f"SELECT 1 FROM {table} WHERE published = 0 LIMIT 1").fetchone()
        for table in ("tag", "tag_group", "saved_view")
    )


def _delete_missing(conn: Connection, table: str, keep: set[str]) -> None:
    for row in conn.execute(f"SELECT id, uid FROM {table} WHERE published = 1").fetchall():
        if row["uid"] not in keep:
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))


_PARENT = {"tag": "group_id", "tag_group": "parent_id"}


def _adopt(conn: Connection, table: Literal["tag", "tag_group"], uid: str, name: str, parent: int | None) -> int | None:
    parent_col = _PARENT[table]
    row = conn.execute(f"SELECT id FROM {table} WHERE uid = ?", (uid,)).fetchone()
    if row is not None:
        return int(row["id"])
    twin = conn.execute(
        f"SELECT id FROM {table} WHERE published = 0 AND {parent_col} IS ? AND lower(name) = lower(?)", (parent, name)
    ).fetchone()
    if twin is not None:
        conn.execute(f"UPDATE {table} SET uid = ? WHERE id = ?", (uid, twin["id"]))
        return int(twin["id"])
    return None


def _upsert_group(conn: Connection, g: dict[str, Any], parent: int | None) -> int:
    values = (g["name"], parent, g.get("color"), int(bool(g.get("exclusive"))), int(bool(g.get("implies_important"))))
    found = _adopt(conn, "tag_group", g["uid"], g["name"], parent)
    if found is None:
        cur = conn.execute(
            "INSERT INTO tag_group (uid, name, parent_id, color, exclusive, implies_important, position, published) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            (g["uid"], *values, int(g.get("position") or 0)),
        )
        return int(cur.lastrowid or 0)
    conn.execute(
        "UPDATE tag_group SET name = ?, parent_id = ?, color = ?, exclusive = ?, implies_important = ?, published = 1 "
        "WHERE id = ?",
        (*values, found),
    )
    return found


def _upsert_tag(conn: Connection, t: dict[str, Any], group: int | None) -> None:
    slot = t.get("pinned_slot")
    found = _adopt(conn, "tag", t["uid"], t["name"], group)
    if slot is not None:
        conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ? AND uid != ?", (slot, t["uid"]))
    values = (t["name"], group, t.get("color"), slot, int(bool(t.get("implies_important"))))
    if found is None:
        conn.execute(
            "INSERT INTO tag (uid, name, group_id, color, pinned_slot, implies_important, published) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (t["uid"], *values),
        )
    else:
        conn.execute(
            "UPDATE tag SET name = ?, group_id = ?, color = ?, pinned_slot = ?, implies_important = ?, published = 1 "
            "WHERE id = ?",
            (*values, found),
        )


def _upsert_view(conn: Connection, v: dict[str, Any]) -> None:
    row = conn.execute("SELECT id FROM saved_view WHERE uid = ?", (v["uid"],)).fetchone()
    twin = (
        None
        if row
        else conn.execute(
            "SELECT id FROM saved_view WHERE published = 0 AND lower(name) = lower(?)", (v["name"],)
        ).fetchone()
    )
    target = row or twin
    values = (
        v["name"],
        v.get("sort") or "name",
        int(bool(v.get("desc"))),
        v.get("query") or "",
        int(bool(v.get("important"))),
    )
    if target is None:
        conn.execute(
            "INSERT INTO saved_view (uid, name, sort, desc, filter_rule, important, created_at, published) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, 1)",
            (v["uid"], *values),
        )
    else:
        conn.execute(
            "UPDATE saved_view SET uid = ?, name = ?, sort = ?, desc = ?, filter_rule = ?, important = ?, "
            "published = 1 "
            "WHERE id = ?",
            (v["uid"], *values, target["id"]),
        )


def tag_ids_by_uid(conn: Connection) -> dict[str, int]:
    return {r["uid"]: int(r["id"]) for r in conn.execute("SELECT id, uid FROM tag WHERE uid IS NOT NULL")}


def uids_for(conn: Connection, tag_ids: list[int]) -> list[str]:
    if not tag_ids:
        return []
    marks = ",".join("?" for _ in tag_ids)
    return [r["uid"] for r in conn.execute(f"SELECT uid FROM tag WHERE id IN ({marks}) AND uid IS NOT NULL", tag_ids)]


def queue_appdata(conn: Connection, name: str, data: bytes) -> None:
    row = conn.execute("SELECT root_folder_id FROM drive_state WHERE id = 1").fetchone()
    if not row or not row["root_folder_id"]:
        return

    hex_data = data.hex()
    existing = conn.execute(
        "SELECT id FROM sync_queue "
        "WHERE op = 'appdata' AND status = 'pending' AND json_extract(payload, '$.name') = ? "
        "ORDER BY id LIMIT 1",
        (name,),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE sync_queue SET payload = ? WHERE id = ?",
            (json.dumps({"name": name, "data": hex_data}), existing["id"]),
        )
    else:
        enqueue(conn, "appdata", name=name, data=hex_data)


def queue_definitions(conn: Connection) -> None:
    row = conn.execute("SELECT root_folder_id FROM drive_state WHERE id = 1").fetchone()
    if not row or not row["root_folder_id"]:
        return
    queue_appdata(conn, DEFINITIONS, export_definitions(conn))
