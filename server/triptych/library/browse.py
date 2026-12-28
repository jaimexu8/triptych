from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal, TypedDict

from triptych.catalog.db import Connection, Row, seeded_rank_sql
from triptych.library.archive_scope import (
    ARCHIVE_NAME,
    archive_folder_id,
    archived_folder,
    archived_media,
    deferred_media,
    is_archived_path,
)
from triptych.library.search_compiler import compile_query, find_tag_ids
from triptych.library.search_parser import (
    AndNode,
    FilterNode,
    Node,
    NotNode,
    OrNode,
    TextNode,
    parse_query,
)

View = Literal["folder", "all", "recent", "important", "archive"]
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
    "m.status, m.error, m.folder_id, m.rel_path, m.tag_count, m.important_effective, m.source, "
    f"m.sync_state, (t.id IS NOT NULL) AS has_thumb, {archived_media()} AS archived, {deferred_media()} AS defer_load, "
    "(m.content_hash IS NOT NULL AND (SELECT count(*) FROM media d "
    "WHERE d.content_hash = m.content_hash AND d.size_bytes = m.size_bytes AND d.status = 'ok' "
    f"AND NOT {archived_media('d')}) > 1) AS is_duplicate"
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
    view: View = "all"
    folder_id: int | None = None
    flat: bool = False
    sort: SortField = "name"
    desc: bool = False
    seed: int = 0
    search: str = ""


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
            rank, args = seeded_rank_sql("m.id", seed)
            return f"{rank} {d}, m.id", args
        case "taken":
            return f"m.taken_sort {d}, {tie}", ()
        case "importance":
            return f"m.important_effective {'ASC' if desc else 'DESC'}, m.name_key, m.id", ()


def folder_order(sort: SortField, desc: bool) -> str:
    d = "DESC" if desc and sort == "name" else "ASC"
    return f"f.name_key {d}, f.id {d}"


def _folder_row(conn: Connection, folder_id: int) -> Row:
    row = conn.execute("SELECT id, source, rel_path FROM folder WHERE id = ?", (folder_id,)).fetchone()
    if row is None:
        raise UnknownFolderError(folder_id)
    return row


def resolve_view(conn: Connection, q: BrowseQuery) -> BrowseQuery:
    if q.view != "archive":
        return q
    found = archive_folder_id(conn)
    return q if found is None else replace(q, view="folder", folder_id=found, flat=False)


def subtree_media(folder: Row) -> tuple[str, tuple[object, ...]]:
    visible = "m.status != 'missing'"
    rel = folder["rel_path"]
    if not is_archived_path(folder["source"], rel):
        visible = f"{visible} AND NOT {archived_media()}"
    scope: tuple[str, tuple[object, ...]] = ("m.source = ?", (folder["source"],))
    if not rel:
        return f"{visible} AND {scope[0]}", scope[1]
    return f"{visible} AND {scope[0]} AND m.rel_path >= ? AND m.rel_path < ?", (*scope[1], rel + "/", rel + "0")


def _media_where(conn: Connection, q: BrowseQuery) -> tuple[str, tuple[object, ...]] | None:
    visible = "m.status != 'missing'"
    active = f"{visible} AND NOT {archived_media()}"
    base: tuple[str, tuple[object, ...]] | None
    if q.view == "archive":
        base = None
    elif q.view == "all":
        base = (f"{active} AND m.type IN ('image', 'video', 'pdf')", ())
    elif q.view == "recent":
        base = (f"{active} AND m.last_opened_at IS NOT NULL", ())
    elif q.view == "important":
        base = (f"{active} AND m.important_effective = 1 AND m.type IN ('image', 'video', 'zip', 'pdf')", ())
    elif q.folder_id is None:
        raise UnknownFolderError(None)
    else:
        folder = _folder_row(conn, q.folder_id)
        base = subtree_media(folder) if q.flat else (f"{visible} AND m.folder_id = ?", (q.folder_id,))

    if base is None:
        return None

    if q.search:
        s_where, s_params = compile_query(q.search, conn, q.folder_id)
        return (f"{base[0]} AND ({s_where})", base[1] + tuple(s_params))

    return base


