from __future__ import annotations

import contextlib
import datetime
import functools
import json
import logging
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Concatenate, Literal

from triptych.catalog.db import Connection, natural_key, transaction
from triptych.contained import (
    SourceRoot,
    copy_contained,
    exists_contained,
    mkdir_contained,
    move_contained,
    open_contained,
    restore_trash_contained,
    rmdir_contained,
    trash_contained,
)
from triptych.library import tags
from triptych.session import Services

log = logging.getLogger(__name__)

State = dict[str, Any]
TagMode = Literal["assign", "remove", "toggle"]

_VERBS = {
    "tag": "Tag",
    "important": "Change importance of",
    "rename": "Rename",
    "move": "Move",
    "trash": "Trash",
    "new_folder": "Create",
    "copy": "Copy",
}


class SkipEntryError(Exception):
    pass


@dataclass
class _Pending:
    media: set[int] = field(default_factory=set[int])
    all_media: bool = False


def _serialized[**P, R](fn: Callable[Concatenate[Services, P], R]) -> Callable[Concatenate[Services, P], R]:
    @functools.wraps(fn)
    def run(services: Services, *args: P.args, **kwargs: P.kwargs) -> R:
        with services.edits:
            return fn(services, *args, **kwargs)

    return run


def generate_batch_id() -> str:
    return uuid.uuid4().hex[:12]


def log_action(
    conn: Connection,
    batch_id: str,
    action: str,
    media_id: int | None,
    folder_id: int | None,
    *,
    before: State | None = None,
    after: State | None = None,
    at: int | None = None,
) -> None:
    now = at or int(time.time() * 1000)
    cm = contextlib.nullcontext() if conn.in_transaction else transaction(conn)
    with cm:
        conn.execute("DELETE FROM action_log WHERE undone = 1")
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


def describe(action: str, count: int) -> str:
    noun = "folder" if action == "new_folder" else "item"
    return f"{_VERBS.get(action, action)} {count} {noun}{'' if count == 1 else 's'}"


def get_history(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT batch_id, action, count(*) AS item_count, max(at) AS at, min(undone) AS undone
        FROM action_log
        GROUP BY batch_id, action
        ORDER BY max(id) DESC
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
            "description": describe(str(r["action"]), int(r["item_count"])),
        }
        for r in rows
    ]


def _root(services: Services, local_folder_id: int) -> SourceRoot:
    root = services.roots.get(local_folder_id)
    if not root:
        raise RuntimeError(f"local folder {local_folder_id} is not attached")
    return root


_UNDER = "substr(rel_path, 1, ?) = ?"


def _under(rel: str) -> tuple[int, str]:
    return len(rel) + 1, f"{rel}/"


def _child_rel(parent_rel: str, name: str) -> str:
    return f"{parent_rel}/{name}" if parent_rel else name


def _parent_rel(rel: str) -> str:
    parent = str(PurePosixPath(rel).parent)
    return "" if parent == "." else parent


def _clean_name(name: str) -> str:
    clean = name.strip()
    if not clean or "/" in clean or clean in (".", ".."):
        raise ValueError("invalid name")
    return clean


@contextlib.contextmanager
def _store(services: Services, local_folder_id: int) -> Generator[Connection | None]:
    store = services.folder_stores.get(local_folder_id)
    if store is None:
        yield None
        return
    conn = store.connect()
    try:
        with transaction(conn):
            yield conn
    finally:
        conn.close()


