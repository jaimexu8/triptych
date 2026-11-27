from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, TypedDict

from triptych.catalog.db import Connection, Row

View = Literal["sources", "folder", "all", "recent"]
SortField = Literal[
    "name", "type", "modified", "size", "duration", "resolution", "aspect", "tags", "random", "taken", "importance"
]
SORT_FIELDS: tuple[SortField, ...] = (
    "name",
    "type",
    "modified",
    "size",
    "duration",
    "resolution",
    "aspect",
    "tags",
    "random",
    "taken",
    "importance",
)

MEDIA_COLUMNS = (
    "m.id, m.name, m.type, m.ext, m.width, m.height, m.duration_ms, m.size_bytes, m.mtime, m.taken_at, "
    "m.status, m.error, m.folder_id, m.local_folder_id, m.rel_path, m.tag_count, m.important_effective, m.source, "
    "m.sync_state, (t.id IS NOT NULL) AS has_thumb"
)
_THUMB_JOIN = (
    "LEFT JOIN asset t ON t.media_id = m.id AND t.kind = 'thumb' "
    "AND t.source_mtime = m.mtime AND t.source_size = m.size_bytes"
)


class FolderPreview(TypedDict):
    samples: list[dict[str, object]]
    more: int
    counts: dict[str, int]
    folders: int
    bytes: int
    total: int


class UnknownFolderError(Exception):
    pass


@dataclass(frozen=True)
class BrowseQuery:
    view: View = "sources"
    folder_id: int | None = None
    flat: bool = False
    sort: SortField = "name"
    desc: bool = False
    seed: int = 0


@dataclass
class Selection:
    all: bool = False
    folders: set[int] = field(default_factory=set[int])
    media: set[int] = field(default_factory=set[int])


def media_order(sort: SortField, desc: bool, seed: int) -> tuple[str, tuple[object, ...]]:
    d = "DESC" if desc else "ASC"
    tie = f"m.name_key {d}, m.id {d}"
    match sort:
        case "name":
            return tie, ()
        case "type":
            return f"m.type_rank {d}, m.ext {d}, {tie}", ()
        case "modified":
            return f"m.mtime {d}, {tie}", ()
        case "size":
            return f"m.size_bytes {d}, {tie}", ()
        case "duration":
            return f"(m.duration_ms IS NULL), m.duration_ms {d}, {tie}", ()
        case "resolution":
            return f"(m.pixels IS NULL), m.pixels {d}, {tie}", ()
        case "aspect":
            return f"(m.aspect IS NULL), m.aspect {d}, {tie}", ()
        case "tags":
            return f"m.tag_count {d}, {tie}", ()
        case "random":
            return f"seeded_rank(m.id, ?) {d}, m.id", (seed,)
        case "taken":
            return f"m.taken_sort {d}, {tie}", ()
        case "importance":
            return f"m.important_effective {'ASC' if desc else 'DESC'}, m.name_key, m.id", ()


def folder_order(sort: SortField, desc: bool) -> str:
    d = "DESC" if desc and sort == "name" else "ASC"
    return f"f.name_key {d}, f.id {d}"


def _folder_row(conn: Connection, folder_id: int) -> Row:
    row = conn.execute("SELECT id, local_folder_id, rel_path FROM folder WHERE id = ?", (folder_id,)).fetchone()
    if row is None:
        raise UnknownFolderError(folder_id)
    return row


def _media_where(conn: Connection, q: BrowseQuery) -> tuple[str, tuple[object, ...]] | None:
    visible = "m.status != 'missing'"
    if q.view == "sources":
        return None
    if q.view == "all":
        return f"{visible} AND m.type IN ('image', 'video')", ()
    if q.view == "recent":
        return f"{visible} AND m.last_opened_at IS NOT NULL", ()
    if q.folder_id is None:
        raise UnknownFolderError(None)
    folder = _folder_row(conn, q.folder_id)
    if not q.flat:
        return f"{visible} AND m.folder_id = ?", (q.folder_id,)
    rel = folder["rel_path"]
    if not rel:
        return f"{visible} AND m.local_folder_id = ?", (folder["local_folder_id"],)
    return (
        f"{visible} AND m.local_folder_id = ? AND m.rel_path >= ? AND m.rel_path < ?",
        (folder["local_folder_id"], rel + "/", rel + "0"),
    )


