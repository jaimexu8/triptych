from __future__ import annotations

import contextlib
import datetime
import json
import logging
import re
import time
import uuid
from pathlib import PurePosixPath
from typing import Any

from triptych.catalog.db import Connection, natural_key, transaction
from triptych.contained import (
    SourceRoot,
    mkdir_contained,
    move_contained,
    rename_contained,
    restore_trash_contained,
    rmdir_contained,
    trash_contained,
)
from triptych.library import tags
from triptych.session import Services

log = logging.getLogger(__name__)


def generate_batch_id() -> str:
    return uuid.uuid4().hex[:12]


def log_action(
    conn: Connection,
    batch_id: str,
    action: str,
    media_id: int | None,
    folder_id: int | None,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    at: int | None = None,
) -> None:
    now = at or int(time.time() * 1000)
    cm = contextlib.nullcontext() if conn.in_transaction else transaction(conn)
    with cm:
        conn.execute(
            """
            INSERT INTO action_log (batch_id, action, media_id, folder_id, before_state, after_state, at, undone)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                batch_id,
                action,
                media_id,
                folder_id,
                json.dumps(before) if before is not None else None,
                json.dumps(after) if after is not None else None,
                now,
            ),
        )


def get_history(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT batch_id, action, count(*) AS item_count, max(at) AS at, min(undone) AS undone
        FROM action_log
        GROUP BY batch_id, action
        ORDER BY at DESC
        LIMIT 50
        """
    ).fetchall()
    return [
        {
            "batch_id": r["batch_id"],
            "action": r["action"],
            "item_count": r["item_count"],
            "at": r["at"],
            "undone": bool(r["undone"]),
        }
        for r in rows
    ]


def _get_media_source_root(services: Services, local_folder_id: int) -> SourceRoot:
    root = services.roots.get(local_folder_id)
    if not root:
        raise RuntimeError(f"local folder {local_folder_id} is not attached")
    return root


