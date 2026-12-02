from __future__ import annotations

import secrets
import time
from typing import Any, Literal

from triptych.catalog.db import Connection, transaction
from triptych.drive.shared import queue_definitions
from triptych.library.folder_store import FolderStore
from triptych.library.search_compiler import compile_query


def effective_tag_color(conn: Connection, tag_id: int) -> str | None:
    row = conn.execute(
        """
        SELECT t.color AS tag_color, g.color AS group_color, g.parent_id
        FROM tag t
        LEFT JOIN tag_group g ON g.id = t.group_id
        WHERE t.id = ?
        """,
        (tag_id,),
    ).fetchone()
    if not row:
        return None
    if row["tag_color"]:
        return str(row["tag_color"])
    if row["group_color"]:
        return str(row["group_color"])
    parent_id = row["parent_id"]
    while parent_id:
        parent = conn.execute("SELECT color, parent_id FROM tag_group WHERE id = ?", (parent_id,)).fetchone()
        if not parent:
            break
        if parent["color"]:
            return str(parent["color"])
        parent_id = parent["parent_id"]
    return None


def get_tag_path(conn: Connection, tag_id: int) -> str:
    row = conn.execute(
        "SELECT t.name, t.group_id FROM tag t WHERE t.id = ?",
        (tag_id,),
    ).fetchone()
    if not row:
        return ""
    parts = [row["name"]]
    group_id = row["group_id"]
    while group_id:
        g = conn.execute("SELECT name, parent_id FROM tag_group WHERE id = ?", (group_id,)).fetchone()
        if not g:
            break
        parts.append(g["name"])
        group_id = g["parent_id"]
    return "/".join(reversed(parts))


def get_tag_list(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT t.id, t.name, t.group_id, t.color, t.pinned_slot, t.implies_important,
               (SELECT count(*) FROM media_tag mt WHERE mt.tag_id = t.id) AS media_count
        FROM tag t
        ORDER BY t.pinned_slot ASC NULLS LAST, t.name ASC
        """
    ).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        tag_id = int(r["id"])
        result.append(
            {
                "id": tag_id,
                "name": r["name"],
                "path": get_tag_path(conn, tag_id),
                "group_id": r["group_id"],
                "color": effective_tag_color(conn, tag_id),
                "custom_color": r["color"],
                "pinned_slot": r["pinned_slot"],
                "implies_important": bool(r["implies_important"]),
                "media_count": r["media_count"],
            }
        )
    return result


def get_group_list(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT g.id, g.parent_id, g.name, g.color, g.exclusive, g.implies_important,
               (SELECT count(*) FROM tag t WHERE t.group_id = g.id) AS tag_count
        FROM tag_group g ORDER BY g.position, g.name
        """
    ).fetchall()
    return [
        {
            "id": r["id"],
            "parent_id": r["parent_id"],
            "name": r["name"],
            "color": r["color"],
            "exclusive": bool(r["exclusive"]),
            "implies_important": bool(r["implies_important"]),
            "tag_count": r["tag_count"],
        }
        for r in rows
    ]


def get_tag_tree(conn: Connection) -> list[dict[str, Any]]:
    groups = conn.execute(
        "SELECT id, parent_id, name, color, exclusive, implies_important, position "
        "FROM tag_group ORDER BY position, name"
    ).fetchall()
    tags = get_tag_list(conn)

    tags_by_group: dict[int | None, list[dict[str, Any]]] = {}
    for t in tags:
        gid = t["group_id"]
        tags_by_group.setdefault(gid, []).append(t)

    group_nodes: dict[int, dict[str, Any]] = {}
    for g in groups:
        gid = int(g["id"])
        group_nodes[gid] = {
            "id": gid,
            "parent_id": g["parent_id"],
            "name": g["name"],
            "color": g["color"],
            "exclusive": bool(g["exclusive"]),
            "implies_important": bool(g["implies_important"]),
            "tags": tags_by_group.get(gid, []),
            "children": [],
        }

    root_groups: list[dict[str, Any]] = []
    for _gid, node in group_nodes.items():
        pid = node["parent_id"]
        if pid and pid in group_nodes:
            group_nodes[pid]["children"].append(node)
        else:
            root_groups.append(node)

    ungrouped = tags_by_group.get(None, [])
    if ungrouped:
        root_groups.append(
            {
                "id": 0,
                "parent_id": None,
                "name": "Ungrouped",
                "color": None,
                "exclusive": False,
                "implies_important": False,
                "tags": ungrouped,
                "children": [],
            }
        )

    return root_groups


