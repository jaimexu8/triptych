from __future__ import annotations

import json
import secrets
from typing import Any

from triptych.catalog.db import Connection
from triptych.drive.outbox import enqueue
from triptych.drive.shared import queue_appdata

FORMAT = 1
PREFIX = "triptych-project-"


def _uid() -> str:
    return secrets.token_hex(5)


def appdata_name(uid: str) -> str:
    return f"{PREFIX}{uid}.json"


def ensure_project_uid(conn: Connection, project_id: int) -> str:
    row = conn.execute("SELECT uid FROM project WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"Project {project_id} not found")
    if row["uid"]:
        return str(row["uid"])
    uid = _uid()
    conn.execute("UPDATE project SET uid = ? WHERE id = ?", (uid, project_id))
    return uid


def _cancel_pending_appdata(conn: Connection, name: str) -> None:
    for row in conn.execute(
        "SELECT id, payload FROM sync_queue WHERE op = 'appdata' AND status = 'pending'"
    ).fetchall():
        payload = json.loads(row["payload"])
        if payload.get("name") == name:
            conn.execute("DELETE FROM sync_queue WHERE id = ?", (row["id"],))


def _media_ref(conn: Connection, media_id: int | None) -> dict[str, Any] | None:
    if media_id is None:
        return None
    row = conn.execute(
        """
        SELECT m.source, m.drive_file_id, m.rel_path, m.content_hash, m.size_bytes, lf.host_path
        FROM media m
        LEFT JOIN local_folder lf ON lf.id = m.local_folder_id
        WHERE m.id = ?
        """,
        (media_id,),
    ).fetchone()
    if row is None:
        return None
    if row["source"] == "drive" and row["drive_file_id"]:
        return {"kind": "drive", "file_id": str(row["drive_file_id"])}
    return {
        "kind": "local",
        "folder": str(row["host_path"] or ""),
        "rel_path": str(row["rel_path"] or ""),
        "content_hash": str(row["content_hash"]) if row["content_hash"] else None,
        "size_bytes": int(row["size_bytes"]) if row["size_bytes"] is not None else None,
    }


def resolve_media_ref(conn: Connection, ref: dict[str, Any] | None) -> int | None:
    if not ref:
        return None
    kind = ref.get("kind")
    if kind == "drive":
        file_id = ref.get("file_id")
        if not file_id:
            return None
        row = conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (file_id,)).fetchone()
        return int(row["id"]) if row else None
    if kind == "local":
        content_hash = ref.get("content_hash")
        size_bytes = ref.get("size_bytes")
        if content_hash and size_bytes is not None:
            row = conn.execute(
                "SELECT id FROM media WHERE content_hash = ? AND size_bytes = ? AND status != 'missing' LIMIT 1",
                (content_hash, size_bytes),
            ).fetchone()
            if row:
                return int(row["id"])
        folder = ref.get("folder") or ""
        rel_path = ref.get("rel_path") or ""
        if folder and rel_path:
            row = conn.execute(
                """
                SELECT m.id FROM media m
                JOIN local_folder lf ON lf.id = m.local_folder_id
                WHERE lf.host_path = ? AND m.rel_path = ? AND m.status != 'missing'
                LIMIT 1
                """,
                (folder, rel_path),
            ).fetchone()
            if row:
                return int(row["id"])
    return None