def _folder_where(q: BrowseQuery) -> tuple[str, tuple[object, ...]] | None:
    if q.view == "sources":
        return "f.parent_id IS NULL AND f.source = 'local'", ()
    if q.view == "folder" and not q.flat:
        return "f.parent_id = ?", (q.folder_id,)
    return None


def counts(conn: Connection, q: BrowseQuery) -> tuple[int, int]:
    fw = _folder_where(q)
    mw = _media_where(conn, q)
    nf = conn.execute(f"SELECT count(*) FROM folder f WHERE {fw[0]}", fw[1]).fetchone()[0] if fw else 0
    nm = conn.execute(f"SELECT count(*) FROM media m WHERE {mw[0]}", mw[1]).fetchone()[0] if mw else 0
    return int(nf), int(nm)


def _media_rows(conn: Connection, q: BrowseQuery, offset: int, limit: int, columns: str) -> list[Row]:
    mw = _media_where(conn, q)
    if mw is None or limit <= 0:
        return []
    if q.view == "recent":
        order, args = "m.last_opened_at DESC, m.id DESC", ()
    else:
        order, args = media_order(q.sort, q.desc, q.seed)
    sql = f"SELECT {columns} FROM media m {_THUMB_JOIN} WHERE {mw[0]} ORDER BY {order} LIMIT ? OFFSET ?"
    return conn.execute(sql, (*mw[1], *args, limit, offset)).fetchall()