def new_uid() -> str:
    return secrets.token_hex(5)


def _clean_label(name: str) -> str:
    clean = name.strip()
    if not clean or "/" in clean:
        raise ValueError("names can't be empty or contain /")
    return clean


_LABEL_TABLES = {"tag": ("tag", "group_id"), "group": ("tag_group", "parent_id")}


def _check_unique(
    conn: Connection, kind: Literal["tag", "group"], name: str, parent: int | None, own_id: int | None
) -> None:
    table, parent_col = _LABEL_TABLES[kind]
    clash = conn.execute(
        f"SELECT 1 FROM {table} WHERE {parent_col} IS ? AND lower(name) = lower(?) AND id IS NOT ?",
        (parent, name, own_id),
    ).fetchone()
    if clash is not None:
        raise ValueError(f'"{name}" already exists here')


def create_group(
    conn: Connection,
    name: str,
    *,
    parent_id: int | None = None,
    color: str | None = None,
    exclusive: bool = False,
    implies_important: bool = False,
) -> int:
    clean = _clean_label(name)
    parent_id = parent_id if parent_id and parent_id > 0 else None
    with transaction(conn):
        _check_unique(conn, "group", clean, parent_id, None)
        cur = conn.execute(
            "INSERT INTO tag_group (uid, name, parent_id, color, exclusive, implies_important) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (new_uid(), clean, parent_id, color, int(exclusive), int(implies_important)),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not create tag group")
        queue_definitions(conn)
        return int(rowid)


