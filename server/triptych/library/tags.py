from __future__ import annotations

import secrets
from typing import Any, Literal

from triptych.catalog.db import Connection, transaction
from triptych.drive.shared import queue_definitions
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
        row = conn.execute("SELECT name, parent_id, implies_important FROM tag WHERE id = ?", (tag_id,)).fetchone()
        if row is None:
            raise ValueError("no such tag")
        old_name = str(row["name"])
        old_parent = row["parent_id"]
        old_implies = bool(row["implies_important"])
        if parent_id is not None:
            new_parent = parent_id if parent_id > 0 else None
        elif group_id is not None:
            new_parent = group_id if group_id > 0 else None
        else:
            new_parent = old_parent
        new_name = old_name if name is None else _clean_label(name)
        new_implies = old_implies if implies_important is None else bool(implies_important)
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
    if new_name != old_name or new_parent != old_parent or new_implies != old_implies:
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


def assign_tags(
    conn: Connection,
    media_ids: list[int],
    tag_ids: list[int],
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
    recompute_importance(conn, media_ids)


def remove_tags(
    conn: Connection,
    media_ids: list[int],
    tag_ids: list[int],
) -> None:
    if not media_ids or not tag_ids:
        return
    with transaction(conn):
        for mid in media_ids:
            for tid in tag_ids:
                conn.execute("DELETE FROM media_tag WHERE media_id = ? AND tag_id = ?", (mid, tid))
    recompute_importance(conn, media_ids)


def toggle_tag(
    conn: Connection,
    media_ids: list[int],
    tag_id: int,
) -> bool:
    if not media_ids:
        return False
    placeholders = ",".join("?" for _ in media_ids)
    count = conn.execute(
        f"SELECT count(*) FROM media_tag WHERE tag_id = ? AND media_id IN ({placeholders})",
        (tag_id, *media_ids),
    ).fetchone()[0]
    if count == len(media_ids):
        remove_tags(conn, media_ids, [tag_id])
        return False
    assign_tags(conn, media_ids, [tag_id])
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
) -> None:
    subset = ""
    params: list[Any] = []
    if media_ids:
        subset = f"AND m.id IN ({','.join('?' for _ in media_ids)})"
        params.extend(media_ids)

    rows = conn.execute(
        f"""
        SELECT m.id, m.source, m.important, m.important_effective, m.important_reason, m.rel_path
        FROM media m
        WHERE 1 = 1 {subset}
        """,
        tuple(params),
    ).fetchall()
    if not rows:
        return

    imp_folders: dict[str, list[tuple[str, str]]] = {}
    for fr in conn.execute(
        "SELECT source, rel_path, name FROM folder WHERE important = 1 ORDER BY length(rel_path) DESC"
    ).fetchall():
        imp_folders.setdefault(str(fr["source"]), []).append((str(fr["rel_path"]), str(fr["name"])))

    tag_rows = {
        int(tr["id"]): (tr["parent_id"], bool(tr["implies_important"]))
        for tr in conn.execute("SELECT id, parent_id, implies_important FROM tag").fetchall()
    }
    important_tag_ids: set[int] = set()
    for tid in tag_rows:
        cur: int | None = tid
        seen: set[int] = set()
        while cur is not None and cur not in seen and cur in tag_rows:
            seen.add(cur)
            pid, imp = tag_rows[cur]
            if imp:
                important_tag_ids.add(tid)
                break
            cur = pid

    tag_reason_by_media: dict[int, str] = {}
    if important_tag_ids:
        tag_marks = ",".join("?" for _ in important_tag_ids)
        tag_params: list[Any] = list(important_tag_ids)
        media_clause = ""
        if media_ids:
            media_clause = f"AND mt.media_id IN ({','.join('?' for _ in media_ids)})"
            tag_params.extend(media_ids)
        for tr in conn.execute(
            f"SELECT mt.media_id, t.name FROM media_tag mt JOIN tag t ON t.id = mt.tag_id "
            f"WHERE mt.tag_id IN ({tag_marks}) {media_clause} "
            f"ORDER BY mt.media_id, t.name",
            tuple(tag_params),
        ).fetchall():
            mid = int(tr["media_id"])
            if mid not in tag_reason_by_media:
                tag_reason_by_media[mid] = str(tr["name"])

    reasons: dict[int, str | None] = {}
    for r in rows:
        mid = int(r["id"])
        if r["important"]:
            reasons[mid] = "Favorite directly"
            continue
        folder_reason: str | None = None
        m_rel = str(r["rel_path"])
        for f_rel, f_name in imp_folders.get(str(r["source"]), ()):
            if f_rel == "" or m_rel.startswith(f"{f_rel}/"):
                folder_reason = f"Favorite via folder {f_rel or f_name}"
                break
        if folder_reason is not None:
            reasons[mid] = folder_reason
        elif mid in tag_reason_by_media:
            reasons[mid] = f"Favorite via tag {tag_reason_by_media[mid]}"
        else:
            reasons[mid] = None

    for name, where, view_params in _important_views(conn):
        for v in conn.execute(f"SELECT m.id FROM media m WHERE ({where}) {subset}", (*view_params, *params)):
            mid = int(v[0])
            if mid in reasons and reasons[mid] is None:
                reasons[mid] = f"Favorite via saved view {name}"

    updates = [
        (int(reason is not None), reason, int(r["id"]))
        for r in rows
        for reason in (reasons[int(r["id"])],)
        if int(reason is not None) != int(r["important_effective"]) or reason != r["important_reason"]
    ]
    if updates:
        with transaction(conn):
            conn.executemany(
                "UPDATE media SET important_effective = ?, important_reason = ? WHERE id = ?",
                updates,
            )


def set_media_important(
    conn: Connection,
    media_ids: list[int],
    important: bool,
) -> None:
    if not media_ids:
        return
    placeholders = ",".join("?" for _ in media_ids)
    with transaction(conn):
        conn.execute(
            f"UPDATE media SET important = ? WHERE id IN ({placeholders})",
            (int(important), *media_ids),
        )
    recompute_importance(conn, media_ids)


def set_folder_important(
    conn: Connection,
    folder_ids: list[int],
    important: bool,
) -> None:
    if not folder_ids:
        return
    placeholders = ",".join("?" for _ in folder_ids)
    with transaction(conn):
        conn.execute(
            f"UPDATE folder SET important = ? WHERE id IN ({placeholders})",
            (int(important), *folder_ids),
        )
    recompute_importance(conn)
