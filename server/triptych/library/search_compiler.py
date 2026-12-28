from __future__ import annotations

import datetime
import re
from typing import Any

from triptych.catalog.db import Connection
from triptych.library.search_parser import (
    AndNode,
    FilterNode,
    FlagNode,
    Node,
    NotNode,
    OrNode,
    TextNode,
    parse_query,
)

_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(b|bytes|kb|k|mb|m|gb|g)?$", re.IGNORECASE)
_DURATION_RE = re.compile(r"^(?:(\d+):)?(\d+)(?::(\d+))?$")
_DURATION_UNITS_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr)?$", re.IGNORECASE)


def parse_bytes(val: str) -> int | None:
    m = _SIZE_RE.match(val.strip())
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "b").lower()
    if unit in ("g", "gb"):
        return int(num * 1024 * 1024 * 1024)
    if unit in ("m", "mb"):
        return int(num * 1024 * 1024)
    if unit in ("k", "kb"):
        return int(num * 1024)
    return int(num)


def parse_duration_ms(val: str) -> int | None:
    raw = val.strip()
    m_unit = _DURATION_UNITS_RE.match(raw)
    if m_unit:
        num = float(m_unit.group(1))
        unit = (m_unit.group(2) or "s").lower()
        if unit in ("h", "hr"):
            return int(num * 3600 * 1000)
        if unit in ("m", "min"):
            return int(num * 60 * 1000)
        return int(num * 1000)
    m_colon = _DURATION_RE.match(raw)
    if m_colon:
        p1, p2, p3 = m_colon.groups()
        if p3 is not None and p1 is not None:
            # h:m:s
            return (int(p1) * 3600 + int(p2) * 60 + int(p3)) * 1000
        if p1 is not None:
            # m:s
            return (int(p1) * 60 + int(p2)) * 1000
        return int(p2) * 1000
    return None


def parse_aspect(val: str) -> float | None:
    raw = val.strip().lower()
    if "x" in raw:
        w, _, h = raw.partition("x")
        try:
            return float(w) / float(h)
        except (ValueError, ZeroDivisionError):
            return None
    if ":" in raw:
        w, _, h = raw.partition(":")
        try:
            return float(w) / float(h)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(raw)
    except ValueError:
        return None