def update_group(
    conn: Connection,
    group_id: int,
    *,
    name: str | None = None,
    parent_id: int | None = None,
    color: str | None = None,
    exclusive: bool | None = None,
    implies_important: bool | None = None,
) -> None:
    with transaction(conn):
        row = conn.execute("SELECT name, parent_id FROM tag_group WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise ValueError("no such group")
        new_parent = row["parent_id"] if parent_id is None else (parent_id if parent_id > 0 else None)
        new_name = row["name"] if name is None else _clean_label(name)
        ancestor = new_parent
        while ancestor is not None:
            if ancestor == group_id:
                raise ValueError("a group can't go inside itself")
            ancestor = conn.execute("SELECT parent_id FROM tag_group WHERE id = ?", (ancestor,)).fetchone()[0]
        _check_unique(conn, "group", new_name, new_parent, group_id)
        conn.execute("UPDATE tag_group SET name = ?, parent_id = ? WHERE id = ?", (new_name, new_parent, group_id))
        if color is not None:
            conn.execute("UPDATE tag_group SET color = ? WHERE id = ?", (color or None, group_id))
        if exclusive is not None:
            conn.execute("UPDATE tag_group SET exclusive = ? WHERE id = ?", (int(exclusive), group_id))
        if implies_important is not None:
            conn.execute("UPDATE tag_group SET implies_important = ? WHERE id = ?", (int(implies_important), group_id))
        queue_definitions(conn)
    recompute_importance(conn)


def delete_group(conn: Connection, group_id: int, delete_tags: bool = False) -> None:
    with transaction(conn):
        g = conn.execute("SELECT parent_id FROM tag_group WHERE id = ?", (group_id,)).fetchone()
        parent_id = g["parent_id"] if g else None
        if delete_tags:
            conn.execute("DELETE FROM tag WHERE group_id = ?", (group_id,))
        else:
            conn.execute("UPDATE tag SET group_id = ? WHERE group_id = ?", (parent_id, group_id))
        conn.execute("UPDATE tag_group SET parent_id = ? WHERE parent_id = ?", (parent_id, group_id))
        conn.execute("DELETE FROM tag_group WHERE id = ?", (group_id,))
        queue_definitions(conn)
    recompute_importance(conn)


def create_tag(
    conn: Connection,
    name: str,
    *,
    group_id: int | None = None,
    color: str | None = None,
    pinned_slot: int | None = None,
    implies_important: bool = False,
) -> int:
    clean = _clean_label(name)
    group_id = group_id if group_id and group_id > 0 else None
    with transaction(conn):
        _check_unique(conn, "tag", clean, group_id, None)
        if pinned_slot is not None:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ?", (pinned_slot,))
        cur = conn.execute(
            "INSERT INTO tag (uid, name, group_id, color, pinned_slot, implies_important) VALUES (?, ?, ?, ?, ?, ?)",
            (new_uid(), clean, group_id, color, pinned_slot, int(implies_important)),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not create tag")
        tag_id = int(rowid)
        queue_definitions(conn)
    if implies_important:
        recompute_importance(conn)
    return tag_id


def update_tag(
    conn: Connection,
    tag_id: int,
    *,
    name: str | None = None,
    group_id: int | None = None,
    color: str | None = None,
    pinned_slot: int | None = None,
    implies_important: bool | None = None,
) -> None:
    with transaction(conn):
        row = conn.execute("SELECT name, group_id FROM tag WHERE id = ?", (tag_id,)).fetchone()
        if row is None:
            raise ValueError("no such tag")
        new_group = row["group_id"] if group_id is None else (group_id if group_id > 0 else None)
        new_name = row["name"] if name is None else _clean_label(name)
        _check_unique(conn, "tag", new_name, new_group, tag_id)
        if pinned_slot is not None:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ? AND id != ?", (pinned_slot, tag_id))
        conn.execute("UPDATE tag SET name = ?, group_id = ? WHERE id = ?", (new_name, new_group, tag_id))
        if color is not None:
            conn.execute("UPDATE tag SET color = ? WHERE id = ?", (color or None, tag_id))
        if pinned_slot is not None:
            conn.execute(
                "UPDATE tag SET pinned_slot = ? WHERE id = ?", (pinned_slot if 1 <= pinned_slot <= 9 else None, tag_id)
            )
        if implies_important is not None:
            conn.execute("UPDATE tag SET implies_important = ? WHERE id = ?", (int(implies_important), tag_id))
        queue_definitions(conn)
    recompute_importance(conn)


def delete_tag(conn: Connection, tag_id: int) -> int:
    with transaction(conn):
        count = conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0]
        conn.execute("DELETE FROM tag WHERE id = ?", (tag_id,))
        queue_definitions(conn)
    recompute_importance(conn)
    return int(count)


def merge_tags(conn: Connection, source_tag_id: int, target_tag_id: int) -> int:
    with transaction(conn):
        # Update media_tag: for media that don't have target_tag, update to target_tag
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO media_tag (media_id, tag_id)
            SELECT media_id, ? FROM media_tag WHERE tag_id = ?
            """,
            (target_tag_id, source_tag_id),
        )
        affected = cur.rowcount
        conn.execute(
            "INSERT OR IGNORE INTO folder_tag (folder_id, tag_id) SELECT folder_id, ? FROM folder_tag WHERE tag_id = ?",
            (target_tag_id, source_tag_id),
        )
        conn.execute("DELETE FROM tag WHERE id = ?", (source_tag_id,))
        queue_definitions(conn)
    recompute_importance(conn)
    return affected


def set_pinned_slot(conn: Connection, tag_id: int, slot: int | None) -> None:
    with transaction(conn):
        if slot is not None and 1 <= slot <= 9:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ?", (slot,))
            conn.execute("UPDATE tag SET pinned_slot = ? WHERE id = ?", (slot, tag_id))
        else:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE id = ?", (tag_id,))
        queue_definitions(conn)


def get_pinned_tags(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT t.id, t.name, t.group_id, t.color, t.pinned_slot, t.implies_important,
               g.name AS group_name, g.exclusive AS group_exclusive
        FROM tag t
        LEFT JOIN tag_group g ON g.id = t.group_id
        WHERE t.pinned_slot IS NOT NULL
        ORDER BY t.pinned_slot ASC
        """
    ).fetchall()
    return [
        {
            "slot": r["pinned_slot"],
            "tag": {
                "id": r["id"],
                "name": r["name"],
                "group_id": r["group_id"],
                "group_name": r["group_name"],
                "color": effective_tag_color(conn, int(r["id"])),
                "pinned_slot": r["pinned_slot"],
                "implies_important": bool(r["implies_important"]),
            },
        }
        for r in rows
    ]