def _relocate_store_rows(services: Services, src: State, dst: State, subtree: bool) -> None:
    old, new = src["rel_path"], dst["rel_path"]
    where = f"rel_path = ? OR {_UNDER}" if subtree else "rel_path = ?"
    args: tuple[str | int, ...] = (old, *_under(old)) if subtree else (old,)
    if src["local_folder_id"] == dst["local_folder_id"]:
        with _store(services, src["local_folder_id"]) as s:
            if s is not None:
                for table in ("file_tag", "file_flag"):
                    s.execute(
                        f"UPDATE {table} SET rel_path = ? || substr(rel_path, ?) WHERE {where}",
                        (new, len(old) + 1, *args),
                    )
        return
    with _store(services, src["local_folder_id"]) as s:
        if s is None:
            return
        tag_rows = [
            tuple(r)
            for r in s.execute(f"SELECT rel_path, content_hash, tag_id, added_at FROM file_tag WHERE {where}", args)
        ]
        flag_rows = [
            tuple(r) for r in s.execute(f"SELECT rel_path, content_hash, important FROM file_flag WHERE {where}", args)
        ]
        s.execute(f"DELETE FROM file_tag WHERE {where}", args)
        s.execute(f"DELETE FROM file_flag WHERE {where}", args)
    with _store(services, dst["local_folder_id"]) as d:
        if d is None:
            return
        d.executemany(
            "INSERT OR REPLACE INTO file_tag (rel_path, content_hash, tag_id, added_at) VALUES (?, ?, ?, ?)",
            [(new + str(r[0])[len(old) :], *r[1:]) for r in tag_rows],
        )
        d.executemany(
            "INSERT OR REPLACE INTO file_flag (rel_path, content_hash, important) VALUES (?, ?, ?)",
            [(new + str(r[0])[len(old) :], *r[1:]) for r in flag_rows],
        )


def _media_state(row: sqlite3.Row) -> State:
    return {
        "media_id": row["id"],
        "folder_id": row["folder_id"],
        "local_folder_id": row["local_folder_id"],
        "rel_path": row["rel_path"],
        "name": row["name"],
    }


def _folder_state(row: sqlite3.Row) -> State:
    return {
        "folder_id": row["id"],
        "parent_id": row["parent_id"],
        "local_folder_id": row["local_folder_id"],
        "rel_path": row["rel_path"],
        "name": row["name"],
    }


def _relocate(services: Services, src: State, dst: State) -> None:
    conn = services.catalog.conn()
    src_root = _root(services, src["local_folder_id"])
    dst_root = _root(services, dst["local_folder_id"])
    is_folder = "media_id" not in src
    move_contained(src_root, src["rel_path"], dst_root, dst["rel_path"])
    if is_folder:
        old, new = src["rel_path"], dst["rel_path"]
        conn.execute(
            "UPDATE folder SET parent_id = ?, local_folder_id = ?, rel_path = ?, name = ?, name_key = ? WHERE id = ?",
            (dst["parent_id"], dst["local_folder_id"], new, dst["name"], natural_key(dst["name"]), src["folder_id"]),
        )
        for table in ("folder", "media"):
            conn.execute(
                f"""
                UPDATE {table} SET local_folder_id = ?, rel_path = ? || substr(rel_path, ?)
                WHERE local_folder_id = ? AND {_UNDER}
                """,
                (dst["local_folder_id"], new, len(old) + 1, src["local_folder_id"], *_under(old)),
            )
    else:
        conn.execute(
            "UPDATE media SET folder_id = ?, local_folder_id = ?, rel_path = ?, name = ?, name_key = ? WHERE id = ?",
            (
                dst["folder_id"],
                dst["local_folder_id"],
                dst["rel_path"],
                dst["name"],
                natural_key(dst["name"]),
                src["media_id"],
            ),
        )
    _relocate_store_rows(services, src, dst, subtree=is_folder)