def _collect_text_terms(node: Node) -> list[str]:
    match node:
        case TextNode(text, _quoted):
            clean = text.strip()
            return [clean] if clean else []
        case AndNode(children) | OrNode(children):
            terms: list[str] = []
            for child in children:
                terms.extend(_collect_text_terms(child))
            return terms
        case NotNode(_child):
            return []
        case _:
            return []


def _collect_positive_tag_refs(node: Node) -> list[tuple[str, str, str]]:
    match node:
        case FilterNode(field, op, value) if field in ("tag", "group") and op in (":", ":=", "=", "is"):
            return [(field, op, value)]
        case AndNode(children) | OrNode(children):
            refs: list[tuple[str, str, str]] = []
            for child in children:
                refs.extend(_collect_positive_tag_refs(child))
            return refs
        case NotNode(_child):
            return []
        case _:
            return []


def _folder_name_match(search: str) -> tuple[str, tuple[object, ...]]:
    terms = _collect_text_terms(parse_query(search))
    if not terms:
        return "0=1", ()
    parts: list[str] = []
    params: list[object] = []
    # Every plain word must match the folder name (same AND rule as media search).
    for term in terms:
        parts.append("lower(f.name) LIKE ?")
        params.append(term.lower() + "%")
    return "(" + " AND ".join(parts) + ")", tuple(params)


def _resolve_tag_ids(conn: Connection, field: str, op: str, value: str) -> list[int]:
    exact = op == ":=" or (field == "tag" and value.startswith("=") and op in (":", "="))
    raw = value[1:] if exact and value.startswith("=") and op != ":=" else value
    return find_tag_ids(conn, raw, exact=exact and field == "tag", children_only=raw.endswith("/*"))


def _folder_tag_match(conn: Connection, search: str) -> tuple[str, tuple[object, ...]]:
    refs = _collect_positive_tag_refs(parse_query(search))
    tag_ids: list[int] = []
    for ref_field, op, value in refs:
        tag_ids.extend(_resolve_tag_ids(conn, ref_field, op, value))
    if not tag_ids:
        return "0=1", ()
    uniq = sorted(set(tag_ids))
    placeholders = ",".join("?" * len(uniq))
    sql = f"EXISTS (SELECT 1 FROM folder_tag ft WHERE ft.folder_id = f.id AND ft.tag_id IN ({placeholders}))"
    return sql, tuple(uniq)


def _child_with_hits(conn: Connection, folder_id: int | None, s_where: str) -> tuple[str, tuple[object, ...]]:
    if folder_id is None:
        raise UnknownFolderError(None)
    parent = _folder_row(conn, folder_id)
    rel = str(parent["rel_path"])
    prefix = rel + "/" if rel else ""
    start = len(prefix) + 1
    scope = "m.source = ?" + (" AND m.rel_path >= ? AND m.rel_path < ?" if rel else "")
    scope_params = (parent["source"], prefix, rel + "0") if rel else (parent["source"],)
    rest = "substr(m.rel_path, ?)"
    hits = (
        f"SELECT m.source, ? || substr(m.rel_path, ?, instr({rest}, '/') - 1) FROM media m "
        f"WHERE m.status != 'missing' AND NOT {archived_media()} AND {scope} AND instr({rest}, '/') > 0 "
        f"AND ({s_where})"
    )
    return f"(f.source, f.rel_path) IN ({hits})", (prefix, start, start, *scope_params, start)


def _folder_search_match(conn: Connection, q: BrowseQuery) -> tuple[str, tuple[object, ...]]:
    s_where, s_params = compile_query(q.search, conn, q.folder_id)
    name_sql, name_params = _folder_name_match(q.search)
    tag_sql, tag_params = _folder_tag_match(conn, q.search)
    # In folder view, any descendant hit makes a child navigable. Elsewhere, only the
    # immediate parent of matching media (plus name/tag hits) to avoid flooding roots.
    if q.view == "folder":
        hits_sql, hits_params = _child_with_hits(conn, q.folder_id, s_where)
        media_hit = (hits_sql, (*hits_params, *s_params))
    else:
        media_hit = (
            "f.id IN (SELECT m.folder_id FROM media m WHERE m.status != 'missing' AND NOT "
            f"{archived_media()} AND ({s_where}))",
            tuple(s_params),
        )
    sql = f"(({name_sql}) OR ({tag_sql}) OR ({media_hit[0]}))"
    return sql, (*name_params, *tag_params, *media_hit[1])