def get_media_tags(conn: Connection, media_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT t.id, t.name, t.group_id, t.pinned_slot, t.implies_important,
               g.name AS group_name, g.exclusive AS group_exclusive
        FROM media_tag mt
        JOIN tag t ON t.id = mt.tag_id
        LEFT JOIN tag_group g ON g.id = t.group_id
        WHERE mt.media_id = ?
        ORDER BY t.name
        """,
        (media_id,),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "path": get_tag_path(conn, int(r["id"])),
            "group_id": r["group_id"],
            "group_name": r["group_name"],
            "exclusive": bool(r["group_exclusive"]),
            "color": effective_tag_color(conn, int(r["id"])),
            "pinned_slot": r["pinned_slot"],
            "implies_important": bool(r["implies_important"]),
        }
        for r in rows
    ]


def selection_state(
    conn: Connection, media_ids: list[int], folder_ids: list[int] | None = None
) -> tuple[list[int], list[int]]:
    folder_ids = folder_ids or []
    if not media_ids and not folder_ids:
        return [], []
    counts: dict[int, int] = {}
    for table, key, ids in (("media_tag", "media_id", media_ids), ("folder_tag", "folder_id", folder_ids)):
        if not ids:
            continue
        placeholders = ",".join("?" for _ in ids)
        for r in conn.execute(
            f"SELECT tag_id, count(*) AS n FROM {table} WHERE {key} IN ({placeholders}) GROUP BY tag_id",
            tuple(ids),
        ):
            counts[int(r["tag_id"])] = counts.get(int(r["tag_id"]), 0) + int(r["n"])
    total = len(set(media_ids)) + len(set(folder_ids))
    ordered = sorted(counts)
    return [t for t in ordered if counts[t] == total], [t for t in ordered if counts[t] < total]


def folder_tag_ids(conn: Connection, folder_ids: list[int]) -> dict[int, list[int]]:
    sets: dict[int, list[int]] = {fid: [] for fid in folder_ids}
    if not folder_ids:
        return sets
    placeholders = ",".join("?" for _ in folder_ids)
    for r in conn.execute(
        f"SELECT folder_id, tag_id FROM folder_tag WHERE folder_id IN ({placeholders}) ORDER BY tag_id",
        tuple(folder_ids),
    ):
        sets[int(r["folder_id"])].append(int(r["tag_id"]))
    return sets


def get_folder_tags(conn: Connection, folder_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT t.id, t.name FROM folder_tag ft JOIN tag t ON t.id = ft.tag_id WHERE ft.folder_id = ? "
        "ORDER BY t.name COLLATE NOCASE",
        (folder_id,),
    ).fetchall()
    return [{"id": int(r["id"]), "name": r["name"], "color": effective_tag_color(conn, int(r["id"]))} for r in rows]


def assign_folder_tags(conn: Connection, folder_ids: list[int], tag_ids: list[int]) -> None:
    if not folder_ids or not tag_ids:
        return
    placeholders = ",".join("?" for _ in folder_ids)
    with transaction(conn):
        for tid in tag_ids:
            group = conn.execute(
                "SELECT t.group_id, g.exclusive FROM tag t LEFT JOIN tag_group g ON g.id = t.group_id WHERE t.id = ?",
                (tid,),
            ).fetchone()
            if group and group["exclusive"] and group["group_id"]:
                conn.execute(
                    f"""
                    DELETE FROM folder_tag
                    WHERE folder_id IN ({placeholders})
                      AND tag_id IN (SELECT id FROM tag WHERE group_id = ? AND id != ?)
                    """,
                    (*folder_ids, group["group_id"], tid),
                )
            conn.executemany(
                "INSERT OR IGNORE INTO folder_tag (folder_id, tag_id) VALUES (?, ?)", [(f, tid) for f in folder_ids]
            )


def remove_folder_tags(conn: Connection, folder_ids: list[int], tag_ids: list[int]) -> None:
    if not folder_ids or not tag_ids:
        return
    with transaction(conn):
        conn.executemany(
            "DELETE FROM folder_tag WHERE folder_id = ? AND tag_id = ?", [(f, t) for f in folder_ids for t in tag_ids]
        )


def set_folder_tags(conn: Connection, folder_id: int, tag_ids: list[int]) -> None:
    conn.execute("DELETE FROM folder_tag WHERE folder_id = ?", (folder_id,))
    conn.executemany("INSERT INTO folder_tag (folder_id, tag_id) VALUES (?, ?)", [(folder_id, t) for t in tag_ids])


def _ensure_tag_uids(conn: Connection) -> None:
    missing = conn.execute("SELECT id FROM tag WHERE uid IS NULL").fetchall()
    if not missing:
        return
    with transaction(conn):
        for row in missing:
            conn.execute("UPDATE tag SET uid = ? WHERE id = ?", (new_uid(), row["id"]))


def sync_folder_tags(
    conn: Connection,
    media_ids: list[int],
    folder_stores: dict[int, FolderStore] | None,
) -> None:
    if not folder_stores or not media_ids:
        return
    _ensure_tag_uids(conn)
    placeholders = ",".join("?" for _ in media_ids)
    media_rows = conn.execute(
        f"""
        SELECT id, local_folder_id, rel_path, content_hash
        FROM media
        WHERE id IN ({placeholders}) AND local_folder_id IS NOT NULL
        """,
        tuple(media_ids),
    ).fetchall()
    if not media_rows:
        return
    tag_rows = conn.execute(
        f"""
        SELECT mt.media_id, t.uid, t.name, t.color
        FROM media_tag mt
        JOIN tag t ON t.id = mt.tag_id
        WHERE mt.media_id IN ({placeholders}) AND t.uid IS NOT NULL
        """,
        tuple(media_ids),
    ).fetchall()
    tags_by_media: dict[int, list[tuple[str, str, str | None]]] = {}
    for tr in tag_rows:
        tags_by_media.setdefault(int(tr["media_id"]), []).append((str(tr["uid"]), str(tr["name"]), tr["color"]))

    by_store: dict[int, list[tuple[str, str | None, list[tuple[str, str, str | None]]]]] = {}
    for r in media_rows:
        lf_id = int(r["local_folder_id"])
        if lf_id in folder_stores:
            by_store.setdefault(lf_id, []).append(
                (str(r["rel_path"]), r["content_hash"], tags_by_media.get(int(r["id"]), []))
            )

    now = int(time.time() * 1000)
    for lf_id, entries in by_store.items():
        store = folder_stores[lf_id]
        conn_store = store.connect()
        try:
            with transaction(conn_store):
                for rel, ch, tag_entries in entries:
                    conn_store.execute("DELETE FROM file_tag WHERE rel_path = ?", (rel,))
                    for uid, name, color in tag_entries:
                        conn_store.execute(
                            "INSERT OR REPLACE INTO tag_def (uid, name, color) VALUES (?, ?, ?)",
                            (uid, name, color),
                        )
                        conn_store.execute(
                            "INSERT INTO file_tag (rel_path, content_hash, tag_id, added_at) VALUES (?, ?, ?, ?)",
                            (rel, ch, uid, now),
                        )
        finally:
            conn_store.close()


def restore_folder_store(
    conn: Connection,
    lf_id: int,
    store: FolderStore,
    *,
    media_ids: list[int] | None = None,
    create_missing_tags: bool = True,
) -> int:
    conn_store = store.connect()
    try:
        file_tags = conn_store.execute("SELECT rel_path, content_hash, tag_id FROM file_tag").fetchall()
        file_flags = conn_store.execute(
            "SELECT rel_path, content_hash, important FROM file_flag WHERE important != 0"
        ).fetchall()
        tag_defs = {
            str(r["uid"]): (str(r["name"]), r["color"])
            for r in conn_store.execute("SELECT uid, name, color FROM tag_def").fetchall()
        }
    finally:
        conn_store.close()

    if not file_tags and not file_flags:
        return 0

    if media_ids is not None:
        if not media_ids:
            return 0
        placeholders = ",".join("?" for _ in media_ids)
        media_rows = conn.execute(
            f"SELECT id, rel_path, content_hash, important FROM media "
            f"WHERE local_folder_id = ? AND status = 'ok' AND id IN ({placeholders})",
            (lf_id, *media_ids),
        ).fetchall()
    else:
        media_rows = conn.execute(
            "SELECT id, rel_path, content_hash, important FROM media WHERE local_folder_id = ? AND status = 'ok'",
            (lf_id,),
        ).fetchall()

    if not media_rows:
        return 0

    by_rel: dict[str, int] = {str(r["rel_path"]): int(r["id"]) for r in media_rows}
    by_hash: dict[str, list[int]] = {}
    imp_by_id: dict[int, int] = {}
    for r in media_rows:
        mid = int(r["id"])
        imp_by_id[mid] = int(r["important"])
        if r["content_hash"]:
            by_hash.setdefault(str(r["content_hash"]), []).append(mid)

    def _match(rel: str, ch: str | None) -> list[int]:
        hit = by_rel.get(rel)
        if hit is not None:
            return [hit]
        if ch and ch in by_hash:
            return by_hash[ch]
        return []

    uid_to_id = {str(r["uid"]): int(r["id"]) for r in conn.execute("SELECT id, uid FROM tag WHERE uid IS NOT NULL")}
    id_set = {int(r["id"]) for r in conn.execute("SELECT id FROM tag")}

    def _resolve_tag(stored_id: str) -> int | None:
        if stored_id in uid_to_id:
            return uid_to_id[stored_id]
        if stored_id in tag_defs and create_missing_tags:
            name, color = tag_defs[stored_id]
            existing = conn.execute(
                "SELECT id, uid FROM tag WHERE group_id IS NULL AND lower(name) = lower(?)",
                (name,),
            ).fetchone()
            if existing is not None:
                tid = int(existing["id"])
                uid_to_id[stored_id] = tid
                id_set.add(tid)
                return tid
            cur = conn.execute(
                "INSERT INTO tag (uid, name, group_id, color, implies_important, published) "
                "VALUES (?, ?, NULL, ?, 0, 0)",
                (stored_id, name, color),
            )
            tid = int(cur.lastrowid or 0)
            uid_to_id[stored_id] = tid
            id_set.add(tid)
            return tid
        if stored_id.isdigit():
            legacy_id = int(stored_id)
            if legacy_id in id_set:
                return legacy_id
        return None

    touched: set[int] = set()
    with transaction(conn):
        for ft in file_tags:
            targets = _match(str(ft["rel_path"]), ft["content_hash"])
            if not targets:
                continue
            tid = _resolve_tag(str(ft["tag_id"]))
            if tid is None:
                continue
            for mid in targets:
                cur = conn.execute("INSERT OR IGNORE INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, tid))
                if cur.rowcount:
                    touched.add(mid)
        for ff in file_flags:
            targets = _match(str(ff["rel_path"]), ff["content_hash"])
            for mid in targets:
                if not imp_by_id.get(mid):
                    conn.execute("UPDATE media SET important = 1 WHERE id = ?", (mid,))
                    imp_by_id[mid] = 1
                    touched.add(mid)

    if touched:
        recompute_importance(conn, sorted(touched))
    return len(touched)


def restore_all_folder_stores(conn: Connection, folder_stores: dict[int, FolderStore] | None) -> int:
    if not folder_stores:
        return 0
    restored = 0
    for lf_id, store in list(folder_stores.items()):
        restored += restore_folder_store(conn, lf_id, store)
    return restored


def assign_tags(
    conn: Connection,
    media_ids: list[int],
    tag_ids: list[int],
    folder_stores: dict[int, FolderStore] | None = None,
) -> None:
    if not media_ids or not tag_ids:
        return
    with transaction(conn):
        for tid in tag_ids:
            # Check if this tag belongs to an exclusive group
            tag_row = conn.execute(
                "SELECT t.group_id, g.exclusive FROM tag t LEFT JOIN tag_group g ON g.id = t.group_id WHERE t.id = ?",
                (tid,),
            ).fetchone()
            if tag_row and tag_row["exclusive"] and tag_row["group_id"]:
                gid = tag_row["group_id"]
                # Remove any existing tags from this exclusive group on these media
                placeholders = ",".join("?" for _ in media_ids)
                conn.execute(
                    f"""
                    DELETE FROM media_tag
                    WHERE media_id IN ({placeholders})
                      AND tag_id IN (SELECT id FROM tag WHERE group_id = ? AND id != ?)
                    """,
                    (*media_ids, gid, tid),
                )
            for mid in media_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO media_tag (media_id, tag_id) VALUES (?, ?)",
                    (mid, tid),
                )
    recompute_importance(conn, media_ids, folder_stores)
    sync_folder_tags(conn, media_ids, folder_stores)


def remove_tags(
    conn: Connection,
    media_ids: list[int],
    tag_ids: list[int],
    folder_stores: dict[int, FolderStore] | None = None,
) -> None:
    if not media_ids or not tag_ids:
        return
    with transaction(conn):
        for mid in media_ids:
            for tid in tag_ids:
                conn.execute("DELETE FROM media_tag WHERE media_id = ? AND tag_id = ?", (mid, tid))
    recompute_importance(conn, media_ids, folder_stores)
    sync_folder_tags(conn, media_ids, folder_stores)


def toggle_tag(
    conn: Connection,
    media_ids: list[int],
    tag_id: int,
    folder_stores: dict[int, FolderStore] | None = None,
) -> bool:
    if not media_ids:
        return False
    # If tag is on ALL media_ids, remove it; otherwise, add to all
    placeholders = ",".join("?" for _ in media_ids)
    count = conn.execute(
        f"SELECT count(*) FROM media_tag WHERE tag_id = ? AND media_id IN ({placeholders})",
        (tag_id, *media_ids),
    ).fetchone()[0]
    if count == len(media_ids):
        remove_tags(conn, media_ids, [tag_id], folder_stores)
        return False
    assign_tags(conn, media_ids, [tag_id], folder_stores)
    return True


def _important_views(conn: Connection) -> list[tuple[str, str, list[Any]]]:
    views: list[tuple[str, str, list[Any]]] = []
    for r in conn.execute("SELECT name, filter_rule FROM saved_view WHERE important = 1 ORDER BY name"):
        where, params = compile_query(r["filter_rule"], conn)
        views.append((str(r["name"]), where, params))
    return views


def recompute_importance(
    conn: Connection,
    media_ids: list[int] | None = None,
    folder_stores: dict[int, FolderStore] | None = None,
) -> None:
    subset = ""
    params: list[Any] = []
    if media_ids:
        subset = f"AND m.id IN ({','.join('?' for _ in media_ids)})"
        params.extend(media_ids)

    rows = conn.execute(
        f"""
        SELECT m.id, m.important, m.local_folder_id, m.rel_path, m.content_hash,
               (
                   SELECT f.rel_path FROM folder f
                   WHERE f.important = 1 AND f.source = m.source AND f.local_folder_id IS m.local_folder_id
                     AND (f.rel_path = '' OR substr(m.rel_path, 1, length(f.rel_path) + 1) = f.rel_path || '/')
                   ORDER BY length(f.rel_path) DESC LIMIT 1
               ) AS folder_path,
               (
                   SELECT f.name FROM folder f
                   WHERE f.important = 1 AND f.source = m.source AND f.local_folder_id IS m.local_folder_id
                     AND (f.rel_path = '' OR substr(m.rel_path, 1, length(f.rel_path) + 1) = f.rel_path || '/')
                   ORDER BY length(f.rel_path) DESC LIMIT 1
               ) AS folder_name,
               (
                   SELECT t.name FROM media_tag mt
                   JOIN tag t ON t.id = mt.tag_id
                   LEFT JOIN tag_group g ON g.id = t.group_id
                   WHERE mt.media_id = m.id AND (t.implies_important = 1 OR g.implies_important = 1)
                   ORDER BY t.name LIMIT 1
               ) AS tag_name
        FROM media m
        WHERE 1 = 1 {subset}
        """,
        tuple(params),
    ).fetchall()

    reasons: dict[int, str | None] = {}
    for r in rows:
        if r["important"]:
            reasons[int(r["id"])] = "Favorite directly"
        elif r["folder_path"] is not None:
            reasons[int(r["id"])] = f"Favorite via folder {r['folder_path'] or r['folder_name']}"
        elif r["tag_name"] is not None:
            reasons[int(r["id"])] = f"Favorite via tag {r['tag_name']}"
        else:
            reasons[int(r["id"])] = None

    for name, where, view_params in _important_views(conn):
        for v in conn.execute(f"SELECT m.id FROM media m WHERE ({where}) {subset}", (*view_params, *params)):
            mid = int(v[0])
            if mid in reasons and reasons[mid] is None:
                reasons[mid] = f"Favorite via saved view {name}"

    with transaction(conn):
        conn.executemany(
            "UPDATE media SET important_effective = ?, important_reason = ? WHERE id = ?",
            [(int(reason is not None), reason, mid) for mid, reason in reasons.items()],
        )

    if not folder_stores:
        return
    by_store: dict[int, list[tuple[str, str | None, int]]] = {}
    for r in rows:
        if r["local_folder_id"] in folder_stores:
            by_store.setdefault(r["local_folder_id"], []).append(
                (r["rel_path"], r["content_hash"], int(r["important"]))
            )
    for lf_id, flags in by_store.items():
        conn_store = folder_stores[lf_id].connect()
        try:
            with transaction(conn_store):
                conn_store.executemany(
                    "INSERT INTO file_flag (rel_path, content_hash, important) VALUES (?, ?, ?) "
                    "ON CONFLICT(rel_path) DO UPDATE SET content_hash = excluded.content_hash, "
                    "important = excluded.important",
                    flags,
                )
        finally:
            conn_store.close()


def set_media_important(
    conn: Connection,
    media_ids: list[int],
    important: bool,
    folder_stores: dict[int, FolderStore] | None = None,
) -> None:
    if not media_ids:
        return
    placeholders = ",".join("?" for _ in media_ids)
    with transaction(conn):
        conn.execute(
            f"UPDATE media SET important = ? WHERE id IN ({placeholders})",
            (int(important), *media_ids),
        )
    recompute_importance(conn, media_ids, folder_stores)


def set_folder_important(
    conn: Connection,
    folder_ids: list[int],
    important: bool,
    folder_stores: dict[int, FolderStore] | None = None,
) -> None:
    if not folder_ids:
        return
    placeholders = ",".join("?" for _ in folder_ids)
    with transaction(conn):
        conn.execute(
            f"UPDATE folder SET important = ? WHERE id IN ({placeholders})",
            (int(important), *folder_ids),
        )
    recompute_importance(conn, None, folder_stores)