def create_folder(
    services: Services,
    parent_folder_id: int | None,
    name: str,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    clean_name = name.strip()
    if not clean_name or "/" in clean_name or clean_name in (".", ".."):
        raise ValueError("invalid folder name")

    conn = services.catalog.conn()
    if parent_folder_id is not None:
        p_row = conn.execute("SELECT * FROM folder WHERE id = ?", (parent_folder_id,)).fetchone()
        if not p_row:
            raise ValueError("parent folder not found")
        local_folder_id = p_row["local_folder_id"]
        rel_path = f"{p_row['rel_path']}/{clean_name}" if p_row["rel_path"] else clean_name
    else:
        # Default to first local folder
        first_lf = conn.execute("SELECT id FROM local_folder LIMIT 1").fetchone()
        if not first_lf:
            raise ValueError("no local folders available")
        local_folder_id = first_lf["id"]
        rel_path = clean_name

    root = _get_media_source_root(services, local_folder_id)
    mkdir_contained(root, rel_path)

    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO folder (source, local_folder_id, parent_id, rel_path, name, name_key)
            VALUES ('local', ?, ?, ?, ?, ?)
            """,
            (local_folder_id, parent_folder_id, rel_path, clean_name, natural_key(clean_name)),
        )
        rowid = cur.lastrowid
        if rowid is None:
            raise RuntimeError("could not insert folder")
        folder_id = int(rowid)

    log_action(
        conn,
        bid,
        "new_folder",
        None,
        folder_id,
        before=None,
        after={"folder_id": folder_id, "local_folder_id": local_folder_id, "rel_path": rel_path, "name": clean_name},
    )
    return {"batch_id": bid, "folder_id": folder_id, "rel_path": rel_path, "name": clean_name}


def rename_item(
    services: Services,
    media_id: int | None,
    folder_id: int | None,
    new_name: str,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    clean_name = new_name.strip()
    if not clean_name or "/" in clean_name or clean_name in (".", ".."):
        raise ValueError("invalid name")

    conn = services.catalog.conn()
    if media_id is not None:
        m = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        if not m:
            raise ValueError("media not found")
        old_name = m["name"]
        old_rel = m["rel_path"]
        ext = m["ext"]
        # If user omitted extension, keep existing extension
        if not clean_name.lower().endswith(f".{ext.lower()}"):
            clean_name = f"{clean_name}.{ext}"

        parent_p = PurePosixPath(old_rel).parent
        parent_rel = str(parent_p) if str(parent_p) != "." else ""
        new_rel = f"{parent_rel}/{clean_name}" if parent_rel else clean_name
        local_folder_id = m["local_folder_id"]
        root = _get_media_source_root(services, local_folder_id)

        rename_contained(root, old_rel, new_rel)

        with transaction(conn):
            conn.execute(
                "UPDATE media SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                (clean_name, natural_key(clean_name), new_rel, media_id),
            )
            log_action(
                conn,
                bid,
                "rename",
                media_id,
                None,
                before={
                    "media_id": media_id,
                    "name": old_name,
                    "rel_path": old_rel,
                    "local_folder_id": local_folder_id,
                },
                after={
                    "media_id": media_id,
                    "name": clean_name,
                    "rel_path": new_rel,
                    "local_folder_id": local_folder_id,
                },
            )

        # Update folder store
        store = services.folder_stores.get(local_folder_id)
        if store:
            s_conn = store.connect()
            try:
                with transaction(s_conn):
                    s_conn.execute("UPDATE file_tag SET rel_path = ? WHERE rel_path = ?", (new_rel, old_rel))
                    s_conn.execute("UPDATE file_flag SET rel_path = ? WHERE rel_path = ?", (new_rel, old_rel))
            finally:
                s_conn.close()

        return {"batch_id": bid, "media_id": media_id, "name": clean_name, "rel_path": new_rel}

    if folder_id is not None:
        f = conn.execute("SELECT * FROM folder WHERE id = ?", (folder_id,)).fetchone()
        if not f:
            raise ValueError("folder not found")
        old_name = f["name"]
        old_rel = f["rel_path"]
        parent_p = PurePosixPath(old_rel).parent
        parent_rel = str(parent_p) if str(parent_p) != "." else ""
        new_rel = f"{parent_rel}/{clean_name}" if parent_rel else clean_name
        local_folder_id = f["local_folder_id"]
        root = _get_media_source_root(services, local_folder_id)

        rename_contained(root, old_rel, new_rel)

        with transaction(conn):
            conn.execute(
                "UPDATE folder SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                (clean_name, natural_key(clean_name), new_rel, folder_id),
            )
            log_action(
                conn,
                bid,
                "rename",
                None,
                folder_id,
                before={
                    "folder_id": folder_id,
                    "name": old_name,
                    "rel_path": old_rel,
                    "local_folder_id": local_folder_id,
                },
                after={
                    "folder_id": folder_id,
                    "name": clean_name,
                    "rel_path": new_rel,
                    "local_folder_id": local_folder_id,
                },
            )
            # Update child folders and media rel_paths
            conn.execute(
                "UPDATE folder SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? AND rel_path LIKE ?",
                (new_rel, len(old_rel) + 1, local_folder_id, f"{old_rel}/%"),
            )
            conn.execute(
                "UPDATE media SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? AND rel_path LIKE ?",
                (new_rel, len(old_rel) + 1, local_folder_id, f"{old_rel}/%"),
            )

        log_action(
            conn,
            bid,
            "rename",
            None,
            folder_id,
            before={"folder_id": folder_id, "name": old_name, "rel_path": old_rel, "local_folder_id": local_folder_id},
            after={"folder_id": folder_id, "name": clean_name, "rel_path": new_rel, "local_folder_id": local_folder_id},
        )
        return {"batch_id": bid, "folder_id": folder_id, "name": clean_name, "rel_path": new_rel}

    raise ValueError("media_id or folder_id is required")


def _format_pattern(pattern: str, index: int, name: str, ext: str, mtime: int) -> str:
    # Pattern substitutions: {n}, {n:03}, {name}, {ext}, {date}
    dt = datetime.datetime.fromtimestamp(mtime / 1000, tz=datetime.UTC)
    date_str = dt.strftime("%Y%m%d")

    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key == "name":
            return name
        if key == "ext":
            return ext
        if key == "date":
            return date_str
        if key.startswith("n"):
            if ":" in key:
                _, spec = key.split(":", 1)
                try:
                    return format(index, spec)
                except ValueError:
                    return str(index)
            return str(index)
        return match.group(0)

    res = re.sub(r"\{([a-zA-Z0-9_:]+)\}", repl, pattern)
    # Ensure extension is present
    if not res.lower().endswith(f".{ext.lower()}"):
        res = f"{res}.{ext}"
    return res


def preview_batch_rename(conn: Connection, media_ids: list[int], pattern: str) -> list[dict[str, str]]:
    if not media_ids:
        return []
    placeholders = ",".join("?" for _ in media_ids)
    rows = conn.execute(
        f"SELECT id, name, ext, mtime FROM media WHERE id IN ({placeholders}) ORDER BY id",
        tuple(media_ids),
    ).fetchall()
    preview: list[dict[str, str]] = []
    for idx, r in enumerate(rows, start=1):
        full_name = r["name"]
        ext = r["ext"]
        base_name = full_name[: -(len(ext) + 1)] if full_name.lower().endswith(f".{ext.lower()}") else full_name
        new_name = _format_pattern(pattern, idx, base_name, ext, r["mtime"])
        preview.append({"id": str(r["id"]), "current": full_name, "new": new_name})
    return preview


def batch_rename(
    services: Services,
    media_ids: list[int],
    pattern: str,
    batch_id: str | None = None,
) -> list[dict[str, Any]]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    previews = preview_batch_rename(conn, media_ids, pattern)
    results: list[dict[str, Any]] = []
    for item in previews:
        mid = int(item["id"])
        res = rename_item(services, mid, None, item["new"], batch_id=bid)
        results.append(res)
    return results


def move_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    target_folder_id: int,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    target_f = conn.execute("SELECT * FROM folder WHERE id = ?", (target_folder_id,)).fetchone()
    if not target_f:
        raise ValueError("target folder not found")
    dst_lf_id = target_f["local_folder_id"]
    dst_root = _get_media_source_root(services, dst_lf_id)
    dst_folder_rel = target_f["rel_path"]

    # Move media
    for mid in media_ids:
        m = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not m:
            continue
        old_rel = m["rel_path"]
        old_folder_id = m["folder_id"]
        src_lf_id = m["local_folder_id"]
        src_root = _get_media_source_root(services, src_lf_id)
        filename = m["name"]
        new_rel = f"{dst_folder_rel}/{filename}" if dst_folder_rel else filename

        move_contained(src_root, old_rel, dst_root, new_rel)

        with transaction(conn):
            conn.execute(
                "UPDATE media SET folder_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                (target_folder_id, dst_lf_id, new_rel, mid),
            )
            log_action(
                conn,
                bid,
                "move",
                mid,
                None,
                before={"media_id": mid, "folder_id": old_folder_id, "local_folder_id": src_lf_id, "rel_path": old_rel},
                after={
                    "media_id": mid,
                    "folder_id": target_folder_id,
                    "local_folder_id": dst_lf_id,
                    "rel_path": new_rel,
                },
            )

        # Update folder stores
        if src_lf_id == dst_lf_id:
            store = services.folder_stores.get(src_lf_id)
            if store:
                s_conn = store.connect()
                try:
                    with transaction(s_conn):
                        s_conn.execute("UPDATE file_tag SET rel_path = ? WHERE rel_path = ?", (new_rel, old_rel))
                        s_conn.execute("UPDATE file_flag SET rel_path = ? WHERE rel_path = ?", (new_rel, old_rel))
                finally:
                    s_conn.close()

    # Move folders
    for fid in folder_ids:
        if fid == target_folder_id:
            continue
        f = conn.execute("SELECT * FROM folder WHERE id = ?", (fid,)).fetchone()
        if not f:
            continue
        old_rel = f["rel_path"]
        old_pid = f["parent_id"]
        src_lf_id = f["local_folder_id"]
        src_root = _get_media_source_root(services, src_lf_id)
        dirname = f["name"]
        new_rel = f"{dst_folder_rel}/{dirname}" if dst_folder_rel else dirname

        move_contained(src_root, old_rel, dst_root, new_rel)

        with transaction(conn):
            conn.execute(
                "UPDATE folder SET parent_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                (target_folder_id, dst_lf_id, new_rel, fid),
            )
            # Update child folders and media
            conn.execute(
                "UPDATE folder SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? AND rel_path LIKE ?",
                (new_rel, len(old_rel) + 1, src_lf_id, f"{old_rel}/%"),
            )
            conn.execute(
                "UPDATE media SET rel_path = ? || substr(rel_path, ?) WHERE local_folder_id = ? AND rel_path LIKE ?",
                (new_rel, len(old_rel) + 1, src_lf_id, f"{old_rel}/%"),
            )

        log_action(
            conn,
            bid,
            "move",
            None,
            fid,
            before={"folder_id": fid, "parent_id": old_pid, "local_folder_id": src_lf_id, "rel_path": old_rel},
            after={"folder_id": fid, "parent_id": target_folder_id, "local_folder_id": dst_lf_id, "rel_path": new_rel},
        )

    return {"batch_id": bid, "count": len(media_ids) + len(folder_ids)}


def trash_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()

    for mid in media_ids:
        m = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not m:
            continue
        lf_id = m["local_folder_id"]
        root = _get_media_source_root(services, lf_id)
        store = services.folder_stores.get(lf_id)
        if not store:
            raise RuntimeError(f"folder store {lf_id} not found")
        trash_dir = store.trash_dir
        rel = m["rel_path"]

        trash_name = trash_contained(root, rel, trash_dir)

        with transaction(conn):
            conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (mid,))
            log_action(
                conn,
                bid,
                "trash",
                mid,
                None,
                before={"media_id": mid, "rel_path": rel, "local_folder_id": lf_id, "trash_name": trash_name},
                after={"media_id": mid, "status": "missing"},
            )

    for fid in folder_ids:
        f = conn.execute("SELECT * FROM folder WHERE id = ?", (fid,)).fetchone()
        if not f:
            continue
        lf_id = f["local_folder_id"]
        root = _get_media_source_root(services, lf_id)
        store = services.folder_stores.get(lf_id)
        if not store:
            raise RuntimeError(f"folder store {lf_id} not found")
        trash_dir = store.trash_dir
        rel = f["rel_path"]

        trash_name = trash_contained(root, rel, trash_dir)

        with transaction(conn):
            conn.execute("DELETE FROM folder WHERE id = ?", (fid,))

        log_action(
            conn,
            bid,
            "trash",
            None,
            fid,
            before={"folder_id": fid, "rel_path": rel, "local_folder_id": lf_id, "trash_name": trash_name},
            after={"folder_id": fid, "status": "missing"},
        )

    return {"batch_id": bid, "count": len(media_ids) + len(folder_ids)}


def undo_batch(services: Services, batch_id: str) -> dict[str, Any]:
    conn = services.catalog.conn()
    entries = conn.execute(
        "SELECT * FROM action_log WHERE batch_id = ? AND undone = 0 ORDER BY id DESC",
        (batch_id,),
    ).fetchall()
    if not entries:
        return {"batch_id": batch_id, "restored": 0}

    restored = 0
    for e in entries:
        action = e["action"]
        before = json.loads(e["before_state"]) if e["before_state"] else None
        if action == "trash" and before:
            lf_id = before["local_folder_id"]
            root = _get_media_source_root(services, lf_id)
            store = services.folder_stores.get(lf_id)
            if not store:
                raise RuntimeError(f"folder store {lf_id} not found")
            trash_dir = store.trash_dir
            trash_name = before["trash_name"]
            orig_rel = before["rel_path"]

            restore_trash_contained(trash_dir, trash_name, root, orig_rel)

            if before.get("media_id"):
                with transaction(conn):
                    conn.execute("UPDATE media SET status = 'ok' WHERE id = ?", (before["media_id"],))
            restored += 1

        elif action == "rename" and before:
            lf_id = before["local_folder_id"]
            root = _get_media_source_root(services, lf_id)
            after = json.loads(e["after_state"]) if e["after_state"] else None
            if after:
                current_rel = after["rel_path"]
                prev_rel = before["rel_path"]
                prev_name = before["name"]
                rename_contained(root, current_rel, prev_rel)
                if before.get("media_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE media SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                            (prev_name, natural_key(prev_name), prev_rel, before["media_id"]),
                        )
                elif before.get("folder_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE folder SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                            (prev_name, natural_key(prev_name), prev_rel, before["folder_id"]),
                        )
                restored += 1

        elif action == "move" and before:
            after = json.loads(e["after_state"]) if e["after_state"] else None
            if after:
                curr_root = _get_media_source_root(services, after["local_folder_id"])
                prev_root = _get_media_source_root(services, before["local_folder_id"])
                move_contained(curr_root, after["rel_path"], prev_root, before["rel_path"])
                if before.get("media_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE media SET folder_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                            (before["folder_id"], before["local_folder_id"], before["rel_path"], before["media_id"]),
                        )
                elif before.get("folder_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE folder SET parent_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                            (before["parent_id"], before["local_folder_id"], before["rel_path"], before["folder_id"]),
                        )
                restored += 1

        elif action == "new_folder":
            after = json.loads(e["after_state"]) if e["after_state"] else None
            if after:
                root = _get_media_source_root(services, after["local_folder_id"])
                with contextlib.suppress(OSError):
                    rmdir_contained(root, after["rel_path"])
                with transaction(conn):
                    conn.execute("DELETE FROM folder WHERE id = ?", (after["folder_id"],))
                restored += 1

        elif action in ("tag", "untag", "bulk_tag") and before:
            mid = before["media_id"]
            prev_tags = before.get("tag_ids", [])
            with transaction(conn):
                conn.execute("DELETE FROM media_tag WHERE media_id = ?", (mid,))
                for tid in prev_tags:
                    conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, tid))
            tags.recompute_importance(conn, [mid], services.folder_stores)
            restored += 1

        elif action == "important" and before:
            mid = before["media_id"]
            prev_imp = before.get("important", False)
            tags.set_media_important(conn, [mid], prev_imp, services.folder_stores)
            restored += 1

    with transaction(conn):
        conn.execute("UPDATE action_log SET undone = 1 WHERE batch_id = ?", (batch_id,))

    return {"batch_id": batch_id, "restored": restored}


def undo_last(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    last = conn.execute("SELECT batch_id FROM action_log WHERE undone = 0 ORDER BY at DESC LIMIT 1").fetchone()
    if not last:
        return {"batch_id": None, "restored": 0}
    return undo_batch(services, last["batch_id"])


def redo_batch(services: Services, batch_id: str) -> dict[str, Any]:
    conn = services.catalog.conn()
    entries = conn.execute(
        "SELECT * FROM action_log WHERE batch_id = ? AND undone = 1 ORDER BY id ASC",
        (batch_id,),
    ).fetchall()
    if not entries:
        return {"batch_id": batch_id, "restored": 0}

    restored = 0
    for e in entries:
        action = e["action"]
        after = json.loads(e["after_state"]) if e["after_state"] else None
        before = json.loads(e["before_state"]) if e["before_state"] else None
        if action == "trash" and before:
            lf_id = before["local_folder_id"]
            root = _get_media_source_root(services, lf_id)
            store = services.folder_stores.get(lf_id)
            if not store:
                raise RuntimeError(f"folder store {lf_id} not found")
            trash_dir = store.trash_dir
            orig_rel = before["rel_path"]

            trash_contained(root, orig_rel, trash_dir)
            if before.get("media_id"):
                with transaction(conn):
                    conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (before["media_id"],))
            restored += 1

        elif action == "rename" and after:
            lf_id = after["local_folder_id"]
            root = _get_media_source_root(services, lf_id)
            prev_rel = before["rel_path"] if before else ""
            new_rel = after["rel_path"]
            new_name = after["name"]
            rename_contained(root, prev_rel, new_rel)
            if after.get("media_id"):
                with transaction(conn):
                    conn.execute(
                        "UPDATE media SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                        (new_name, natural_key(new_name), new_rel, after["media_id"]),
                    )
            elif after.get("folder_id"):
                with transaction(conn):
                    conn.execute(
                        "UPDATE folder SET name = ?, name_key = ?, rel_path = ? WHERE id = ?",
                        (new_name, natural_key(new_name), new_rel, after["folder_id"]),
                    )
            restored += 1

        elif action == "move" and after:
            curr_root = _get_media_source_root(services, before["local_folder_id"]) if before else None
            dst_root = _get_media_source_root(services, after["local_folder_id"])
            if curr_root and before:
                move_contained(curr_root, before["rel_path"], dst_root, after["rel_path"])
                if after.get("media_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE media SET folder_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                            (after["folder_id"], after["local_folder_id"], after["rel_path"], after["media_id"]),
                        )
                elif after.get("folder_id"):
                    with transaction(conn):
                        conn.execute(
                            "UPDATE folder SET parent_id = ?, local_folder_id = ?, rel_path = ? WHERE id = ?",
                            (after["parent_id"], after["local_folder_id"], after["rel_path"], after["folder_id"]),
                        )
                restored += 1

        elif action in ("tag", "untag", "bulk_tag") and after:
            mid = after["media_id"]
            next_tags = after.get("tag_ids", [])
            with transaction(conn):
                conn.execute("DELETE FROM media_tag WHERE media_id = ?", (mid,))
                for tid in next_tags:
                    conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, tid))
            tags.recompute_importance(conn, [mid], services.folder_stores)
            restored += 1

        elif action == "important" and after:
            mid = after["media_id"]
            next_imp = after.get("important", True)
            tags.set_media_important(conn, [mid], next_imp, services.folder_stores)
            restored += 1

    with transaction(conn):
        conn.execute("UPDATE action_log SET undone = 0 WHERE batch_id = ?", (batch_id,))

    return {"batch_id": batch_id, "restored": restored}


def redo_last(services: Services) -> dict[str, Any]:
    conn = services.catalog.conn()
    last = conn.execute("SELECT batch_id FROM action_log WHERE undone = 1 ORDER BY at ASC LIMIT 1").fetchone()
    if not last:
        return {"batch_id": None, "restored": 0}
    return redo_batch(services, last["batch_id"])


def undo_to(services: Services, target_batch_id: str) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    # Find timestamp of target_batch_id
    target = conn.execute("SELECT at FROM action_log WHERE batch_id = ?", (target_batch_id,)).fetchone()
    if not target:
        return []
    target_at = target["at"]
    # Get all un-undone batches from newest down to target_at
    batches = conn.execute(
        "SELECT DISTINCT batch_id FROM action_log WHERE undone = 0 AND at >= ? ORDER BY at DESC",
        (target_at,),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for b in batches:
        results.append(undo_batch(services, b["batch_id"]))
    return results