def export_project(conn: Connection, project_id: int) -> bytes:
    uid = ensure_project_uid(conn, project_id)
    p = conn.execute("SELECT * FROM project WHERE id = ?", (project_id,)).fetchone()
    if p is None:
        raise FileNotFoundError(f"Project {project_id} not found")

    slides: list[dict[str, Any]] = []
    for s in conn.execute("SELECT * FROM slide WHERE project_id = ? ORDER BY position", (project_id,)).fetchall():
        panels: list[dict[str, Any]] = []
        for pa in conn.execute("SELECT * FROM panel WHERE slide_id = ? ORDER BY panel_index", (s["id"],)).fetchall():
            panels.append(
                {
                    "panel_index": int(pa["panel_index"]),
                    "media": _media_ref(conn, int(pa["media_id"]) if pa["media_id"] is not None else None),
                    "fit": pa["fit"],
                    "focal_x": float(pa["focal_x"]),
                    "focal_y": float(pa["focal_y"]),
                    "in_point": float(pa["in_point"]) if pa["in_point"] is not None else None,
                    "out_point": float(pa["out_point"]) if pa["out_point"] is not None else None,
                    "loop": bool(pa["loop"]),
                    "unmuted": bool(pa["unmuted"]),
                    "locked": bool(pa["locked"]),
                    "rule": pa["rule"],
                    "pick_order": pa["pick_order"],
                    "manual_pick": bool(pa["manual_pick"]),
                    "clips": [
                        {
                            "media": _media_ref(conn, int(c["media_id"]) if c["media_id"] is not None else None),
                            "in_point": float(c["in_point"]),
                            "out_point": float(c["out_point"]) if c["out_point"] is not None else None,
                            "duration": float(c["duration"]) if c["duration"] is not None else None,
                            "muted": bool(c["muted"]),
                        }
                        for c in conn.execute(
                            "SELECT * FROM clip WHERE panel_id = ? ORDER BY position, id", (pa["id"],)
                        ).fetchall()
                    ],
                }
            )
        tray: list[dict[str, Any]] = []
        for tr in conn.execute(
            "SELECT media_id, position FROM slide_tray WHERE slide_id = ? ORDER BY position", (s["id"],)
        ).fetchall():
            tray.append({"position": int(tr["position"]), "media": _media_ref(conn, int(tr["media_id"]))})
        custom = None
        if s["custom_layout_json"]:
            custom = json.loads(str(s["custom_layout_json"]))
        slides.append(
            {
                "position": int(s["position"]),
                "layout_preset": str(s["layout_preset"]),
                "custom_layout": custom,
                "duration_override": float(s["duration_override"]) if s["duration_override"] is not None else None,
                "panels": panels,
                "tray": tray,
            }
        )

    doc = {
        "format": FORMAT,
        "uid": uid,
        "name": str(p["name"]),
        "kind": str(p["kind"]),
        "width": int(p["width"]),
        "height": int(p["height"]),
        "bg_color": str(p["bg_color"]),
        "gap": int(p["gap"]),
        "margin": int(p["margin"]),
        "default_fit": str(p["default_fit"]),
        "default_image_duration": float(p["default_image_duration"]),
        "crossfade": float(p["crossfade"]),
        "created_at": int(p["created_at"]),
        "updated_at": int(p["updated_at"]),
        "slides": slides,
    }
    return json.dumps(doc).encode()


def queue_project(conn: Connection, project_id: int) -> None:
    row = conn.execute("SELECT root_folder_id FROM drive_state WHERE id = 1").fetchone()
    if not row or not row["root_folder_id"]:
        return
    uid = ensure_project_uid(conn, project_id)
    name = appdata_name(uid)
    _cancel_pending_appdata(conn, name)
    queue_appdata(conn, name, export_project(conn, project_id))


def queue_project_delete(conn: Connection, uid: str | None) -> None:
    if not uid:
        return
    row = conn.execute("SELECT root_folder_id FROM drive_state WHERE id = 1").fetchone()
    if not row or not row["root_folder_id"]:
        return
    name = appdata_name(uid)
    _cancel_pending_appdata(conn, name)
    enqueue(conn, "appdata", name=name, delete=True)


def _insert_project_from_doc(conn: Connection, doc: dict[str, Any], *, name: str | None = None) -> int:
    cur = conn.execute(
        """
        INSERT INTO project (
            uid, name, kind, width, height, bg_color, gap, margin, default_fit, default_image_duration,
            crossfade, created_at, updated_at, published, drive_file_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (
            doc["uid"],
            name or str(doc["name"]),
            _doc_kind(doc),
            int(doc["width"]),
            int(doc["height"]),
            str(doc["bg_color"]),
            int(doc["gap"]),
            int(doc["margin"]),
            str(doc["default_fit"]),
            float(doc["default_image_duration"]),
            float(doc["crossfade"]),
            int(doc["created_at"]),
            int(doc["updated_at"]),
            appdata_name(str(doc["uid"])),
        ),
    )
    if cur.lastrowid is None:
        raise RuntimeError("failed to insert synced project")
    pid = int(cur.lastrowid)
    _replace_slides(conn, pid, doc.get("slides", []))
    return pid


def _replace_slides(conn: Connection, project_id: int, slides: list[dict[str, Any]]) -> None:
    conn.execute("DELETE FROM slide WHERE project_id = ?", (project_id,))
    for s in slides:
        custom = s.get("custom_layout")
        cur = conn.execute(
            """
            INSERT INTO slide (project_id, position, layout_preset, custom_layout_json, duration_override)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                project_id,
                int(s["position"]),
                str(s.get("layout_preset") or "row-3"),
                json.dumps(custom) if custom is not None else None,
                float(s["duration_override"]) if s.get("duration_override") is not None else None,
            ),
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to insert synced slide")
        sid = int(cur.lastrowid)
        for pa in s.get("panels", []):
            mid = resolve_media_ref(conn, pa.get("media"))
            panel_cur = conn.execute(
                """
                INSERT INTO panel (
                    slide_id, panel_index, media_id, fit, focal_x, focal_y, in_point, out_point,
                    loop, unmuted, locked, rule, pick_order, manual_pick
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    int(pa["panel_index"]),
                    mid,
                    pa.get("fit"),
                    float(pa.get("focal_x", 0.5)),
                    float(pa.get("focal_y", 0.5)),
                    float(pa["in_point"]) if pa.get("in_point") is not None else None,
                    float(pa["out_point"]) if pa.get("out_point") is not None else None,
                    int(bool(pa.get("loop", True))),
                    int(bool(pa.get("unmuted", False))),
                    int(bool(pa.get("locked", False))),
                    pa.get("rule"),
                    str(pa.get("pick_order") or "random"),
                    int(bool(pa.get("manual_pick", False))),
                ),
            )
            if panel_cur.lastrowid is None:
                raise RuntimeError("failed to insert synced panel")
            conn.executemany(
                """
                INSERT INTO clip (panel_id, position, media_id, in_point, out_point, duration, muted)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        int(panel_cur.lastrowid),
                        pos,
                        resolve_media_ref(conn, c.get("media")),
                        max(0.0, float(c.get("in_point") or 0.0)),
                        float(c["out_point"]) if c.get("out_point") is not None else None,
                        float(c["duration"]) if c.get("duration") is not None else None,
                        int(bool(c.get("muted", False))),
                    )
                    for pos, c in enumerate(pa.get("clips", []))
                ],
            )
        for tr in s.get("tray", []):
            mid = resolve_media_ref(conn, tr.get("media"))
            if mid is None:
                continue
            conn.execute(
                "INSERT INTO slide_tray (slide_id, media_id, position) VALUES (?, ?, ?)",
                (sid, mid, int(tr.get("position", 0))),
            )


