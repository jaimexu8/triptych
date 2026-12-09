from __future__ import annotations

import secrets
import time
from typing import Any, Literal

from triptych.catalog.db import Connection, transaction
from triptych.drive.shared import queue_definitions
from triptych.library.folder_store import FolderStore
from triptych.library.search_compiler import compile_query


def _ancestors(conn: Connection, tag_id: int) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = []
    cur: int | None = tag_id
    seen: set[int] = set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        row = conn.execute(
            "SELECT id, parent_id, name, color, exclusive, implies_important FROM tag WHERE id = ?",
            (cur,),
        ).fetchone()
        if row is None:
            break
        chain.append(dict(row))
        cur = row["parent_id"]
    return chain


def effective_tag_color(conn: Connection, tag_id: int) -> str | None:
    for row in _ancestors(conn, tag_id):
        if row["color"]:
            return str(row["color"])
    return None


def effective_implies_important(conn: Connection, tag_id: int) -> bool:
    return any(bool(row["implies_important"]) for row in _ancestors(conn, tag_id))


def get_tag_path(conn: Connection, tag_id: int) -> str:
    parts = [str(row["name"]) for row in _ancestors(conn, tag_id)]
    return "/".join(reversed(parts))


def _descendant_ids(conn: Connection, root_ids: list[int]) -> list[int]:
    if not root_ids:
        return []
    found = list(dict.fromkeys(root_ids))
    queue = list(found)
    while queue:
        pid = queue.pop(0)
        for r in conn.execute("SELECT id FROM tag WHERE parent_id = ?", (pid,)).fetchall():
            tid = int(r["id"])
            if tid not in found:
                found.append(tid)
                queue.append(tid)
    return found