def _folder_rows(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[Row]:
    fw = _folder_where(q)
    if fw is None or limit <= 0:
        return []
    sql = (
        "SELECT f.id, f.name, f.rel_path, f.local_folder_id, lf.state AS source_state FROM folder f "
        f"LEFT JOIN local_folder lf ON lf.id = f.local_folder_id WHERE {fw[0]} "
        f"ORDER BY {folder_order(q.sort, q.desc)} LIMIT ? OFFSET ?"
    )
    return conn.execute(sql, (*fw[1], limit, offset)).fetchall()


def media_item(row: Row) -> dict[str, object]:
    return {
        "kind": "media",
        "key": f"m:{row['id']}",
        "id": row["id"],
        "name": row["name"],
        "type": row["type"],
        "ext": row["ext"],
        "width": row["width"],
        "height": row["height"],
        "duration_ms": row["duration_ms"],
        "size_bytes": row["size_bytes"],
        "mtime": row["mtime"],
        "taken_at": row["taken_at"],
        "status": row["status"],
        "error": row["error"],
        "folder_id": row["folder_id"],
        "tag_count": row["tag_count"],
        "important": bool(row["important_effective"]),
        "location": "local" if row["source"] == "local" else (row["sync_state"] or "cloud"),
        "has_thumb": bool(row["has_thumb"]),
    }


def folder_item(row: Row) -> dict[str, object]:
    return {
        "kind": "folder",
        "key": f"f:{row['id']}",
        "id": row["id"],
        "name": row["name"],
        "unavailable": row["source_state"] == "unavailable",
    }


def page(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[dict[str, object]]:
    nf, _ = counts(conn, q)
    items: list[dict[str, object]] = []
    if offset < nf:
        items += [folder_item(r) for r in _folder_rows(conn, q, offset, min(limit, nf - offset))]
    remaining = limit - len(items)
    items += [media_item(r) for r in _media_rows(conn, q, max(0, offset - nf), remaining, MEDIA_COLUMNS)]
    return items


def keys(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[str]:
    return [str(item["key"]) for item in page(conn, q, offset, limit)]


def summarize(conn: Connection, q: BrowseQuery, sel: Selection) -> tuple[int, int]:
    nf, nm = counts(conn, q)
    mw = _media_where(conn, q)
    fw = _folder_where(q)
    folder_ids = sorted(sel.folders)
    media_ids = sorted(sel.media)

    def in_view_media(ids: list[int]) -> tuple[int, int]:
        if mw is None or not ids:
            return 0, 0
        marks = ",".join("?" * len(ids))
        row = conn.execute(
            f"SELECT count(*), COALESCE(sum(m.size_bytes), 0) FROM media m WHERE {mw[0]} AND m.id IN ({marks})",
            (*mw[1], *ids),
        ).fetchone()
        return int(row[0]), int(row[1])

    def in_view_folders(ids: list[int]) -> int:
        if fw is None or not ids:
            return 0
        marks = ",".join("?" * len(ids))
        sql = f"SELECT count(*) FROM folder f WHERE {fw[0]} AND f.id IN ({marks})"
        return int(conn.execute(sql, (*fw[1], *ids)).fetchone()[0])

    if not sel.all:
        count, size = in_view_media(media_ids)
        return count + in_view_folders(folder_ids), size
    total_bytes = 0
    if mw is not None:
        total_bytes = int(
            conn.execute(f"SELECT COALESCE(sum(m.size_bytes), 0) FROM media m WHERE {mw[0]}", mw[1]).fetchone()[0]
        )
    except_count, except_bytes = in_view_media(media_ids)
    return nf + nm - except_count - in_view_folders(folder_ids), total_bytes - except_bytes


def breadcrumb(conn: Connection, folder_id: int) -> list[dict[str, object]]:
    chain: list[dict[str, object]] = []
    current: int | None = folder_id
    while current is not None:
        row = conn.execute("SELECT id, name, parent_id FROM folder WHERE id = ?", (current,)).fetchone()
        if row is None:
            raise UnknownFolderError(folder_id)
        chain.append({"id": row["id"], "name": row["name"]})
        current = row["parent_id"]
    return list(reversed(chain))


def folder_preview(conn: Connection, folder_id: int, samples: int = 9) -> FolderPreview:
    folder = _folder_row(conn, folder_id)
    rel = folder["rel_path"]
    where = "m.local_folder_id = ? AND m.status != 'missing'"
    args: tuple[object, ...] = (folder["local_folder_id"],)
    if rel:
        where += " AND m.rel_path >= ? AND m.rel_path < ?"
        args += (rel + "/", rel + "0")
    by_type = {
        r["type"]: (int(r["n"]), int(r["bytes"]))
        for r in conn.execute(
            f"SELECT m.type, count(*) AS n, COALESCE(sum(m.size_bytes), 0) AS bytes FROM media m "
            f"WHERE {where} GROUP BY m.type",
            args,
        )
    }
    total = sum(n for n, _ in by_type.values())
    picks: list[dict[str, object]] = []
    if total:
        if total <= samples:
            wanted = list(range(total))
        else:
            wanted = sorted({round(i * (total - 1) / (samples - 1)) for i in range(samples)})
        for index in wanted:
            row = conn.execute(
                f"SELECT {MEDIA_COLUMNS} FROM media m {_THUMB_JOIN} WHERE {where} "
                "ORDER BY m.local_folder_id, m.rel_path LIMIT 1 OFFSET ?",
                (*args, index),
            ).fetchone()
            if row is not None:
                picks.append(media_item(row))
    subfolders = conn.execute(
        "SELECT count(*) FROM folder WHERE local_folder_id = ? AND rel_path != ? "
        "AND (? = '' OR (rel_path >= ? AND rel_path < ?))",
        (folder["local_folder_id"], rel, rel, rel + "/", rel + "0"),
    ).fetchone()[0]
    return {
        "samples": picks,
        "more": max(0, total - len(picks)),
        "counts": {t: by_type.get(t, (0, 0))[0] for t in ("image", "video", "zip", "other")},
        "folders": int(subfolders),
        "bytes": sum(b for _, b in by_type.values()),
        "total": total,
    }
