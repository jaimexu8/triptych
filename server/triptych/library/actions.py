from __future__ import annotations

import contextlib
import datetime
import functools
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import uuid
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Concatenate, Literal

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
    write_contained,
)
from triptych.drive.outbox import enqueue, pending_id
from triptych.drive.projects_shared import queue_project, queue_project_delete
from triptych.drive.props import IMPORTANT_KEY, encode_tags
from triptych.drive.shared import uids_for
from triptych.library import tags
from triptych.library.indexer import PathEvent
from triptych.media import convert
from triptych.media.formats import classify, ext_of
from triptych.media.probe import ProbeError, probe_image_stream, probe_pdf_stream

if TYPE_CHECKING:
    from triptych.config import Config
    from triptych.session import Services

log = logging.getLogger(__name__)

State = dict[str, Any]
TagMode = Literal["assign", "remove", "toggle"]

_VERBS = {
    "tag": "Tag",
    "important": "Change favorite on",
    "rename": "Rename",
    "move": "Move",
    "trash": "Trash",
    "new_folder": "Create",
    "copy": "Copy",
    "upload": "Upload",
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
            result = fn(services, *args, **kwargs)
        if services.drive_poller is not None:
            services.drive_poller.poke()
        return result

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


def _row_state(row: sqlite3.Row) -> State:
    return dict(zip(row.keys(), tuple(row), strict=True))


def project_snapshot(conn: Connection, project_id: int) -> State | None:
    row = conn.execute("SELECT * FROM project WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        return None

    def rows(sql: str) -> list[State]:
        return [_row_state(r) for r in conn.execute(sql, (project_id,))]

    return {
        "project_id": project_id,
        "name": row["name"],
        "project": _row_state(row),
        "slides": rows("SELECT * FROM slide WHERE project_id = ? ORDER BY position"),
        "panels": rows(
            "SELECT pa.* FROM panel pa JOIN slide s ON s.id = pa.slide_id WHERE s.project_id = ? ORDER BY pa.id"
        ),
        "tray": rows(
            "SELECT t.* FROM slide_tray t JOIN slide s ON s.id = t.slide_id WHERE s.project_id = ? ORDER BY t.id"
        ),
        "clips": rows(
            "SELECT c.* FROM clip c JOIN panel pa ON pa.id = c.panel_id JOIN slide s ON s.id = pa.slide_id "
            "WHERE s.project_id = ? ORDER BY c.id"
        ),
    }


def log_project_edit(conn: Connection, before: State | None, after: State | None) -> str:
    bid = generate_batch_id()
    log_action(conn, bid, "project_edit", None, None, before=before, after=after)
    return bid


def _insert_rows(conn: Connection, table: str, rows: list[State], *, upsert: bool = False) -> None:
    if not rows:
        return
    cols = list(rows[0])
    conflict = ""
    if upsert:
        conflict = " ON CONFLICT (id) DO UPDATE SET " + ", ".join(f"{c} = excluded.{c}" for c in cols if c != "id")
    conn.executemany(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}){conflict}",
        [tuple(r[c] for c in cols) for r in rows],
    )


def _restore_project(conn: Connection, project_id: int, state: State | None) -> None:
    if state is None:
        uid = conn.execute("SELECT uid FROM project WHERE id = ?", (project_id,)).fetchone()
        conn.execute("DELETE FROM project WHERE id = ?", (project_id,))
        queue_project_delete(conn, str(uid["uid"]) if uid and uid["uid"] else None)
        return
    panels: list[State] = state["panels"]
    tray: list[State] = state["tray"]
    clips: list[State] = state.get("clips", [])
    referenced = sorted({int(r["media_id"]) for r in [*panels, *tray, *clips] if r["media_id"] is not None})
    alive = {
        int(r["id"])
        for r in conn.execute(
            "SELECT id FROM media WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(referenced),)
        )
    }
    _insert_rows(conn, "project", [state["project"]], upsert=True)
    conn.execute("DELETE FROM slide WHERE project_id = ?", (project_id,))
    _insert_rows(conn, "slide", state["slides"])
    _insert_rows(conn, "panel", [{**r, "media_id": r["media_id"] if r["media_id"] in alive else None} for r in panels])
    _insert_rows(conn, "slide_tray", [r for r in tray if r["media_id"] in alive])
    _insert_rows(conn, "clip", [{**r, "media_id": r["media_id"] if r["media_id"] in alive else None} for r in clips])
    conn.execute("UPDATE project SET updated_at = ?, published = 0 WHERE id = ?", (int(time.time() * 1000), project_id))
    queue_project(conn, project_id)


def describe(action: str, count: int) -> str:
    if action == "project_edit":
        return "Edit project"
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
        tag_ids_moved = sorted({str(r[2]) for r in tag_rows})
        tag_defs: list[tuple[object, ...]] = []
        if tag_ids_moved:
            marks = ",".join("?" for _ in tag_ids_moved)
            tag_defs = [
                tuple(r)
                for r in s.execute(f"SELECT uid, name, color FROM tag_def WHERE uid IN ({marks})", tuple(tag_ids_moved))
            ]
        s.execute(f"DELETE FROM file_tag WHERE {where}", args)
        s.execute(f"DELETE FROM file_flag WHERE {where}", args)
    with _store(services, dst["local_folder_id"]) as d:
        if d is None:
            return
        if tag_defs:
            d.executemany("INSERT OR REPLACE INTO tag_def (uid, name, color) VALUES (?, ?, ?)", tag_defs)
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
        "source": row["source"],
        "local_folder_id": row["local_folder_id"],
        "drive_id": row["drive_file_id"],
        "rel_path": row["rel_path"],
        "name": row["name"],
    }