def _direct_count(conn: Connection, tag_id: int) -> int:
    media = int(conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0])
    folder = int(conn.execute("SELECT count(*) FROM folder_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0])
    return media + folder


def _total_count(conn: Connection, tag_id: int) -> int:
    ids = _descendant_ids(conn, [tag_id])
    if not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    media = int(
        conn.execute(f"SELECT count(*) FROM media_tag WHERE tag_id IN ({placeholders})", tuple(ids)).fetchone()[0]
    )
    folder = int(
        conn.execute(f"SELECT count(*) FROM folder_tag WHERE tag_id IN ({placeholders})", tuple(ids)).fetchone()[0]
    )
    return media + folder


def get_tag_list(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, name, parent_id, color, exclusive, pinned_slot, implies_important, position
        FROM tag
        ORDER BY pinned_slot ASC NULLS LAST, position ASC, name COLLATE NOCASE ASC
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
                "parent_id": r["parent_id"],
                "color": effective_tag_color(conn, tag_id),
                "custom_color": r["color"],
                "exclusive": bool(r["exclusive"]),
                "pinned_slot": r["pinned_slot"],
                "implies_important": bool(r["implies_important"]),
                "position": r["position"],
                "direct_count": _direct_count(conn, tag_id),
                "total_count": _total_count(conn, tag_id),
                "media_count": _direct_count(conn, tag_id),
            }
        )
    return result


def get_tag_tree(conn: Connection) -> list[dict[str, Any]]:
    tags = get_tag_list(conn)
    nodes: dict[int, dict[str, Any]] = {}
    for t in tags:
        node = dict(t)
        node["children"] = []
        nodes[int(t["id"])] = node
    roots: list[dict[str, Any]] = []
    for node in nodes.values():
        pid = node["parent_id"]
        if pid and int(pid) in nodes:
            nodes[int(pid)]["children"].append(node)
        else:
            roots.append(node)
    return roots


def new_uid() -> str:
    return secrets.token_hex(5)


def _clean_label(name: str) -> str:
    clean = name.strip()
    if not clean or "/" in clean:
        raise ValueError("names can't be empty or contain /")
    return clean


def _check_unique_name(conn: Connection, name: str, own_id: int | None) -> None:
    clash = conn.execute(
        "SELECT 1 FROM tag WHERE lower(name) = lower(?) AND id IS NOT ?",
        (name, own_id),
    ).fetchone()
    if clash is not None:
        raise ValueError(f'"{name}" already exists')


def _assert_not_ancestor(conn: Connection, tag_id: int, new_parent: int | None) -> None:
    ancestor = new_parent
    while ancestor is not None:
        if ancestor == tag_id:
            raise ValueError("a tag can't go inside itself")
        row = conn.execute("SELECT parent_id FROM tag WHERE id = ?", (ancestor,)).fetchone()
        if row is None:
            break
        ancestor = row["parent_id"]


def create_tag(
    conn: Connection,
    name: str,
    *,
    parent_id: int | None = None,
    group_id: int | None = None,
    color: str | None = None,
    exclusive: bool = False,
    pinned_slot: int | None = None,
    implies_important: bool = False,
) -> int:
    clean = _clean_label(name)
    parent = parent_id if parent_id is not None else group_id
    parent = parent if parent and parent > 0 else None
    with transaction(conn):
        if parent is not None and conn.execute("SELECT 1 FROM tag WHERE id = ?", (parent,)).fetchone() is None:
            raise ValueError("no such parent tag")
        _check_unique_name(conn, clean, None)
        if pinned_slot is not None:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ?", (pinned_slot,))
        cur = conn.execute(
            "INSERT INTO tag (uid, name, parent_id, color, exclusive, pinned_slot, implies_important) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (new_uid(), clean, parent, color, int(exclusive), pinned_slot, int(implies_important)),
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
    parent_id: int | None = None,
    group_id: int | None = None,
    color: str | None = None,
    exclusive: bool | None = None,
    pinned_slot: int | None = None,
    implies_important: bool | None = None,
) -> None:
    with transaction(conn):
        row = conn.execute("SELECT name, parent_id FROM tag WHERE id = ?", (tag_id,)).fetchone()
        if row is None:
            raise ValueError("no such tag")
        if parent_id is not None:
            new_parent = parent_id if parent_id > 0 else None
        elif group_id is not None:
            new_parent = group_id if group_id > 0 else None
        else:
            new_parent = row["parent_id"]
        new_name = row["name"] if name is None else _clean_label(name)
        if new_parent is not None and conn.execute("SELECT 1 FROM tag WHERE id = ?", (new_parent,)).fetchone() is None:
            raise ValueError("no such parent tag")
        _assert_not_ancestor(conn, tag_id, new_parent)
        _check_unique_name(conn, new_name, tag_id)
        if pinned_slot is not None:
            conn.execute("UPDATE tag SET pinned_slot = NULL WHERE pinned_slot = ? AND id != ?", (pinned_slot, tag_id))
        conn.execute("UPDATE tag SET name = ?, parent_id = ? WHERE id = ?", (new_name, new_parent, tag_id))
        if color is not None:
            conn.execute("UPDATE tag SET color = ? WHERE id = ?", (color or None, tag_id))
        if exclusive is not None:
            conn.execute("UPDATE tag SET exclusive = ? WHERE id = ?", (int(exclusive), tag_id))
        if pinned_slot is not None:
            conn.execute(
                "UPDATE tag SET pinned_slot = ? WHERE id = ?",
                (pinned_slot if 1 <= pinned_slot <= 9 else None, tag_id),
            )
        if implies_important is not None:
            conn.execute("UPDATE tag SET implies_important = ? WHERE id = ?", (int(implies_important), tag_id))
        queue_definitions(conn)
    recompute_importance(conn)


def delete_tag(
    conn: Connection,
    tag_id: int,
    *,
    mode: Literal["reparent_children", "delete_children"] = "reparent_children",
) -> int:
    with transaction(conn):
        row = conn.execute("SELECT parent_id FROM tag WHERE id = ?", (tag_id,)).fetchone()
        if row is None:
            raise ValueError("no such tag")
        count = int(conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tag_id,)).fetchone()[0])
        if mode == "reparent_children":
            conn.execute("UPDATE tag SET parent_id = ? WHERE parent_id = ?", (row["parent_id"], tag_id))
        conn.execute("DELETE FROM tag WHERE id = ?", (tag_id,))
        queue_definitions(conn)
    recompute_importance(conn)
    return count


# Brief shims for old group callers / routes
def create_group(
    conn: Connection,
    name: str,
    *,
    parent_id: int | None = None,
    color: str | None = None,
    exclusive: bool = False,
    implies_important: bool = False,
) -> int:
    return create_tag(
        conn,
        name,
        parent_id=parent_id,
        color=color,
        exclusive=exclusive,
        implies_important=implies_important,
    )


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
    update_tag(
        conn,
        group_id,
        name=name,
        parent_id=parent_id,
        color=color,
        exclusive=exclusive,
        implies_important=implies_important,
    )