def parse_date_ms(val: str) -> tuple[int, int] | None:
    # Returns (start_ms, end_ms) for range
    raw = val.strip().lower()
    now = datetime.datetime.now(datetime.UTC)
    if raw == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + datetime.timedelta(days=1)
        return int(start.timestamp() * 1000), int(end.timestamp() * 1000)
    if raw == "yesterday":
        start = (now - datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + datetime.timedelta(days=1)
        return int(start.timestamp() * 1000), int(end.timestamp() * 1000)
    m_rel = re.match(r"^(\d+)\s*([dmwy])$", raw)
    if m_rel:
        num = int(m_rel.group(1))
        unit = m_rel.group(2)
        days = num * 1 if unit == "d" else num * 30 if unit == "m" else num * 7 if unit == "w" else num * 365
        start = now - datetime.timedelta(days=days)
        return int(start.timestamp() * 1000), int(now.timestamp() * 1000)
    # Check YYYY-MM-DD
    for fmt, delta in [
        ("%Y-%m-%d", datetime.timedelta(days=1)),
        ("%Y-%m", datetime.timedelta(days=31)),
        ("%Y", datetime.timedelta(days=366)),
    ]:
        try:
            dt = datetime.datetime.strptime(raw, fmt).replace(tzinfo=datetime.UTC)
            return int(dt.timestamp() * 1000), int((dt + delta).timestamp() * 1000)
        except ValueError:
            continue
    return None


def _ancestry_suffix_matches(conn: Connection, tag_id: int, suffix: list[str]) -> bool:
    cur: int | None = tag_id
    for expected in reversed(suffix):
        if cur is None:
            return False
        row = conn.execute("SELECT name, parent_id FROM tag WHERE id = ?", (cur,)).fetchone()
        if row is None or str(row["name"]).lower() != expected.lower():
            return False
        cur = row["parent_id"]
    return True


def _resolve_tag_ids(conn: Connection, path_or_name: str) -> list[int]:
    norm = path_or_name.strip().replace(":", "/").strip("/")
    if not norm:
        return []
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return []
    leaf = parts[-1]
    rows = conn.execute("SELECT id FROM tag WHERE lower(name) = lower(?)", (leaf,)).fetchall()
    if len(parts) == 1:
        return [int(r["id"]) for r in rows]
    return [int(r["id"]) for r in rows if _ancestry_suffix_matches(conn, int(r["id"]), parts)]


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


def _direct_child_ids(conn: Connection, parent_ids: list[int]) -> list[int]:
    if not parent_ids:
        return []
    children: list[int] = []
    for pid in parent_ids:
        for r in conn.execute("SELECT id FROM tag WHERE parent_id = ?", (pid,)).fetchall():
            tid = int(r["id"])
            if tid not in children:
                children.append(tid)
    return children


def find_tag_ids(conn: Connection, path_or_name: str, *, exact: bool = False, children_only: bool = False) -> list[int]:
    raw = path_or_name.strip()
    if children_only or raw.endswith("/*"):
        parent_ref = raw[:-2] if raw.endswith("/*") else raw
        parents = _resolve_tag_ids(conn, parent_ref)
        return _direct_child_ids(conn, parents)
    resolved = _resolve_tag_ids(conn, raw)
    if exact:
        return resolved
    return _descendant_ids(conn, resolved)


def tagged_condition(tag_ids: list[int], alias: str = "m") -> tuple[str, list[int]]:
    placeholders = ",".join("?" for _ in tag_ids)
    tagged_folders = f"folder_tag ft JOIN folder f ON f.id = ft.folder_id WHERE ft.tag_id IN ({placeholders})"
    sql = (
        f"{alias}.id IN (SELECT media_id FROM media_tag WHERE tag_id IN ({placeholders}) "
        "UNION ALL SELECT tm.id FROM media tm JOIN "
        f"(SELECT f.source, f.rel_path FROM {tagged_folders} AND f.rel_path != '') tf ON tm.source = tf.source "
        "AND tm.rel_path >= tf.rel_path || '/' AND tm.rel_path < tf.rel_path || '0' "
        f"UNION ALL SELECT tm.id FROM media tm WHERE tm.source IN (SELECT f.source FROM {tagged_folders} "
        "AND f.rel_path = ''))"
    )
    return sql, [*tag_ids, *tag_ids, *tag_ids]


class Compiler:
    def __init__(self, conn: Connection, current_folder_id: int | None = None) -> None:
        self.conn = conn
        self.current_folder_id = current_folder_id
        self.params: list[Any] = []

    def compile(self, node: Node) -> str:
        match node:
            case AndNode(children):
                if not children:
                    return "1=1"
                parts = [self.compile(c) for c in children]
                return "(" + " AND ".join(parts) + ")"
            case OrNode(children):
                if not children:
                    return "1=1"
                parts = [self.compile(c) for c in children]
                return "(" + " OR ".join(parts) + ")"
            case NotNode(child):
                sub = self.compile(child)
                return f"(NOT ({sub}))"
            case TextNode(text, quoted):
                clean = text.strip()
                if not clean:
                    return "1=1"
                # FTS prefix search
                fts_query = f'"{clean}"*' if not quoted else f'"{clean}"'
                self.params.append(fts_query)
                return "m.id IN (SELECT rowid FROM media_fts WHERE media_fts MATCH ?)"
            case FlagNode(name):
                return self._compile_flag(name)
            case FilterNode(field, op, value):
                return self._compile_filter(field, op, value)
            case _:
                return "1=1"

    def _tagged(self, tag_ids: list[int]) -> str:
        sql, params = tagged_condition(tag_ids)
        self.params.extend(params)
        return sql

    def _compile_flag(self, name: str) -> str:
        match name:
            case "favorite" | "important":
                return "m.important_effective = 1"
            case "untagged":
                return "m.tag_count = 0"
            case "image":
                return "m.type = 'image'"
            case "video":
                return "m.type = 'video'"
            case "zip":
                return "m.type = 'zip'"
            case "pdf":
                return "m.type = 'pdf'"
            case "folder":
                return "0=1"  # Folders are not returned by media search query
            case "duplicate":
                return (
                    "m.content_hash IN (SELECT content_hash FROM media "
                    "WHERE content_hash IS NOT NULL GROUP BY content_hash, size_bytes HAVING count(*) > 1)"
                )
            case "cloud":
                return "m.sync_state = 'cloud'"
            case "cached":
                return "m.sync_state = 'cached'"
            case "synced":
                return "m.sync_state = 'pinned'"
            case "local":
                return "m.source = 'local'"
            case "portrait":
                return "(m.aspect IS NOT NULL AND m.aspect < 0.95)"
            case "landscape":
                return "(m.aspect IS NOT NULL AND m.aspect > 1.05)"
            case "square":
                return "(m.aspect IS NOT NULL AND m.aspect BETWEEN 0.95 AND 1.05)"
            case _:
                return "1=1"

    def _compile_filter(self, field: str, op: str, value: str) -> str:
        # Handle range op '..'
        if ".." in value:
            v1, _, v2 = value.partition("..")
            return f"({self._compile_filter(field, '>=', v1)} AND {self._compile_filter(field, '<=', v2)})"

        norm_op = "=" if op in (":", "is") else "!=" if op in ("!=", "is not") else op

        match field:
            case "name":
                val = value.replace("*", "%")
                self.params.append(val)
                return f"m.name {'NOT LIKE' if norm_op == '!=' else 'LIKE'} ?"
            case "ext":
                self.params.append(value.lower().lstrip("."))
                return f"lower(m.ext) {norm_op} ?"
            case "type":
                self.params.append(value.lower())
                return f"m.type {norm_op} ?"
            case "source":
                self.params.append(value.lower())
                return f"m.source {norm_op} ?"
            case "size":
                bytes_val = parse_bytes(value)
                if bytes_val is None:
                    return "1=1"
                self.params.append(bytes_val)
                return f"m.size_bytes {norm_op} ?"
            case "duration":
                dur_ms = parse_duration_ms(value)
                if dur_ms is None:
                    return "1=1"
                self.params.append(dur_ms)
                return f"m.duration_ms {norm_op} ?"
            case "width" | "height":
                try:
                    num = int(value)
                except ValueError:
                    return "1=1"
                self.params.append(num)
                col = "m.width" if field == "width" else "m.height"
                return f"{col} {norm_op} ?"
            case "aspect":
                asp = parse_aspect(value)
                if asp is None:
                    return "1=1"
                self.params.append(asp)
                return f"m.aspect {norm_op} ?"
            case "res":
                res_low = value.lower()
                pixels = (
                    3840 * 2160
                    if res_low in ("4k", "uhd")
                    else 1920 * 1080
                    if res_low == "1080p"
                    else 1280 * 720
                    if res_low == "720p"
                    else 0
                )
                self.params.append(pixels)
                return "m.pixels >= ?"
            case "orientation":
                return self._compile_flag(value.lower())
            case "taken" | "modified" | "created":
                col = "m.taken_sort" if field == "taken" else "m.mtime"
                dt_range = parse_date_ms(value)
                if dt_range is None:
                    return "1=1"
                start_ms, end_ms = dt_range
                if norm_op == ">":
                    self.params.append(end_ms)
                    return f"{col} > ?"
                if norm_op in ("<", "<="):
                    self.params.append(start_ms)
                    return f"{col} < ?"
                # Equals: in date range
                self.params.extend([start_ms, end_ms])
                return f"({col} >= ? AND {col} < ?)"
            case "tag" | "group":
                exact = op == ":=" or (field == "tag" and value.startswith("=") and op in (":", "="))
                raw = value[1:] if exact and value.startswith("=") and op != ":=" else value
                children_only = raw.endswith("/*")
                # group: is a deprecated alias for inclusive parent search
                tag_ids = find_tag_ids(
                    self.conn,
                    raw,
                    exact=exact and field == "tag",
                    children_only=children_only,
                )
                if not tag_ids:
                    return "0=1" if norm_op in ("=", ":=") else "1=1"
                clause = self._tagged(tag_ids)
                return f"NOT {clause}" if norm_op == "!=" else clause
            case "in":
                if value.lower() == "here" and self.current_folder_id is not None:
                    self.params.append(self.current_folder_id)
                    return f"m.folder_id {norm_op} ?"
                # Folder path
                self.params.append(f"%{value.strip('/')}%")
                return "m.folder_id IN (SELECT id FROM folder WHERE rel_path LIKE ?)"
            case "project":
                escaped = value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = escaped.replace("*", "%")
                self.params.extend((pattern, pattern))
                placed = (
                    "SELECT pa.media_id FROM panel pa JOIN slide s ON s.id = pa.slide_id "
                    "JOIN project p ON p.id = s.project_id "
                    "WHERE p.name LIKE ? ESCAPE '\\' AND pa.media_id IS NOT NULL "
                    "UNION SELECT c.media_id FROM clip c JOIN panel pa ON pa.id = c.panel_id "
                    "JOIN slide s ON s.id = pa.slide_id JOIN project p ON p.id = s.project_id "
                    "WHERE p.name LIKE ? ESCAPE '\\' AND c.media_id IS NOT NULL"
                )
                return f"m.id {'NOT IN' if norm_op == '!=' else 'IN'} ({placed})"
            case _:
                return "1=1"


def compile_query(query: str | Node, conn: Connection, current_folder_id: int | None = None) -> tuple[str, list[Any]]:
    node = parse_query(query) if isinstance(query, str) else query
    compiler = Compiler(conn, current_folder_id)
    where = compiler.compile(node)
    return where, compiler.params