def _folder_state(row: sqlite3.Row) -> State:
    return {
        "folder_id": row["id"],
        "parent_id": row["parent_id"],
        "source": row["source"],
        "local_folder_id": row["local_folder_id"],
        "drive_id": row["drive_folder_id"],
        "rel_path": row["rel_path"],
        "name": row["name"],
    }


def _on_drive(state: State) -> bool:
    return state.get("source") == "drive"


def _drive_folder_id(conn: Connection, folder_id: int | None) -> str:
    row = conn.execute("SELECT drive_folder_id FROM folder WHERE id = ? AND source = 'drive'", (folder_id,)).fetchone()
    if row is None or row["drive_folder_id"] is None:
        raise ValueError("not a Google Drive folder")
    return str(row["drive_folder_id"])


def _drive_name_taken(
    conn: Connection, folder_id: int, name: str, *, own_media: int | None = None, own_folder: int | None = None
) -> bool:
    media = conn.execute(
        "SELECT 1 FROM media WHERE folder_id = ? AND name = ? AND status != 'missing' AND id IS NOT ?",
        (folder_id, name, own_media),
    ).fetchone()
    folder = conn.execute(
        "SELECT 1 FROM folder WHERE parent_id = ? AND name = ? AND id IS NOT ?", (folder_id, name, own_folder)
    ).fetchone()
    return media is not None or folder is not None


def _relocate(services: Services, src: State, dst: State) -> None:
    conn = services.catalog.conn()
    is_folder = "media_id" not in src
    drive_parent: str | None = None
    if _on_drive(src):
        drive_parent = _queue_drive_relocate(conn, src, dst, is_folder)
    else:
        move_contained(
            _root(services, src["local_folder_id"]),
            src["rel_path"],
            _root(services, dst["local_folder_id"]),
            dst["rel_path"],
        )
    source = src.get("source", "local")
    if is_folder:
        old, new = src["rel_path"], dst["rel_path"]
        conn.execute(
            """
            UPDATE folder SET parent_id = ?, local_folder_id = ?, rel_path = ?, name = ?, name_key = ?,
                drive_parent_id = COALESCE(?, drive_parent_id)
            WHERE id = ?
            """,
            (
                dst["parent_id"],
                dst["local_folder_id"],
                new,
                dst["name"],
                natural_key(dst["name"]),
                drive_parent,
                src["folder_id"],
            ),
        )
        for table in ("folder", "media"):
            conn.execute(
                f"""
                UPDATE {table} SET local_folder_id = ?, rel_path = ? || substr(rel_path, ?)
                WHERE source = ? AND local_folder_id IS ? AND {_UNDER}
                """,
                (dst["local_folder_id"], new, len(old) + 1, source, src["local_folder_id"], *_under(old)),
            )
    else:
        conn.execute(
            """
            UPDATE media SET folder_id = ?, local_folder_id = ?, rel_path = ?, name = ?, name_key = ?,
                drive_parent_id = COALESCE(?, drive_parent_id)
            WHERE id = ?
            """,
            (
                dst["folder_id"],
                dst["local_folder_id"],
                dst["rel_path"],
                dst["name"],
                natural_key(dst["name"]),
                drive_parent,
                src["media_id"],
            ),
        )
    if not _on_drive(src):
        _relocate_store_rows(services, src, dst, subtree=is_folder)


def _queue_drive_relocate(conn: Connection, src: State, dst: State, is_folder: bool) -> str:
    parent_key = "parent_id" if is_folder else "folder_id"
    new_parent = _drive_folder_id(conn, dst[parent_key])
    own = {"own_folder": src["folder_id"]} if is_folder else {"own_media": src["media_id"]}
    if _drive_name_taken(conn, dst[parent_key], dst["name"], **own):
        raise FileExistsError(f"Destination already exists: {dst['name']}")
    if dst["name"] != src["name"]:
        enqueue(conn, "rename", target=src["drive_id"], name=dst["name"])
    if dst[parent_key] != src[parent_key]:
        enqueue(
            conn, "move", target=src["drive_id"], parent=new_parent, old_parent=_drive_folder_id(conn, src[parent_key])
        )
    return new_parent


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
        "source": parent["source"],
        "local_folder_id": parent["local_folder_id"],
        "drive_id": pending_id() if parent["source"] == "drive" else None,
        "rel_path": _child_rel(parent["rel_path"], clean),
        "name": clean,
    }
    with transaction(conn):
        state["folder_id"] = _make_folder(services, state)
        log_action(conn, bid, "new_folder", None, state["folder_id"], before=None, after=state)
    return {"batch_id": bid, "folder_id": state["folder_id"], "rel_path": state["rel_path"], "name": clean}