def delete_group(conn: Connection, group_id: int, delete_tags: bool = False) -> None:
    delete_tag(conn, group_id, mode="delete_children" if delete_tags else "reparent_children")


def get_group_list(conn: Connection) -> list[dict[str, Any]]:
    rows = get_tag_list(conn)
    return [
        {
            "id": r["id"],
            "parent_id": r["parent_id"],
            "name": r["name"],
            "color": r["custom_color"],
            "exclusive": r["exclusive"],
            "implies_important": r["implies_important"],
            "tag_count": sum(1 for c in rows if c["parent_id"] == r["id"]),
        }
        for r in rows
    ]


def merge_tags(conn: Connection, source_tag_id: int, target_tag_id: int) -> int:
    with transaction(conn):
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
        conn.execute("UPDATE tag SET parent_id = ? WHERE parent_id = ?", (target_tag_id, source_tag_id))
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
        SELECT t.id, t.name, t.parent_id, t.color, t.pinned_slot, t.implies_important,
               p.name AS parent_name, p.exclusive AS parent_exclusive
        FROM tag t
        LEFT JOIN tag p ON p.id = t.parent_id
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
                "parent_id": r["parent_id"],
                "path": get_tag_path(conn, int(r["id"])),
                "group_id": r["parent_id"],
                "group_name": r["parent_name"],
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
        SELECT t.id, t.name, t.parent_id, t.pinned_slot, t.implies_important,
               p.name AS parent_name, p.exclusive AS parent_exclusive
        FROM media_tag mt
        JOIN tag t ON t.id = mt.tag_id
        LEFT JOIN tag p ON p.id = t.parent_id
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
            "parent_id": r["parent_id"],
            "group_id": r["parent_id"],
            "group_name": r["parent_name"],
            "exclusive": bool(r["parent_exclusive"]),
            "color": effective_tag_color(conn, int(r["id"])),
            "pinned_slot": r["pinned_slot"],
            "implies_important": effective_implies_important(conn, int(r["id"])),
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


def _clear_exclusive_siblings(
    conn: Connection, table: Literal["media_tag", "folder_tag"], key: str, ids: list[int], tag_id: int
) -> None:
    parent = conn.execute(
        "SELECT t.parent_id, p.exclusive FROM tag t LEFT JOIN tag p ON p.id = t.parent_id WHERE t.id = ?",
        (tag_id,),
    ).fetchone()
    if not parent or not parent["exclusive"] or not parent["parent_id"]:
        return
    placeholders = ",".join("?" for _ in ids)
    conn.execute(
        f"""
        DELETE FROM {table}
        WHERE {key} IN ({placeholders})
          AND tag_id IN (SELECT id FROM tag WHERE parent_id = ? AND id != ?)
        """,
        (*ids, parent["parent_id"], tag_id),
    )


def assign_folder_tags(conn: Connection, folder_ids: list[int], tag_ids: list[int]) -> None:
    if not folder_ids or not tag_ids:
        return
    with transaction(conn):
        for tid in tag_ids:
            _clear_exclusive_siblings(conn, "folder_tag", "folder_id", folder_ids, tid)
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
                "SELECT id, uid FROM tag WHERE lower(name) = lower(?)",
                (name,),
            ).fetchone()
            if existing is not None:
                tid = int(existing["id"])
                uid_to_id[stored_id] = tid
                id_set.add(tid)
                return tid
            cur = conn.execute(
                "INSERT INTO tag (uid, name, parent_id, color, implies_important, published) "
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
            _clear_exclusive_siblings(conn, "media_tag", "media_id", media_ids, tid)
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
               ) AS folder_name
        FROM media m
        WHERE 1 = 1 {subset}
        """,
        tuple(params),
    ).fetchall()

    reasons: dict[int, str | None] = {}
    for r in rows:
        mid = int(r["id"])
        if r["important"]:
            reasons[mid] = "Favorite directly"
        elif r["folder_path"] is not None:
            reasons[mid] = f"Favorite via folder {r['folder_path'] or r['folder_name']}"
        else:
            tag_name = None
            for tr in conn.execute(
                "SELECT mt.tag_id, t.name FROM media_tag mt JOIN tag t ON t.id = mt.tag_id "
                "WHERE mt.media_id = ? ORDER BY t.name",
                (mid,),
            ).fetchall():
                if effective_implies_important(conn, int(tr["tag_id"])):
                    tag_name = str(tr["name"])
                    break
            reasons[mid] = f"Favorite via tag {tag_name}" if tag_name else None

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