@_serialized
def create_folder(
    services: Services,
    parent_folder_id: int | None,
    name: str,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    clean = _clean_name(name)
    conn = services.catalog.conn()
    if parent_folder_id is not None:
        parent = conn.execute("SELECT * FROM folder WHERE id = ?", (parent_folder_id,)).fetchone()
        if not parent:
            raise ValueError("parent folder not found")
    else:
        parent = conn.execute(
            "SELECT * FROM folder WHERE parent_id IS NULL AND source = 'local' ORDER BY id LIMIT 1"
        ).fetchone()
        if not parent:
            raise ValueError("no local folders available")
    state: State = {
        "folder_id": None,
        "parent_id": parent["id"],
        "local_folder_id": parent["local_folder_id"],
        "rel_path": _child_rel(parent["rel_path"], clean),
        "name": clean,
    }
    with transaction(conn):
        state["folder_id"] = _make_folder(services, state)
        log_action(conn, bid, "new_folder", None, state["folder_id"], before=None, after=state)
    return {"batch_id": bid, "folder_id": state["folder_id"], "rel_path": state["rel_path"], "name": clean}


def _make_folder(services: Services, state: State) -> int:
    conn = services.catalog.conn()
    mkdir_contained(_root(services, state["local_folder_id"]), state["rel_path"])
    cur = conn.execute(
        """
        INSERT INTO folder (id, source, local_folder_id, parent_id, rel_path, name, name_key)
        VALUES (?, 'local', ?, ?, ?, ?, ?)
        """,
        (
            state["folder_id"],
            state["local_folder_id"],
            state["parent_id"],
            state["rel_path"],
            state["name"],
            natural_key(state["name"]),
        ),
    )
    if cur.lastrowid is None:
        raise RuntimeError("could not insert folder")
    return int(cur.lastrowid)


@_serialized
def rename_item(
    services: Services,
    media_id: int | None,
    folder_id: int | None,
    new_name: str,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    clean = _clean_name(new_name)
    conn = services.catalog.conn()
    if media_id is not None:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        if not row:
            raise ValueError("media not found")
        if not clean.lower().endswith(f".{row['ext'].lower()}"):
            clean = f"{clean}.{row['ext']}"
        before = _media_state(row)
    elif folder_id is not None:
        row = conn.execute("SELECT * FROM folder WHERE id = ?", (folder_id,)).fetchone()
        if not row:
            raise ValueError("folder not found")
        before = _folder_state(row)
    else:
        raise ValueError("media_id or folder_id is required")

    after = {**before, "name": clean, "rel_path": _child_rel(_parent_rel(before["rel_path"]), clean)}
    with transaction(conn):
        _relocate(services, before, after)
        log_action(conn, bid, "rename", media_id, folder_id, before=before, after=after)
    key = "media_id" if media_id is not None else "folder_id"
    return {"batch_id": bid, key: before[key], "name": clean, "rel_path": after["rel_path"]}


def _format_pattern(pattern: str, index: int, name: str, ext: str, mtime: int) -> str:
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
    if not res.lower().endswith(f".{ext.lower()}"):
        res = f"{res}.{ext}"
    return res


def preview_batch_rename(
    services: Services, media_ids: list[int], pattern: str, start: int = 1, step: int = 1
) -> list[dict[str, Any]]:
    if not media_ids:
        return []
    conn = services.catalog.conn()
    placeholders = ",".join("?" for _ in media_ids)
    rows = conn.execute(
        f"SELECT id, name, ext, mtime, local_folder_id, rel_path FROM media WHERE id IN ({placeholders})",
        tuple(media_ids),
    ).fetchall()
    order = {mid: i for i, mid in reversed(list(enumerate(media_ids)))}
    rows.sort(key=lambda r: order[int(r["id"])])
    sources = {(r["local_folder_id"], r["rel_path"]) for r in rows}
    claimed: set[tuple[int, str]] = set()
    preview: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        full_name, ext = r["name"], r["ext"]
        base = full_name[: -(len(ext) + 1)] if full_name.lower().endswith(f".{ext.lower()}") else full_name
        new_name = _format_pattern(pattern, start + idx * step, base, ext, r["mtime"])
        target = (r["local_folder_id"], _child_rel(_parent_rel(r["rel_path"]), new_name))
        error: str | None = None
        if "/" in new_name or new_name in (".", ".."):
            error = "Not a valid name"
        elif target in claimed:
            error = "Another file in this batch gets the same name"
        elif target not in sources and exists_contained(_root(services, r["local_folder_id"]), target[1]):
            error = "A file with this name already exists"
        elif target in sources and target != (r["local_folder_id"], r["rel_path"]):
            error = "Another file in this batch has this name now"
        claimed.add(target)
        preview.append(
            {"media_id": r["id"], "old_name": full_name, "new_name": new_name, "valid": error is None, "error": error}
        )
    return preview


@_serialized
def batch_rename(
    services: Services,
    media_ids: list[int],
    pattern: str,
    start: int = 1,
    step: int = 1,
) -> list[dict[str, Any]]:
    previews = preview_batch_rename(services, media_ids, pattern, start, step)
    invalid = next((p for p in previews if not p["valid"]), None)
    if invalid is not None:
        raise ValueError(f"{invalid['old_name']}: {invalid['error']}")
    bid = generate_batch_id()
    return [
        rename_item(services, p["media_id"], None, p["new_name"], batch_id=bid)
        for p in previews
        if p["new_name"] != p["old_name"]
    ]


def _check_target(conn: Connection, target: sqlite3.Row, folder_ids: list[int]) -> None:
    for fid in folder_ids:
        row = conn.execute("SELECT local_folder_id, rel_path FROM folder WHERE id = ?", (fid,)).fetchone()
        if row is None or row["local_folder_id"] != target["local_folder_id"]:
            continue
        rel = row["rel_path"]
        if target["rel_path"] == rel or target["rel_path"].startswith(f"{rel}/"):
            raise ValueError("a folder cannot go inside itself")


def _free_name(root: SourceRoot, parent_rel: str, name: str, is_dir: bool) -> str:
    if not exists_contained(root, _child_rel(parent_rel, name)):
        return name
    path = PurePosixPath(name)
    stem, suffix = (name, "") if is_dir or not path.suffix else (path.stem, path.suffix)
    n = 1
    while True:
        candidate = f"{stem} copy{suffix}" if n == 1 else f"{stem} copy {n}{suffix}"
        if not exists_contained(root, _child_rel(parent_rel, candidate)):
            return candidate
        n += 1


_MEDIA_COPY_COLUMNS = (
    "source, local_folder_id, folder_id, rel_path, name, name_key, content_hash, type, ext, width, height, "
    "duration_ms, size_bytes, mtime, taken_at, camera, status, error"
)


@dataclass(frozen=True)
class _Dest:
    folder_id: int
    local_folder_id: int
    root: SourceRoot


def _copy_media_row(conn: Connection, src_id: int, dest: _Dest, rel: str) -> int:
    name = PurePosixPath(rel).name
    with open_contained(dest.root, rel) as opened:
        mtime = opened.mtime_ms
    cur = conn.execute(
        f"""
        INSERT INTO media ({_MEDIA_COPY_COLUMNS})
        SELECT source, ?, ?, ?, ?, ?, content_hash, type, ext, width, height,
               duration_ms, size_bytes, ?, taken_at, camera, status, error
        FROM media WHERE id = ?
        """,
        (dest.local_folder_id, dest.folder_id, rel, name, natural_key(name), mtime, src_id),
    )
    new_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO media_tag (media_id, tag_id) SELECT ?, tag_id FROM media_tag WHERE media_id = ?", (new_id, src_id)
    )
    return new_id


@_serialized
def copy_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    target_folder_id: int,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    target = conn.execute("SELECT * FROM folder WHERE id = ?", (target_folder_id,)).fetchone()
    if not target:
        raise ValueError("target folder not found")
    _check_target(conn, target, folder_ids)
    dst_lf = target["local_folder_id"]
    dst_root = _root(services, dst_lf)
    dest = _Dest(target_folder_id, dst_lf, dst_root)
    created: list[int] = []
    copied = 0
    for mid in media_ids:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not row or row["status"] == "missing":
            continue
        name = _free_name(dst_root, target["rel_path"], row["name"], is_dir=False)
        rel = _child_rel(target["rel_path"], name)
        with transaction(conn):
            copy_contained(_root(services, row["local_folder_id"]), row["rel_path"], dst_root, rel)
            new_id = _copy_media_row(conn, mid, dest, rel)
            state = {
                "media_id": new_id,
                "local_folder_id": dst_lf,
                "rel_path": rel,
                "name": name,
                "status": row["status"],
            }
            log_action(conn, bid, "copy", new_id, None, before={"source_media_id": mid}, after=state)
        created.append(new_id)
        copied += 1
    for fid in folder_ids:
        row = conn.execute("SELECT * FROM folder WHERE id = ?", (fid,)).fetchone()
        if not row:
            continue
        name = _free_name(dst_root, target["rel_path"], row["name"], is_dir=True)
        rel = _child_rel(target["rel_path"], name)
        with transaction(conn):
            copy_contained(_root(services, row["local_folder_id"]), row["rel_path"], dst_root, rel)
            new_fid = _copy_folder_rows(conn, row, dest, rel, created)
            state = {
                "folder_id": new_fid,
                "parent_id": target_folder_id,
                "local_folder_id": dst_lf,
                "rel_path": rel,
                "name": name,
            }
            log_action(conn, bid, "copy", None, new_fid, before={"source_folder_id": fid}, after=state)
        copied += 1
    if created:
        tags.recompute_importance(conn, created, services.folder_stores)
        tags.sync_folder_tags(conn, created, services.folder_stores)
    return {"batch_id": bid, "count": copied}


def _copy_folder_rows(conn: Connection, src: sqlite3.Row, dest: _Dest, dst_rel: str, created: list[int]) -> int:
    src_lf, src_rel = src["local_folder_id"], src["rel_path"]
    folder_ids: dict[str, int] = {}
    subfolders = conn.execute(
        f"""
        SELECT rel_path, name FROM folder
        WHERE local_folder_id = ? AND (id = ? OR {_UNDER}) ORDER BY length(rel_path)
        """,
        (src_lf, src["id"], *_under(src_rel)),
    ).fetchall()
    for f in subfolders:
        rel = dst_rel + f["rel_path"][len(src_rel) :]
        parent = folder_ids.get(_parent_rel(rel), dest.folder_id)
        name = PurePosixPath(rel).name
        cur = conn.execute(
            """
            INSERT INTO folder (source, local_folder_id, parent_id, rel_path, name, name_key)
            VALUES ('local', ?, ?, ?, ?, ?)
            """,
            (dest.local_folder_id, parent, rel, name, natural_key(name)),
        )
        folder_ids[rel] = int(cur.lastrowid or 0)
    media = conn.execute(
        f"SELECT id, rel_path FROM media WHERE local_folder_id = ? AND status != 'missing' AND {_UNDER}",
        (src_lf, *_under(src_rel)),
    ).fetchall()
    for m in media:
        rel = dst_rel + m["rel_path"][len(src_rel) :]
        inner = _Dest(folder_ids[_parent_rel(rel)], dest.local_folder_id, dest.root)
        created.append(_copy_media_row(conn, m["id"], inner, rel))
    return folder_ids[dst_rel]


@_serialized
def move_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    target_folder_id: int,
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    target = conn.execute("SELECT * FROM folder WHERE id = ?", (target_folder_id,)).fetchone()
    if not target:
        raise ValueError("target folder not found")
    _check_target(conn, target, folder_ids)
    placement = {"local_folder_id": target["local_folder_id"]}
    moved = 0
    for mid in media_ids:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not row:
            continue
        before = _media_state(row)
        after = {
            **before,
            **placement,
            "folder_id": target_folder_id,
            "rel_path": _child_rel(target["rel_path"], row["name"]),
        }
        with transaction(conn):
            _relocate(services, before, after)
            log_action(conn, bid, "move", mid, None, before=before, after=after)
        moved += 1
    for fid in folder_ids:
        if fid == target_folder_id:
            continue
        row = conn.execute("SELECT * FROM folder WHERE id = ?", (fid,)).fetchone()
        if not row:
            continue
        before = _folder_state(row)
        after = {
            **before,
            **placement,
            "parent_id": target_folder_id,
            "rel_path": _child_rel(target["rel_path"], row["name"]),
        }
        with transaction(conn):
            _relocate(services, before, after)
            log_action(conn, bid, "move", None, fid, before=before, after=after)
        moved += 1
    return {"batch_id": bid, "count": moved}


def _subtree(conn: Connection, folder: sqlite3.Row) -> tuple[list[State], list[State]]:
    lf_id, rel = folder["local_folder_id"], folder["rel_path"]
    folders = conn.execute(
        f"""
        SELECT id, parent_id, local_folder_id, rel_path, name, important FROM folder
        WHERE local_folder_id = ? AND (id = ? OR {_UNDER})
        ORDER BY length(rel_path)
        """,
        (lf_id, folder["id"], *_under(rel)),
    ).fetchall()
    media = conn.execute(
        f"SELECT id, folder_id, status FROM media WHERE local_folder_id = ? AND {_UNDER}",
        (lf_id, *_under(rel)),
    ).fetchall()
    return [dict(r) for r in folders], [dict(r) for r in media]


def _trash_dir(services: Services, local_folder_id: int) -> Path:
    store = services.folder_stores.get(local_folder_id)
    if not store:
        raise RuntimeError(f"folder store {local_folder_id} not found")
    return store.trash_dir


def _send_to_trash(services: Services, state: State) -> str:
    conn = services.catalog.conn()
    name = trash_contained(
        _root(services, state["local_folder_id"]), state["rel_path"], _trash_dir(services, state["local_folder_id"])
    )
    if "media_id" in state:
        conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (state["media_id"],))
    else:
        ids = [m["id"] for m in state["media"]]
        conn.executemany("UPDATE media SET status = 'missing' WHERE id = ?", [(i,) for i in ids])
        conn.execute("DELETE FROM folder WHERE id = ?", (state["folder_id"],))
    return name