def ensure_folder(services: Services, parent_folder_id: int, name: str) -> int:
    conn = services.catalog.conn()
    existing = conn.execute(
        "SELECT id FROM folder WHERE parent_id = ? AND name = ? ORDER BY id LIMIT 1", (parent_folder_id, name)
    ).fetchone()
    if existing is not None:
        return int(existing["id"])
    parent = conn.execute("SELECT * FROM folder WHERE id = ?", (parent_folder_id,)).fetchone()
    if parent is None:
        raise ValueError("parent folder not found")
    state: State = {
        "folder_id": None,
        "parent_id": parent["id"],
        "source": parent["source"],
        "local_folder_id": parent["local_folder_id"],
        "drive_id": pending_id() if parent["source"] == "drive" else None,
        "rel_path": _child_rel(parent["rel_path"], name),
        "name": name,
    }
    with transaction(conn):
        return _make_folder(services, state)


def free_folder_name(services: Services, parent_folder_id: int, name: str) -> str:
    conn = services.catalog.conn()
    parent = conn.execute("SELECT * FROM folder WHERE id = ?", (parent_folder_id,)).fetchone()
    if parent is None:
        raise ValueError("parent folder not found")
    if parent["source"] == "drive":
        return free_drive_name(conn, parent_folder_id, name, True, set())
    root = _root(services, int(parent["local_folder_id"]))
    return _free_name(lambda n: exists_contained(root, _child_rel(parent["rel_path"], n)), name, is_dir=True)


def free_drive_name(conn: Connection, folder_id: int, name: str, is_dir: bool, also_taken: set[str]) -> str:
    return _free_name(lambda n: n in also_taken or _drive_name_taken(conn, folder_id, n), name, is_dir)