def _folder_scope(q: BrowseQuery) -> tuple[str, tuple[object, ...]] | None:
    if q.view == "important":
        return f"f.important = 1 AND NOT {archived_folder()}", ()
    if q.view == "folder" and not q.flat:
        return "f.parent_id = ? AND NOT (f.source = 'drive' AND f.rel_path = ?)", (q.folder_id, ARCHIVE_NAME)
    if q.view == "all" and q.search:
        return f"NOT {archived_folder()}", ()
    return None


def _folder_where(conn: Connection, q: BrowseQuery) -> tuple[str, tuple[object, ...]] | None:
    if q.view == "recent":
        return None
    if q.view == "folder" and q.flat:
        return None
    scope = _folder_scope(q)
    if scope is None:
        return None
    if not q.search:
        if q.view == "all":
            return None
        return scope
    match_sql, match_params = _folder_search_match(conn, q)
    return f"({scope[0]}) AND ({match_sql})", (*scope[1], *match_params)


def _folder_order_sql(q: BrowseQuery) -> tuple[str, tuple[object, ...]]:
    base = folder_order(q.sort, q.desc)
    if not q.search:
        return base, ()
    name_sql, name_params = _folder_name_match(q.search)
    return f"CASE WHEN {name_sql} THEN 0 ELSE 1 END, {base}", name_params


def _folder_total(conn: Connection, q: BrowseQuery) -> int:
    fw = _folder_where(conn, q)
    return int(conn.execute(f"SELECT count(*) FROM folder f WHERE {fw[0]}", fw[1]).fetchone()[0]) if fw else 0


def _media_total(conn: Connection, q: BrowseQuery) -> int:
    mw = _media_where(conn, q)
    return int(conn.execute(f"SELECT count(*) FROM media m WHERE {mw[0]}", mw[1]).fetchone()[0]) if mw else 0


def counts(conn: Connection, q: BrowseQuery) -> tuple[int, int]:
    return _folder_total(conn, q), _media_total(conn, q)


def _window_total(q: BrowseQuery) -> str:
    # A search visits every match anyway; plain browsing stops at the page, so it counts separately.
    return "count(*) OVER ()" if q.search else "NULL"


def _total_of(rows: list[Row]) -> int | None:
    return None if not rows or rows[0]["total"] is None else int(rows[0]["total"])