def _doc_kind(doc: dict[str, Any]) -> str:
    return "video" if doc.get("kind") == "video" else "slides"


def import_project(conn: Connection, data: bytes) -> None:
    doc: dict[str, Any] = json.loads(data)
    uid = str(doc["uid"])
    remote_updated = int(doc["updated_at"])
    local = conn.execute("SELECT id, name, updated_at, published FROM project WHERE uid = ?", (uid,)).fetchone()

    if local is None:
        _cancel_pending_appdata(conn, appdata_name(uid))
        _insert_project_from_doc(conn, doc)
        return

    local_id = int(local["id"])
    local_updated = int(local["updated_at"])
    if remote_updated < local_updated:
        return
    if remote_updated == local_updated:
        conn.execute(
            "UPDATE project SET published = 1, drive_file_id = ? WHERE id = ?",
            (appdata_name(uid), local_id),
        )
        _cancel_pending_appdata(conn, appdata_name(uid))
        return

    # Remote is newer. If local still has unpublished edits, keep them as a conflicted copy.
    if not bool(local["published"]):
        _cancel_pending_appdata(conn, appdata_name(uid))
        conflict_uid = _uid()
        conn.execute(
            "UPDATE project SET uid = ?, name = ?, published = 0, drive_file_id = NULL WHERE id = ?",
            (conflict_uid, f"{local['name']} (conflicted copy)", local_id),
        )
        queue_project(conn, local_id)
        _insert_project_from_doc(conn, doc)
        return

    _cancel_pending_appdata(conn, appdata_name(uid))
    conn.execute(
        """
        UPDATE project SET
            name = ?, kind = ?, width = ?, height = ?, bg_color = ?, gap = ?, margin = ?,
            default_fit = ?, default_image_duration = ?, crossfade = ?,
            created_at = ?, updated_at = ?, published = 1, drive_file_id = ?
        WHERE id = ?
        """,
        (
            str(doc["name"]),
            _doc_kind(doc),
            int(doc["width"]),
            int(doc["height"]),
            str(doc["bg_color"]),
            int(doc["gap"]),
            int(doc["margin"]),
            str(doc["default_fit"]),
            float(doc["default_image_duration"]),
            float(doc["crossfade"]),
            int(doc["created_at"]),
            remote_updated,
            appdata_name(uid),
            local_id,
        ),
    )
    _replace_slides(conn, local_id, doc.get("slides", []))


def sync_projects_from_drive(conn: Connection, names_and_data: list[tuple[str, bytes]]) -> list[str]:
    """Import remote project files. Returns local uids that still need publishing."""
    seen_uids: set[str] = set()
    for _name, data in names_and_data:
        doc = json.loads(data)
        seen_uids.add(str(doc["uid"]))
        import_project(conn, data)

    need_publish: list[str] = []
    for row in conn.execute("SELECT id, uid, published FROM project WHERE uid IS NOT NULL").fetchall():
        uid = str(row["uid"])
        if uid not in seen_uids or not bool(row["published"]):
            need_publish.append(uid)
            queue_project(conn, int(row["id"]))
    return need_publish