def _make_folder(services: Services, state: State, *, recreate: bool = False) -> int:
    conn = services.catalog.conn()
    drive_parent: str | None = None
    if _on_drive(state):
        drive_parent = _drive_folder_id(conn, state["parent_id"])
        if _drive_name_taken(conn, state["parent_id"], state["name"]):
            raise FileExistsError(f"Destination already exists: {state['name']}")
        if recreate:
            enqueue(conn, "untrash", target=state["drive_id"])
        else:
            enqueue(conn, "new_folder", created=state["drive_id"], parent=drive_parent, name=state["name"])
    else:
        mkdir_contained(_root(services, state["local_folder_id"]), state["rel_path"])
    cur = conn.execute(
        """
        INSERT INTO folder (id, source, local_folder_id, drive_folder_id, drive_parent_id, parent_id, rel_path,
                            name, name_key)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            state["folder_id"],
            state.get("source", "local"),
            state["local_folder_id"],
            state.get("drive_id"),
            drive_parent,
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


def _exists(services: Services, row: sqlite3.Row, name: str, rel: str) -> bool:
    if row["source"] == "drive":
        return _drive_name_taken(services.catalog.conn(), row["folder_id"], name)
    return exists_contained(_root(services, row["local_folder_id"]), rel)


def preview_batch_rename(
    services: Services, media_ids: list[int], pattern: str, start: int = 1, step: int = 1
) -> list[dict[str, Any]]:
    if not media_ids:
        return []
    conn = services.catalog.conn()
    placeholders = ",".join("?" for _ in media_ids)
    rows = conn.execute(
        f"SELECT id, name, ext, mtime, source, folder_id, local_folder_id, rel_path FROM media "
        f"WHERE id IN ({placeholders})",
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
        elif target not in sources and _exists(services, r, new_name, target[1]):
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
    *,
    batch_id: str | None = None,
) -> list[dict[str, Any]]:
    previews = preview_batch_rename(services, media_ids, pattern, start, step)
    invalid = next((p for p in previews if not p["valid"]), None)
    if invalid is not None:
        raise ValueError(f"{invalid['old_name']}: {invalid['error']}")
    bid = batch_id or generate_batch_id()
    return [
        rename_item(services, p["media_id"], None, p["new_name"], batch_id=bid)
        for p in previews
        if p["new_name"] != p["old_name"]
    ]


def _check_target(conn: Connection, target: sqlite3.Row, media_ids: list[int], folder_ids: list[int]) -> None:
    for table, ids in (("media", media_ids), ("folder", folder_ids)):
        for item in ids:
            row = conn.execute(f"SELECT source FROM {table} WHERE id = ?", (item,)).fetchone()
            if row is not None and row["source"] != target["source"]:
                raise ValueError("Moving between Google Drive and local folders isn't supported yet")
    for fid in folder_ids:
        row = conn.execute("SELECT source, local_folder_id, rel_path FROM folder WHERE id = ?", (fid,)).fetchone()
        if row is None or row["source"] != target["source"] or row["local_folder_id"] != target["local_folder_id"]:
            continue
        rel = row["rel_path"]
        if target["rel_path"] == rel or target["rel_path"].startswith(f"{rel}/"):
            raise ValueError("a folder cannot go inside itself")


def _free_name(taken: Callable[[str], bool], name: str, is_dir: bool) -> str:
    if not taken(name):
        return name
    path = PurePosixPath(name)
    stem, suffix = (name, "") if is_dir or not path.suffix else (path.stem, path.suffix)
    n = 1
    while True:
        candidate = f"{stem} copy{suffix}" if n == 1 else f"{stem} copy {n}{suffix}"
        if not taken(candidate):
            return candidate
        n += 1


_MEDIA_COPY_COLUMNS = (
    "source, local_folder_id, folder_id, rel_path, name, name_key, content_hash, type, ext, width, height, "
    "duration_ms, size_bytes, mtime, taken_at, camera, status, error, drive_file_id, drive_parent_id, "
    "sync_state, has_drive_thumb"
)


@dataclass(frozen=True)
class _Dest:
    folder_id: int
    local_folder_id: int | None
    root: SourceRoot | None
    drive_id: str | None


def _copy_media_row(conn: Connection, src_id: int, dest: _Dest, rel: str) -> tuple[int, str | None]:
    name = PurePosixPath(rel).name
    mtime: int | None = None
    new_drive: str | None = None
    if dest.root is not None:
        with open_contained(dest.root, rel) as opened:
            mtime = opened.mtime_ms
    else:
        new_drive = pending_id()
    cur = conn.execute(
        f"""
        INSERT INTO media ({_MEDIA_COPY_COLUMNS})
        SELECT source, ?, ?, ?, ?, ?, content_hash, type, ext, width, height,
               duration_ms, size_bytes, COALESCE(?, mtime), taken_at, camera, status, error, ?, ?,
               CASE WHEN ? IS NULL THEN sync_state ELSE 'cloud' END, has_drive_thumb
        FROM media WHERE id = ?
        """,
        (
            dest.local_folder_id,
            dest.folder_id,
            rel,
            name,
            natural_key(name),
            mtime,
            new_drive,
            dest.drive_id,
            new_drive,
            src_id,
        ),
    )
    new_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO media_tag (media_id, tag_id) SELECT ?, tag_id FROM media_tag WHERE media_id = ?", (new_id, src_id)
    )
    if new_drive is not None:
        source = conn.execute("SELECT drive_file_id FROM media WHERE id = ?", (src_id,)).fetchone()
        enqueue(conn, "copy", created=new_drive, source=source["drive_file_id"], parent=dest.drive_id, name=name)
    return new_id, new_drive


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
    _check_target(conn, target, media_ids, folder_ids)
    on_drive = target["source"] == "drive"
    dst_lf = target["local_folder_id"]
    dst_root = None if on_drive else _root(services, dst_lf)
    dest = _Dest(target_folder_id, dst_lf, dst_root, target["drive_folder_id"] if on_drive else None)

    def taken(name: str) -> bool:
        if dst_root is None:
            return _drive_name_taken(conn, target_folder_id, name)
        return exists_contained(dst_root, _child_rel(target["rel_path"], name))

    created: list[int] = []
    copied = 0
    for mid in media_ids:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not row or row["status"] == "missing":
            continue
        name = _free_name(taken, row["name"], is_dir=False)
        rel = _child_rel(target["rel_path"], name)
        with transaction(conn):
            if dst_root is not None:
                copy_contained(_root(services, row["local_folder_id"]), row["rel_path"], dst_root, rel)
            new_id, new_drive = _copy_media_row(conn, mid, dest, rel)
            state = {
                "media_id": new_id,
                "source": target["source"],
                "local_folder_id": dst_lf,
                "drive_id": new_drive,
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
        name = _free_name(taken, row["name"], is_dir=True)
        rel = _child_rel(target["rel_path"], name)
        with transaction(conn):
            if dst_root is not None:
                copy_contained(_root(services, row["local_folder_id"]), row["rel_path"], dst_root, rel)
            new_fid, new_drive = _copy_folder_rows(conn, row, dest, rel, created)
            state = {
                "folder_id": new_fid,
                "parent_id": target_folder_id,
                "source": target["source"],
                "local_folder_id": dst_lf,
                "drive_id": new_drive,
                "rel_path": rel,
                "name": name,
            }
            log_action(conn, bid, "copy", None, new_fid, before={"source_folder_id": fid}, after=state)
        copied += 1
    if created:
        tags.recompute_importance(conn, created, services.folder_stores)
        tags.sync_folder_tags(conn, created, services.folder_stores)
    return {"batch_id": bid, "count": copied}


def _image_size(media_type: str, data: bytes) -> tuple[int | None, int | None]:
    if media_type not in ("image", "pdf"):
        return None, None
    try:
        reader = probe_image_stream if media_type == "image" else probe_pdf_stream
        probed = reader(io.BytesIO(data))
    except ProbeError:
        return None, None
    return probed.width, probed.height


def stage_drive_file(conn: Connection, folder_id: int, name: str, *, blob_id: str, data: bytes, mtime: int) -> int:
    folder = conn.execute("SELECT drive_folder_id, rel_path FROM folder WHERE id = ?", (folder_id,)).fetchone()
    media_type = classify(name) or "other"
    width, height = _image_size(media_type, data)
    drive_id = pending_id()
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO media (source, drive_file_id, drive_parent_id, folder_id, sync_state, blob_id, rel_path,
                               name, name_key, type, ext, width, height, size_bytes, mtime, status)
            VALUES ('drive', ?, ?, ?, 'cached', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok')
            """,
            (
                drive_id,
                folder["drive_folder_id"],
                folder_id,
                blob_id,
                _child_rel(folder["rel_path"], name),
                name,
                natural_key(name),
                media_type,
                ext_of(name),
                width,
                height,
                len(data),
                mtime,
            ),
        )
        enqueue(conn, "upload", created=drive_id, parent=folder["drive_folder_id"], name=name, blob=blob_id)
    return int(cur.lastrowid or 0)