def _media_rows(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[Row]:
    mw = _media_where(conn, q)
    if mw is None or limit <= 0:
        return []
    if q.view == "recent":
        order, args = "m.last_opened_at DESC, m.id DESC", ()
    else:
        order, args = media_order(q.sort, q.desc, q.seed)
    picked = f"SELECT m.id, {_window_total(q)} AS total FROM media m WHERE {mw[0]} ORDER BY {order} LIMIT ? OFFSET ?"
    sql = (
        f"SELECT {MEDIA_COLUMNS}, p.total FROM ({picked}) p JOIN media m ON m.id = p.id {_THUMB_JOIN} ORDER BY {order}"
    )
    return conn.execute(sql, (*mw[1], *args, limit, offset, *args)).fetchall()


def _folder_rows(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[Row]:
    fw = _folder_where(conn, q)
    if fw is None or limit <= 0:
        return []
    order_sql, order_params = _folder_order_sql(q)
    picked = (
        f"SELECT f.id, {_window_total(q)} AS total FROM folder f WHERE {fw[0]} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    )
    sql = (
        "SELECT f.id, f.name, f.rel_path, "
        "(f.important = 1 OR EXISTS (SELECT 1 FROM folder a WHERE a.important = 1 AND a.source = f.source "
        "AND a.id != f.id "
        "AND (a.rel_path = '' OR substr(f.rel_path, 1, length(a.rel_path) + 1) = a.rel_path || '/'))) AS important, "
        "(SELECT count(*) FROM folder_tag ft WHERE ft.folder_id = f.id) AS tag_count, p.total "
        f"FROM ({picked}) p JOIN folder f ON f.id = p.id ORDER BY {order_sql}"
    )
    return conn.execute(sql, (*fw[1], *order_params, limit, offset, *order_params)).fetchall()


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
        "location": row["sync_state"] or "cloud",
        "has_thumb": bool(row["has_thumb"]),
        "is_duplicate": bool(row["is_duplicate"]),
        "archived": bool(row["archived"]),
        "defer_load": bool(row["defer_load"]),
    }


def folder_item(row: Row) -> dict[str, object]:
    return {
        "kind": "folder",
        "key": f"f:{row['id']}",
        "id": row["id"],
        "name": row["name"],
        "unavailable": False,
        "important": bool(row["important"]),
        "tag_count": int(row["tag_count"]),
    }


@dataclass(frozen=True)
class Listing:
    folders: int
    media: int
    items: list[dict[str, object]]


def listing(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> Listing:
    folder_rows = _folder_rows(conn, q, offset, limit)
    nf = _total_of(folder_rows)
    if nf is None:
        nf = _folder_total(conn, q)
    media_rows = _media_rows(conn, q, max(0, offset - nf), limit - len(folder_rows))
    nm = _total_of(media_rows)
    if nm is None:
        nm = _media_total(conn, q)
    return Listing(nf, nm, [folder_item(r) for r in folder_rows] + [media_item(r) for r in media_rows])


def page(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[dict[str, object]]:
    return listing(conn, q, offset, limit).items


def keys(conn: Connection, q: BrowseQuery, offset: int, limit: int) -> list[str]:
    return [str(item["key"]) for item in page(conn, q, offset, limit)]


def _stage_ids(conn: Connection, table: str, ids: set[int]) -> None:
    conn.execute(f"CREATE TEMP TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY)")
    conn.execute(f"DELETE FROM temp.{table}")
    conn.executemany(f"INSERT INTO temp.{table} (id) VALUES (?)", ((i,) for i in ids))


def summarize(conn: Connection, q: BrowseQuery, sel: Selection) -> tuple[int, int]:
    nf, nm = counts(conn, q)
    mw = _media_where(conn, q)
    fw = _folder_where(conn, q)
    conn.execute("BEGIN")
    try:
        _stage_ids(conn, "selected_media", sel.media)
        _stage_ids(conn, "selected_folder", sel.folders)
        media_count, media_bytes = 0, 0
        if mw is not None and sel.media:
            row = conn.execute(
                f"SELECT count(*), COALESCE(sum(m.size_bytes), 0) FROM media m "
                f"JOIN temp.selected_media s ON s.id = m.id WHERE {mw[0]}",
                mw[1],
            ).fetchone()
            media_count, media_bytes = int(row[0]), int(row[1])
        folder_count = 0
        if fw is not None and sel.folders:
            folder_count = int(
                conn.execute(
                    f"SELECT count(*) FROM folder f JOIN temp.selected_folder s ON s.id = f.id WHERE {fw[0]}", fw[1]
                ).fetchone()[0]
            )
        total_bytes = 0
        if sel.all and mw is not None:
            total_bytes = int(
                conn.execute(f"SELECT COALESCE(sum(m.size_bytes), 0) FROM media m WHERE {mw[0]}", mw[1]).fetchone()[0]
            )
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    if not sel.all:
        return media_count + folder_count, media_bytes
    return nf + nm - media_count - folder_count, total_bytes - media_bytes


def resolve(conn: Connection, q: BrowseQuery, sel: Selection) -> tuple[list[int], list[int]]:
    mw = _media_where(conn, q)
    fw = _folder_where(conn, q)
    op = "NOT IN" if sel.all else "IN"
    conn.execute("BEGIN")
    try:
        _stage_ids(conn, "selected_media", sel.media)
        _stage_ids(conn, "selected_folder", sel.folders)
        folders: list[int] = []
        media: list[int] = []
        if fw is not None:
            order_sql, order_params = _folder_order_sql(q)
            folders = [
                int(r[0])
                for r in conn.execute(
                    f"SELECT f.id FROM folder f WHERE {fw[0]} AND f.id {op} (SELECT id FROM temp.selected_folder) "
                    f"ORDER BY {order_sql}",
                    (*fw[1], *order_params),
                )
            ]
        if mw is not None:
            if q.view == "recent":
                order, args = "m.last_opened_at DESC, m.id DESC", ()
            else:
                order, args = media_order(q.sort, q.desc, q.seed)
            media = [
                int(r[0])
                for r in conn.execute(
                    f"SELECT m.id FROM media m WHERE {mw[0]} AND m.id {op} (SELECT id FROM temp.selected_media) "
                    f"ORDER BY {order}",
                    (*mw[1], *args),
                )
            ]
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return folders, media


def breadcrumb(conn: Connection, folder_id: int) -> list[dict[str, object]]:
    chain: list[dict[str, object]] = []
    current: int | None = folder_id
    while current is not None:
        row = conn.execute("SELECT id, name, parent_id, source FROM folder WHERE id = ?", (current,)).fetchone()
        if row is None:
            raise UnknownFolderError(folder_id)
        chain.append({"id": row["id"], "name": row["name"], "source": row["source"]})
        current = row["parent_id"]
    return list(reversed(chain))


def _spread_ids(conn: Connection, where: str, args: tuple[object, ...], limit: int) -> list[int]:
    rows = conn.execute(
        f"SELECT id FROM (SELECT m.id, row_number() OVER (ORDER BY m.rel_path) - 1 AS rn, count(*) OVER () AS n "
        f"FROM media m {_THUMB_JOIN} WHERE {where}) WHERE rn % ((n + ? - 1) / ?) = 0 ORDER BY rn LIMIT ?",
        (*args, limit, limit, limit),
    ).fetchall()
    return [int(r[0]) for r in rows]


def folder_preview(conn: Connection, folder_id: int, samples: int = 9) -> FolderPreview:
    folder = _folder_row(conn, folder_id)
    rel = folder["rel_path"]
    where, args = subtree_media(folder)
    by_type = {
        r["type"]: (int(r["n"]), int(r["bytes"]))
        for r in conn.execute(
            f"SELECT m.type, count(*) AS n, COALESCE(sum(m.size_bytes), 0) AS bytes FROM media m "
            f"WHERE {where} GROUP BY m.type",
            args,
        )
    }
    total = sum(n for n, _ in by_type.values())
    visual = f"{where} AND m.type IN ('image', 'video')"
    ids = _spread_ids(conn, f"{visual} AND t.id IS NOT NULL", args, samples)
    if len(ids) < samples:
        missing = f"{visual} AND t.id IS NULL"
        ids += _spread_ids(conn, missing, args, samples - len(ids))
    picks: list[dict[str, object]] = []
    if ids:
        marks = ", ".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT {MEDIA_COLUMNS} FROM media m {_THUMB_JOIN} WHERE m.id IN ({marks}) "
            "ORDER BY (t.id IS NULL), m.rel_path",
            ids,
        ).fetchall()
        picks = [media_item(r) for r in rows]
    archived = "" if is_archived_path(folder["source"], rel) else f" AND NOT {archived_folder()}"
    subfolders = conn.execute(
        "SELECT count(*) FROM folder f WHERE f.source = ? AND f.rel_path != ? "
        f"AND (? = '' OR (f.rel_path >= ? AND f.rel_path < ?)){archived}",
        (folder["source"], rel, rel, rel + "/", rel + "0"),
    ).fetchone()[0]
    return {
        "samples": picks,
        "more": max(0, total - len(picks)),
        "counts": {t: by_type.get(t, (0, 0))[0] for t in ("image", "video", "zip", "pdf", "other")},
        "folders": int(subfolders),
        "bytes": sum(b for _, b in by_type.values()),
        "total": total,
    }