def _restore_from_trash(services: Services, state: State) -> None:
    conn = services.catalog.conn()
    restore_trash_contained(
        _trash_dir(services, state["local_folder_id"]),
        state["trash_name"],
        _root(services, state["local_folder_id"]),
        state["rel_path"],
    )
    if "media_id" in state:
        conn.execute("UPDATE media SET status = ? WHERE id = ?", (state["status"], state["media_id"]))
        return
    conn.executemany(
        """
        INSERT INTO folder (id, source, local_folder_id, parent_id, rel_path, name, name_key, important)
        VALUES (?, 'local', ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                f["id"],
                f["local_folder_id"],
                f["parent_id"],
                f["rel_path"],
                f["name"],
                natural_key(f["name"]),
                f["important"],
            )
            for f in state["folders"]
        ],
    )
    conn.executemany(
        "UPDATE media SET folder_id = ?, status = ? WHERE id = ?",
        [(m["folder_id"], m["status"], m["id"]) for m in state["media"]],
    )


@_serialized
def trash_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    batch_id: str | None = None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    trashed = 0
    for mid in media_ids:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not row or row["status"] == "missing":
            continue
        state = {**_media_state(row), "status": row["status"]}
        with transaction(conn):
            state["trash_name"] = _send_to_trash(services, state)
            log_action(conn, bid, "trash", mid, None, before=state, after={"media_id": mid, "status": "missing"})
        trashed += 1
    for fid in folder_ids:
        row = conn.execute("SELECT * FROM folder WHERE id = ?", (fid,)).fetchone()
        if not row:
            continue
        folders, media = _subtree(conn, row)
        state = {**_folder_state(row), "folders": folders, "media": media}
        with transaction(conn):
            state["trash_name"] = _send_to_trash(services, state)
            log_action(conn, bid, "trash", None, None, before=state, after={"folder_id": fid, "status": "missing"})
        trashed += 1
    return {"batch_id": bid, "count": trashed}


def _tag_sets(conn: Connection, media_ids: list[int]) -> dict[int, list[int]]:
    sets: dict[int, list[int]] = {mid: [] for mid in media_ids}
    placeholders = ",".join("?" for _ in media_ids)
    for r in conn.execute(
        f"SELECT media_id, tag_id FROM media_tag WHERE media_id IN ({placeholders}) ORDER BY tag_id",
        tuple(media_ids),
    ):
        sets[int(r["media_id"])].append(int(r["tag_id"]))
    return sets


@_serialized
def change_tags(services: Services, media_ids: list[int], tag_id: int, mode: TagMode) -> dict[str, Any]:
    conn = services.catalog.conn()
    stores = services.folder_stores
    if not media_ids:
        return {"batch_id": None, "assigned": False}
    before = _tag_sets(conn, media_ids)
    if mode == "toggle":
        assigned = tags.toggle_tag(conn, media_ids, tag_id, stores)
    elif mode == "assign":
        tags.assign_tags(conn, media_ids, [tag_id], stores)
        assigned = True
    else:
        tags.remove_tags(conn, media_ids, [tag_id], stores)
        assigned = False
    after = _tag_sets(conn, media_ids)
    changed = [mid for mid in media_ids if before[mid] != after[mid]]
    if not changed:
        return {"batch_id": None, "assigned": assigned}
    bid = generate_batch_id()
    with transaction(conn):
        for mid in changed:
            log_action(
                conn,
                bid,
                "tag",
                mid,
                None,
                before={"media_id": mid, "tag_ids": before[mid]},
                after={"media_id": mid, "tag_ids": after[mid]},
            )
    return {"batch_id": bid, "assigned": assigned}


def _set_tags(conn: Connection, media_id: int, tag_ids: list[int]) -> None:
    conn.execute("DELETE FROM media_tag WHERE media_id = ?", (media_id,))
    conn.executemany("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", [(media_id, t) for t in tag_ids])


@_serialized
def set_importance(
    services: Services,
    kind: Literal["media", "folder"],
    ids: list[int],
    important: bool,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    if not ids:
        return {"batch_id": None}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(f"SELECT id, important FROM {kind} WHERE id IN ({placeholders})", tuple(ids)).fetchall()
    changed = [int(r["id"]) for r in rows if bool(r["important"]) != important]
    if not changed:
        return {"batch_id": None}
    if kind == "media":
        tags.set_media_important(conn, changed, important, services.folder_stores)
    else:
        tags.set_folder_important(conn, changed, important, services.folder_stores)
    bid = generate_batch_id()
    key = f"{kind}_id"
    with transaction(conn):
        for i in changed:
            log_action(
                conn,
                bid,
                "important",
                i if kind == "media" else None,
                i if kind == "folder" else None,
                before={key: i, "important": not important},
                after={key: i, "important": important},
            )
    return {"batch_id": bid}


def _entry_name(conn: Connection, e: sqlite3.Row, state: State) -> str:
    if "name" in state:
        return str(state["name"])
    if state.get("media_id") is not None:
        row = conn.execute("SELECT name FROM media WHERE id = ?", (state["media_id"],)).fetchone()
        if row:
            return str(row["name"])
    if state.get("folder_id") is not None:
        row = conn.execute("SELECT name FROM folder WHERE id = ?", (state["folder_id"],)).fetchone()
        if row:
            return str(row["name"])
    return f"{e['action']} #{e['id']}"


def _apply(services: Services, e: sqlite3.Row, *, undo: bool, pending: _Pending) -> None:
    conn = services.catalog.conn()
    action = e["action"]
    before: State | None = json.loads(e["before_state"]) if e["before_state"] else None
    after: State | None = json.loads(e["after_state"]) if e["after_state"] else None
    target, current = (before, after) if undo else (after, before)

    if action in ("rename", "move") and target and current:
        _relocate(services, current, target)
    elif action == "trash" and before:
        if undo:
            _restore_from_trash(services, before)
        else:
            before["trash_name"] = _send_to_trash(services, before)
            conn.execute("UPDATE action_log SET before_state = ? WHERE id = ?", (json.dumps(before), e["id"]))
    elif action == "copy" and after:
        if undo:
            state = dict(after)
            if "media_id" not in state:
                row = conn.execute("SELECT * FROM folder WHERE id = ?", (after["folder_id"],)).fetchone()
                if row is None:
                    raise SkipEntryError("the copy is gone")
                state["folders"], state["media"] = _subtree(conn, row)
            elif conn.execute("SELECT status FROM media WHERE id = ?", (after["media_id"],)).fetchone() is None:
                raise SkipEntryError("the copy is gone")
            state["trash_name"] = _send_to_trash(services, state)
            conn.execute("UPDATE action_log SET after_state = ? WHERE id = ?", (json.dumps(state), e["id"]))
        else:
            _restore_from_trash(services, after)
    elif action == "new_folder" and after:
        if undo:
            try:
                rmdir_contained(_root(services, after["local_folder_id"]), after["rel_path"])
            except OSError as exc:
                raise SkipEntryError("the folder is no longer empty") from exc
            conn.execute("DELETE FROM folder WHERE id = ?", (after["folder_id"],))
        else:
            _make_folder(services, after)
    elif action == "tag" and target:
        _set_tags(conn, target["media_id"], target["tag_ids"])
        pending.media.add(int(target["media_id"]))
    elif action == "important" and target:
        if "media_id" in target:
            conn.execute("UPDATE media SET important = ? WHERE id = ?", (int(target["important"]), target["media_id"]))
            pending.media.add(int(target["media_id"]))
        else:
            conn.execute(
                "UPDATE folder SET important = ? WHERE id = ?", (int(target["important"]), target["folder_id"])
            )
            pending.all_media = True
    else:
        raise SkipEntryError(f"cannot {'undo' if undo else 'redo'} {action}")


def _run_batch(services: Services, batch_id: str, *, undo: bool) -> dict[str, Any]:
    conn = services.catalog.conn()
    entries = conn.execute(
        f"SELECT * FROM action_log WHERE batch_id = ? AND undone = ? ORDER BY id {'DESC' if undo else 'ASC'}",
        (batch_id, 0 if undo else 1),
    ).fetchall()
    if not entries:
        return {"batch_id": None, "action": None, "description": None, "restored": 0, "skipped": []}

    restored = 0
    skipped: list[dict[str, Any]] = []
    pending = _Pending()
    for e in entries:
        state: State = json.loads(e["before_state"] or e["after_state"] or "{}")
        try:
            with transaction(conn):
                _apply(services, e, undo=undo, pending=pending)
            restored += 1
        except (SkipEntryError, OSError, KeyError, sqlite3.IntegrityError) as exc:
            reason = str(exc) if isinstance(exc, SkipEntryError) else "it was changed elsewhere"
            log.info("skipping %s of action %s: %s", "undo" if undo else "redo", e["id"], exc)
            skipped.append({"name": _entry_name(conn, e, state), "reason": reason})

    if pending.all_media:
        tags.recompute_importance(conn, None, services.folder_stores)
    elif pending.media:
        tags.recompute_importance(conn, sorted(pending.media), services.folder_stores)
    if pending.media:
        tags.sync_folder_tags(conn, sorted(pending.media), services.folder_stores)
    with transaction(conn):
        conn.execute("UPDATE action_log SET undone = ? WHERE batch_id = ?", (1 if undo else 0, batch_id))
    action = str(entries[0]["action"])
    return {
        "batch_id": batch_id,
        "action": action,
        "description": describe(action, len(entries)),
        "restored": restored,
        "skipped": skipped,
    }


@_serialized
def undo_batch(services: Services, batch_id: str) -> dict[str, Any]:
    return _run_batch(services, batch_id, undo=True)


@_serialized
def redo_batch(services: Services, batch_id: str) -> dict[str, Any]:
    return _run_batch(services, batch_id, undo=False)


@_serialized
def undo_last(services: Services) -> dict[str, Any]:
    last = (
        services.catalog.conn()
        .execute("SELECT batch_id FROM action_log WHERE undone = 0 ORDER BY id DESC LIMIT 1")
        .fetchone()
    )
    return undo_batch(services, last["batch_id"] if last else "")


@_serialized
def redo_last(services: Services) -> dict[str, Any]:
    first = (
        services.catalog.conn()
        .execute("SELECT batch_id FROM action_log WHERE undone = 1 ORDER BY id ASC LIMIT 1")
        .fetchone()
    )
    return redo_batch(services, first["batch_id"] if first else "")


@_serialized
def undo_to(services: Services, target_batch_id: str) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    target = conn.execute("SELECT min(id) FROM action_log WHERE batch_id = ?", (target_batch_id,)).fetchone()
    if target is None or target[0] is None:
        return []
    batches = conn.execute(
        "SELECT batch_id FROM action_log WHERE undone = 0 AND id >= ? GROUP BY batch_id ORDER BY max(id) DESC",
        (target[0],),
    ).fetchall()
    return [undo_batch(services, b["batch_id"]) for b in batches]