_UPLOADABLE = ("image", "video", "zip", "pdf")


def upload_file(
    services: Services,
    folder_id: int,
    name: str,
    data: bytes,
    *,
    mtime: int | None = None,
    batch_id: str | None = None,
) -> dict[str, Any]:
    clean = _clean_name(name)
    if classify(clean) not in _UPLOADABLE:
        raise ValueError(f"{clean} is not an image, video, zip or pdf file")
    clean, data = convert.browser_ready(clean, data)
    return _store_upload(services, folder_id, clean, data, mtime=mtime, batch_id=batch_id)


@_serialized
def _store_upload(
    services: Services,
    folder_id: int,
    clean: str,
    data: bytes,
    *,
    mtime: int | None,
    batch_id: str | None,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    target = conn.execute("SELECT * FROM folder WHERE id = ?", (folder_id,)).fetchone()
    if target is None:
        raise ValueError("target folder not found")
    modified = mtime if mtime is not None else int(time.time() * 1000)
    if target["source"] == "drive":
        if services.blobs is None:
            raise ValueError("Google Drive is not connected")
        final = free_drive_name(conn, folder_id, clean, False, set())
        rel = _child_rel(target["rel_path"], final)
        blob_id = services.blobs.put(data)
        media_id = stage_drive_file(conn, folder_id, final, blob_id=blob_id, data=data, mtime=modified)
        drive_id = conn.execute("SELECT drive_file_id FROM media WHERE id = ?", (media_id,)).fetchone()[0]
    else:
        lf_id = int(target["local_folder_id"])
        root = _root(services, lf_id)
        final = _free_name(lambda n: exists_contained(root, _child_rel(target["rel_path"], n)), clean, is_dir=False)
        rel = _child_rel(target["rel_path"], final)
        write_contained(root, rel, data)
        drive_id = None
        with open_contained(root, rel) as opened:
            disk_mtime = opened.mtime_ms
        with transaction(conn):
            cur = conn.execute(
                """
                INSERT INTO media (source, local_folder_id, folder_id, rel_path, name, name_key, type, ext,
                                   size_bytes, mtime, status)
                VALUES ('local', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    lf_id,
                    folder_id,
                    rel,
                    final,
                    natural_key(final),
                    classify(final),
                    ext_of(final),
                    len(data),
                    disk_mtime,
                ),
            )
            media_id = int(cur.lastrowid or 0)
    state = {
        "media_id": media_id,
        "source": target["source"],
        "local_folder_id": target["local_folder_id"],
        "drive_id": drive_id,
        "rel_path": rel,
        "name": final,
        "status": "ok" if drive_id else "pending",
    }
    with transaction(conn):
        log_action(conn, bid, "upload", media_id, None, before=None, after=state)
    tags.recompute_importance(conn, [media_id], services.folder_stores)
    if target["source"] == "local":
        services.indexer.post(PathEvent(int(target["local_folder_id"]), "modified", rel, is_dir=False))
    return {"batch_id": bid, "media_id": media_id, "name": final}


def _copy_folder_rows(
    conn: Connection, src: sqlite3.Row, dest: _Dest, dst_rel: str, created: list[int]
) -> tuple[int, str | None]:
    src_rel = src["rel_path"]
    folder_ids: dict[str, tuple[int, str | None]] = {}
    subfolders = conn.execute(
        f"""
        SELECT rel_path, name FROM folder
        WHERE source = ? AND local_folder_id IS ? AND (id = ? OR {_UNDER}) ORDER BY length(rel_path)
        """,
        (src["source"], src["local_folder_id"], src["id"], *_under(src_rel)),
    ).fetchall()
    for f in subfolders:
        rel = dst_rel + f["rel_path"][len(src_rel) :]
        parent_id, parent_drive = folder_ids.get(_parent_rel(rel), (dest.folder_id, dest.drive_id))
        name = PurePosixPath(rel).name
        new_drive = pending_id() if dest.root is None else None
        cur = conn.execute(
            """
            INSERT INTO folder (source, local_folder_id, drive_folder_id, drive_parent_id, parent_id, rel_path,
                                name, name_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "drive" if new_drive else "local",
                dest.local_folder_id,
                new_drive,
                parent_drive if new_drive else None,
                parent_id,
                rel,
                name,
                natural_key(name),
            ),
        )
        if new_drive is not None:
            enqueue(conn, "new_folder", created=new_drive, parent=parent_drive, name=name)
        folder_ids[rel] = (int(cur.lastrowid or 0), new_drive)
    media = conn.execute(
        f"SELECT id, rel_path FROM media WHERE source = ? AND local_folder_id IS ? "
        f"AND status != 'missing' AND {_UNDER}",
        (src["source"], src["local_folder_id"], *_under(src_rel)),
    ).fetchall()
    for m in media:
        rel = dst_rel + m["rel_path"][len(src_rel) :]
        folder_id, folder_drive = folder_ids[_parent_rel(rel)]
        inner = _Dest(folder_id, dest.local_folder_id, dest.root, folder_drive)
        created.append(_copy_media_row(conn, m["id"], inner, rel)[0])
    return folder_ids[dst_rel]


@_serialized
def move_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    target_folder_id: int,
    batch_id: str | None = None,
    *,
    rename_on_conflict: bool = False,
) -> dict[str, Any]:
    bid = batch_id or generate_batch_id()
    conn = services.catalog.conn()
    target = conn.execute("SELECT * FROM folder WHERE id = ?", (target_folder_id,)).fetchone()
    if not target:
        raise ValueError("target folder not found")
    _check_target(conn, target, media_ids, folder_ids)
    placement = {"local_folder_id": target["local_folder_id"]}

    def dest_name(name: str, is_dir: bool, **own: int) -> str:
        if not rename_on_conflict:
            return name
        if target["source"] == "drive":
            return _free_name(lambda n: _drive_name_taken(conn, target_folder_id, n, **own), name, is_dir)
        root = _root(services, target["local_folder_id"])
        return _free_name(lambda n: exists_contained(root, _child_rel(target["rel_path"], n)), name, is_dir)

    moved = 0
    for mid in media_ids:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not row:
            continue
        before = _media_state(row)
        name = dest_name(row["name"], is_dir=False, own_media=mid)
        after = {
            **before,
            **placement,
            "folder_id": target_folder_id,
            "rel_path": _child_rel(target["rel_path"], name),
            "name": name,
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
        name = dest_name(row["name"], is_dir=True, own_folder=fid)
        after = {
            **before,
            **placement,
            "parent_id": target_folder_id,
            "rel_path": _child_rel(target["rel_path"], name),
            "name": name,
        }
        with transaction(conn):
            _relocate(services, before, after)
            log_action(conn, bid, "move", None, fid, before=before, after=after)
        moved += 1
    return {"batch_id": bid, "count": moved}


def _subtree(conn: Connection, folder: sqlite3.Row) -> tuple[list[State], list[State]]:
    scope = (folder["source"], folder["local_folder_id"])
    rel = folder["rel_path"]
    folders = conn.execute(
        f"""
        SELECT id, parent_id, source, local_folder_id, drive_folder_id, drive_parent_id, rel_path, name, important,
               (SELECT json_group_array(tag_id) FROM folder_tag WHERE folder_id = folder.id) AS tag_ids
        FROM folder WHERE source = ? AND local_folder_id IS ? AND (id = ? OR {_UNDER})
        ORDER BY length(rel_path)
        """,
        (*scope, folder["id"], *_under(rel)),
    ).fetchall()
    media = conn.execute(
        f"SELECT id, folder_id, status FROM media WHERE source = ? AND local_folder_id IS ? AND {_UNDER}",
        (*scope, *_under(rel)),
    ).fetchall()
    folder_states = [{**dict(r), "tag_ids": json.loads(r["tag_ids"])} for r in folders]
    return folder_states, [dict(r) for r in media]


def _trash_dir(services: Services, local_folder_id: int) -> Path:
    store = services.folder_stores.get(local_folder_id)
    if not store:
        raise RuntimeError(f"folder store {local_folder_id} not found")
    return store.trash_dir


def _send_to_trash(services: Services, state: State) -> str:
    conn = services.catalog.conn()
    if _on_drive(state):
        enqueue(conn, "trash", target=state["drive_id"])
        name = ""
    else:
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
    if _on_drive(state):
        enqueue(conn, "untrash", target=state["drive_id"])
    else:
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
        INSERT INTO folder (id, source, local_folder_id, drive_folder_id, drive_parent_id, parent_id, rel_path, name,
                            name_key, important)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                f["id"],
                f.get("source", "local"),
                f["local_folder_id"],
                f.get("drive_folder_id"),
                f.get("drive_parent_id"),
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
        "INSERT OR IGNORE INTO folder_tag (folder_id, tag_id) SELECT ?, id FROM tag WHERE id = ?",
        [(f["id"], t) for f in state["folders"] for t in f.get("tag_ids", [])],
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


def _entry_size(path: Path) -> int:
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        if path.is_dir():
            total = 0
            for child in path.rglob("*"):
                if not child.is_symlink() and child.is_file():
                    with contextlib.suppress(OSError):
                        total += child.stat().st_size
            return total
    except OSError:
        return 0
    return 0


def local_trash_entries(services: Services) -> list[tuple[Path, int]]:
    entries: list[tuple[Path, int]] = []
    for store in services.folder_stores.values():
        trash_dir = store.trash_dir
        if not trash_dir.is_dir():
            continue
        try:
            children = sorted(trash_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for child in children:
            if child.is_symlink():
                continue
            entries.append((child, _entry_size(child)))
    return entries


def local_trash_summary(services: Services) -> dict[str, int]:
    entries = local_trash_entries(services)
    return {"count": len(entries), "bytes": sum(sz for _, sz in entries)}


def dispose_local_trash(services: Services, config: Config) -> int:
    entries = local_trash_entries(services)
    if not entries:
        return 0
    if config.launcher_trash:
        host_paths: list[str] = []
        for path, _ in entries:
            mapped = config.host_path_for(path)
            if mapped is not None:
                host_paths.append(mapped)
        if not host_paths:
            return 0
        handoff = config.quit_trash_file
        handoff.parent.mkdir(parents=True, exist_ok=True)
        payload = b"".join(p.encode("utf-8") + b"\x00" for p in host_paths)
        fd = os.open(handoff, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        return len(host_paths)
    removed = 0
    for path, _ in entries:
        try:
            if path.is_symlink():
                continue
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            removed += 1
        except OSError as exc:
            log.warning("could not empty local trash entry: %s", type(exc).__name__)
    return removed


def _tag_sets(conn: Connection, media_ids: list[int]) -> dict[int, list[int]]:
    sets: dict[int, list[int]] = {mid: [] for mid in media_ids}
    placeholders = ",".join("?" for _ in media_ids)
    for r in conn.execute(
        f"SELECT media_id, tag_id FROM media_tag WHERE media_id IN ({placeholders}) ORDER BY tag_id",
        tuple(media_ids),
    ):
        sets[int(r["media_id"])].append(int(r["tag_id"]))
    return sets


def resolve_tag_mode(
    conn: Connection, media_ids: list[int], folder_ids: list[int], tag_id: int, mode: TagMode
) -> Literal["assign", "remove"]:
    if mode != "toggle":
        return mode
    full, _ = tags.selection_state(conn, media_ids, folder_ids)
    return "remove" if tag_id in full else "assign"


@_serialized
def change_tags(
    services: Services,
    media_ids: list[int],
    tag_id: int,
    mode: TagMode,
    batch_id: str | None = None,
    *,
    folder_ids: list[int] | None = None,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    stores = services.folder_stores
    folder_ids = folder_ids or []
    if not media_ids and not folder_ids:
        return {"batch_id": None, "assigned": False}
    resolved = resolve_tag_mode(conn, media_ids, folder_ids, tag_id, mode)
    assigned = resolved == "assign"
    before = _tag_sets(conn, media_ids)
    before_folders = tags.folder_tag_ids(conn, folder_ids)
    if assigned:
        tags.assign_tags(conn, media_ids, [tag_id], stores)
        tags.assign_folder_tags(conn, folder_ids, [tag_id])
    else:
        tags.remove_tags(conn, media_ids, [tag_id], stores)
        tags.remove_folder_tags(conn, folder_ids, [tag_id])
    after = _tag_sets(conn, media_ids)
    after_folders = tags.folder_tag_ids(conn, folder_ids)
    changed = [mid for mid in media_ids if before[mid] != after[mid]]
    changed_folders = [fid for fid in folder_ids if before_folders[fid] != after_folders[fid]]
    if not changed and not changed_folders:
        return {"batch_id": None, "assigned": assigned}
    bid = batch_id or generate_batch_id()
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
            row = conn.execute("SELECT source, drive_file_id FROM media WHERE id = ?", (mid,)).fetchone()
            if row and row["source"] == "drive" and row["drive_file_id"]:
                _queue_drive_tags(conn, row["drive_file_id"], before[mid], after[mid])
        for fid in changed_folders:
            log_action(
                conn,
                bid,
                "tag",
                None,
                fid,
                before={"folder_id": fid, "tag_ids": before_folders[fid]},
                after={"folder_id": fid, "tag_ids": after_folders[fid]},
            )
            row = conn.execute("SELECT source, drive_folder_id FROM folder WHERE id = ?", (fid,)).fetchone()
            if row and row["source"] == "drive" and row["drive_folder_id"]:
                _queue_drive_tags(conn, row["drive_folder_id"], before_folders[fid], after_folders[fid])
    return {"batch_id": bid, "assigned": assigned}


def _queue_drive_tags(conn: Connection, drive_id: str, before: list[int], after: list[int]) -> None:
    current_props = encode_tags(uids_for(conn, before), {})
    enqueue(conn, "props", target=drive_id, properties=encode_tags(uids_for(conn, after), current_props))


def _set_tags(conn: Connection, media_id: int, tag_ids: list[int]) -> None:
    conn.execute("DELETE FROM media_tag WHERE media_id = ?", (media_id,))
    conn.executemany("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", [(media_id, t) for t in tag_ids])


@_serialized
def set_importance(
    services: Services,
    kind: Literal["media", "folder"],
    ids: list[int],
    important: bool,
    batch_id: str | None = None,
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
    bid = batch_id or generate_batch_id()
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
            if kind == "media":
                row = conn.execute("SELECT source, drive_file_id FROM media WHERE id = ?", (i,)).fetchone()
                if row and row["source"] == "drive" and row["drive_file_id"]:
                    enqueue(
                        conn,
                        "props",
                        target=row["drive_file_id"],
                        properties={IMPORTANT_KEY: "1" if important else None},
                    )
            else:
                row = conn.execute("SELECT source, drive_folder_id FROM folder WHERE id = ?", (i,)).fetchone()
                if row and row["source"] == "drive" and row["drive_folder_id"]:
                    enqueue(
                        conn,
                        "props",
                        target=row["drive_folder_id"],
                        properties={IMPORTANT_KEY: "1" if important else None},
                    )
    if services.warmer is not None:
        services.warmer.warm_all()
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
    elif action in ("copy", "upload") and after:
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
            if _on_drive(after):
                if conn.execute(
                    "SELECT 1 FROM media WHERE folder_id = ? AND status != 'missing'", (after["folder_id"],)
                ).fetchone():
                    raise SkipEntryError("the folder is no longer empty")
                enqueue(conn, "trash", target=after["drive_id"])
            else:
                try:
                    rmdir_contained(_root(services, after["local_folder_id"]), after["rel_path"])
                except OSError as exc:
                    raise SkipEntryError("the folder is no longer empty") from exc
            conn.execute("DELETE FROM folder WHERE id = ?", (after["folder_id"],))
        else:
            _make_folder(services, after, recreate=True)
    elif action == "tag" and target:
        before_ids: list[int] = [int(t) for t in current.get("tag_ids", [])] if current else []
        after_ids: list[int] = [int(t) for t in target.get("tag_ids", [])]
        if "folder_id" in target:
            if conn.execute("SELECT 1 FROM folder WHERE id = ?", (target["folder_id"],)).fetchone() is None:
                raise SkipEntryError("the folder is gone")
            tags.set_folder_tags(conn, target["folder_id"], after_ids)
            row = conn.execute(
                "SELECT source, drive_folder_id FROM folder WHERE id = ?", (target["folder_id"],)
            ).fetchone()
            if row and row["source"] == "drive" and row["drive_folder_id"]:
                _queue_drive_tags(conn, row["drive_folder_id"], before_ids, after_ids)
        else:
            _set_tags(conn, target["media_id"], after_ids)
            pending.media.add(int(target["media_id"]))
            row = conn.execute("SELECT source, drive_file_id FROM media WHERE id = ?", (target["media_id"],)).fetchone()
            if row and row["source"] == "drive" and row["drive_file_id"]:
                _queue_drive_tags(conn, row["drive_file_id"], before_ids, after_ids)
    elif action == "important" and target:
        if "media_id" in target:
            conn.execute("UPDATE media SET important = ? WHERE id = ?", (int(target["important"]), target["media_id"]))
            pending.media.add(int(target["media_id"]))
            row = conn.execute("SELECT source, drive_file_id FROM media WHERE id = ?", (target["media_id"],)).fetchone()
            if row and row["source"] == "drive" and row["drive_file_id"]:
                enqueue(
                    conn,
                    "props",
                    target=row["drive_file_id"],
                    properties={IMPORTANT_KEY: "1" if target["important"] else None},
                )
        else:
            conn.execute(
                "UPDATE folder SET important = ? WHERE id = ?", (int(target["important"]), target["folder_id"])
            )
            pending.all_media = True
            row = conn.execute(
                "SELECT source, drive_folder_id FROM folder WHERE id = ?", (target["folder_id"],)
            ).fetchone()
            if row and row["source"] == "drive" and row["drive_folder_id"]:
                enqueue(
                    conn,
                    "props",
                    target=row["drive_folder_id"],
                    properties={IMPORTANT_KEY: "1" if target["important"] else None},
                )
    elif action == "project_edit" and (ref := before or after) is not None:
        _restore_project(conn, int(ref["project_id"]), target)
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
        if services.warmer is not None:
            services.warmer.warm_all()
    elif pending.media:
        tags.recompute_importance(conn, sorted(pending.media), services.folder_stores)
        if services.warmer is not None:
            services.warmer.warm_all()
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


_PROJECT_ENTRY = "action = 'project_edit' AND json_extract(coalesce(before_state, after_state), '$.project_id') = ?"


def project_history(conn: Connection, project_id: int) -> dict[str, bool]:
    row = conn.execute(
        f"""
        SELECT EXISTS (SELECT 1 FROM action_log WHERE undone = 0 AND {_PROJECT_ENTRY}) AS can_undo,
               EXISTS (SELECT 1 FROM action_log WHERE undone = 1 AND {_PROJECT_ENTRY}) AS can_redo
        """,
        (project_id, project_id),
    ).fetchone()
    return {"can_undo": bool(row["can_undo"]), "can_redo": bool(row["can_redo"])}


@_serialized
def undo_project(services: Services, project_id: int) -> dict[str, Any]:
    row = (
        services.catalog.conn()
        .execute(
            f"SELECT batch_id FROM action_log WHERE undone = 0 AND {_PROJECT_ENTRY} ORDER BY id DESC LIMIT 1",
            (project_id,),
        )
        .fetchone()
    )
    return _run_batch(services, row["batch_id"] if row else "", undo=True)


@_serialized
def redo_project(services: Services, project_id: int) -> dict[str, Any]:
    row = (
        services.catalog.conn()
        .execute(
            f"SELECT batch_id FROM action_log WHERE undone = 1 AND {_PROJECT_ENTRY} ORDER BY id ASC LIMIT 1",
            (project_id,),
        )
        .fetchone()
    )
    return _run_batch(services, row["batch_id"] if row else "", undo=False)
