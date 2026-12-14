from __future__ import annotations

import json
import secrets
from typing import Any

from triptych.catalog.db import Connection
from triptych.drive.outbox import enqueue

DEFINITIONS = "triptych-tags.json"
FORMAT = 2


def _uid() -> str:
    return secrets.token_hex(5)


def _fill_uids(conn: Connection) -> None:
    for table in ("tag", "saved_view"):
        for row in conn.execute(f"SELECT id FROM {table} WHERE uid IS NULL").fetchall():
            conn.execute(f"UPDATE {table} SET uid = ? WHERE id = ?", (_uid(), row["id"]))


def export_definitions(conn: Connection) -> bytes:
    _fill_uids(conn)
    tag_uid = {r["id"]: r["uid"] for r in conn.execute("SELECT id, uid FROM tag")}
    tags = [
        {
            "uid": r["uid"],
            "name": r["name"],
            "parent_uid": tag_uid.get(r["parent_id"]),
            "color": r["color"],
            "exclusive": bool(r["exclusive"]),
            "implies_important": bool(r["implies_important"]),
            "pinned_slot": r["pinned_slot"],
            "position": r["position"],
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
    for table in ("tag", "saved_view"):
        conn.execute(f"UPDATE {table} SET published = 1")
    return json.dumps({"format": FORMAT, "tags": tags, "saved_views": views}).encode()


def import_definitions(conn: Connection, data: bytes) -> bool:
    """Merge shared definitions into the catalog. Returns True when local items still need publishing."""
    doc: dict[str, Any] = json.loads(data)
    views: list[dict[str, Any]] = doc.get("saved_views", [])
    if doc.get("groups") or any(t.get("group") for t in doc.get("tags", [])):
        tags = _legacy_tags(doc)
    else:
        tags = list(doc.get("tags", []))

    placed = _upsert_tag_tree(conn, tags)
    for v in views:
        _upsert_view(conn, v)

    _delete_missing(conn, "tag", set(placed))
    _delete_missing(conn, "saved_view", {v["uid"] for v in views})
    return any(
        conn.execute(f"SELECT 1 FROM {table} WHERE published = 0 LIMIT 1").fetchone() for table in ("tag", "saved_view")
    )


def _legacy_tags(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert format-1 groups+tags into a flat tags list with parent_uid."""
    groups = list(doc.get("groups", []))
    leaves = list(doc.get("tags", []))
    out: list[dict[str, Any]] = []
    for g in groups:
        out.append(
            {
                "uid": g["uid"],
                "name": g["name"],
                "parent_uid": g.get("parent"),
                "color": g.get("color"),
                "exclusive": bool(g.get("exclusive")),
                "implies_important": bool(g.get("implies_important")),
                "position": g.get("position") or 0,
                "pinned_slot": None,
            }
        )
    for t in leaves:
        out.append(
            {
                "uid": t["uid"],
                "name": t["name"],
                "parent_uid": t.get("group"),
                "color": t.get("color"),
                "exclusive": False,
                "implies_important": bool(t.get("implies_important")),
                "pinned_slot": t.get("pinned_slot"),
                "position": 0,
            }
        )
    return out


def _upsert_tag_tree(conn: Connection, tags: list[dict[str, Any]]) -> dict[str, int]:
    remaining = list(tags)
    placed: dict[str, int] = {}
    while remaining:
        progress = False
        for t in list(remaining):
            parent_uid = t.get("parent_uid") or t.get("parent")
            if parent_uid and parent_uid not in placed:
                continue
            placed[t["uid"]] = _upsert_tag(conn, t, placed.get(parent_uid) if parent_uid else None)
            remaining.remove(t)
            progress = True
        if not progress:
            for t in remaining:
                placed[t["uid"]] = _upsert_tag(conn, t, None)
            break
    return placed


def _delete_missing(conn: Connection, table: str, keep: set[str]) -> None:
    for row in conn.execute(f"SELECT id, uid FROM {table} WHERE published = 1").fetchall():
        if row["uid"] not in keep:
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))


def _adopt(conn: Connection, uid: str, name: str) -> int | None:
    row = conn.execute("SELECT id FROM tag WHERE uid = ?", (uid,)).fetchone()
    if row is not None:
        return int(row["id"])
    twin = conn.execute(
        "SELECT id FROM tag WHERE published = 0 AND lower(name) = lower(?)",
        (name,),
    ).fetchone()
    if twin is not None:
        conn.execute("UPDATE tag SET uid = ? WHERE id = ?", (uid, twin["id"]))
        return int(twin["id"])
    return None


def _upsert_tag(conn: Connection, t: dict[str, Any], parent: int | None) -> int:
    slot = t.get("pinned_slot")
    found = _adopt(conn, t["uid"], t["name"])
    if slot is not None:
        conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ? AND uid != ?", (slot, t["uid"]))
    values = (
        t["name"],
        parent,
        t.get("color"),
        int(bool(t.get("exclusive"))),
        slot,
        int(bool(t.get("implies_important"))),
        int(t.get("position") or 0),
    )
    if found is None:
        # Global unique names: rename on collision with a published peer
        clash = conn.execute(
            "SELECT id FROM tag WHERE lower(name) = lower(?) AND uid != ?",
            (t["name"], t["uid"]),
        ).fetchone()
        name = t["name"]
        if clash is not None:
            name = f"{t['name']} {t['uid'][:4]}"
        cur = conn.execute(
            "INSERT INTO tag (uid, name, parent_id, color, exclusive, pinned_slot, implies_important, position, "
            "published) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (t["uid"], name, *values[1:]),
        )
        return int(cur.lastrowid or 0)
    conn.execute(
        "UPDATE tag SET name = ?, parent_id = ?, color = ?, exclusive = ?, pinned_slot = ?, "
        "implies_important = ?, position = ?, published = 1 WHERE id = ?",
        (*values, found),
    )
    return found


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


def has_pending_appdata(conn: Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sync_queue "
        "WHERE op = 'appdata' AND status = 'pending' AND json_extract(payload, '$.name') = ? "
        "LIMIT 1",
        (name,),
    ).fetchone()
    return row is not None


def queue_definitions(conn: Connection) -> None:
    row = conn.execute("SELECT root_folder_id FROM drive_state WHERE id = 1").fetchone()
    if not row or not row["root_folder_id"]:
        return
    queue_appdata(conn, DEFINITIONS, export_definitions(conn))
