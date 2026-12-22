from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Literal, TypedDict, cast

from triptych.catalog.db import Connection, Row, now_ms, transaction
from triptych.drive.projects_shared import queue_project, queue_project_delete
from triptych.library import actions

LayoutPreset = Literal["full", "row-2", "row-3", "row-4", "grid-2x2", "large-left-2-stacked", "col-3", "custom"]
ProjectKind = Literal["video", "slides"]
Fit = Literal["cover", "contain"]
PickOrder = Literal["random", "name", "date", "duration"]
Rotation = Literal[0, 90, 180, 270]
MIN_ZOOM = 1.0
MAX_ZOOM = 5.0


class Rect(TypedDict):
    x: float
    y: float
    w: float
    h: float


PRESET_LAYOUTS: dict[str, list[Rect]] = {
    "full": [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}],
    "row-2": [
        {"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0},
        {"x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0},
    ],
    "row-3": [
        {"x": 0.0, "y": 0.0, "w": 1.0 / 3.0, "h": 1.0},
        {"x": 1.0 / 3.0, "y": 0.0, "w": 1.0 / 3.0, "h": 1.0},
        {"x": 2.0 / 3.0, "y": 0.0, "w": 1.0 / 3.0, "h": 1.0},
    ],
    "row-4": [
        {"x": 0.0, "y": 0.0, "w": 0.25, "h": 1.0},
        {"x": 0.25, "y": 0.0, "w": 0.25, "h": 1.0},
        {"x": 0.5, "y": 0.0, "w": 0.25, "h": 1.0},
        {"x": 0.75, "y": 0.0, "w": 0.25, "h": 1.0},
    ],
    "grid-2x2": [
        {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5},
        {"x": 0.5, "y": 0.0, "w": 0.5, "h": 0.5},
        {"x": 0.0, "y": 0.5, "w": 0.5, "h": 0.5},
        {"x": 0.5, "y": 0.5, "w": 0.5, "h": 0.5},
    ],
    "large-left-2-stacked": [
        {"x": 0.0, "y": 0.0, "w": 2.0 / 3.0, "h": 1.0},
        {"x": 2.0 / 3.0, "y": 0.0, "w": 1.0 / 3.0, "h": 0.5},
        {"x": 2.0 / 3.0, "y": 0.5, "w": 1.0 / 3.0, "h": 0.5},
    ],
    "col-3": [
        {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0 / 3.0},
        {"x": 0.0, "y": 1.0 / 3.0, "w": 1.0, "h": 1.0 / 3.0},
        {"x": 0.0, "y": 2.0 / 3.0, "w": 1.0, "h": 1.0 / 3.0},
    ],
}

PROJECT_SETTINGS = frozenset(
    {"name", "width", "height", "bg_color", "gap", "margin", "default_fit", "default_image_duration", "crossfade"}
)
_PANEL_FIELDS = frozenset(
    {
        "media_id",
        "fit",
        "focal_x",
        "focal_y",
        "rotation",
        "mirror",
        "zoom",
        "in_point",
        "out_point",
        "loop",
        "unmuted",
        "locked",
        "rule",
        "pick_order",
        "manual_pick",
    }
)
_PANEL_NULLABLE = frozenset({"media_id", "fit", "in_point", "out_point", "rule"})
_PANEL_COPY_COLUMNS = ", ".join(("panel_index", *sorted(_PANEL_FIELDS - {"media_id"}), "media_id"))
_FULL_FRAME: Rect = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
_PROJECT_COLUMNS = """
    p.id, p.name, p.kind, p.width, p.height, p.bg_color, p.gap, p.margin, p.default_fit, p.default_image_duration,
    p.crossfade, p.created_at, p.updated_at, p.drive_file_id
"""
_CLIP_FIELDS = frozenset({"in_point", "out_point", "duration", "muted"})
_MIN_CLIP_SECONDS = 0.1


class ProjectEditError(ValueError):
    pass


def normalize_rule(rule: str | None) -> str:
    return " ".join((rule or "").split())


def get_layout_panels(preset: str, custom_json: str | None = None) -> list[Rect]:
    if custom_json:
        data: object = json.loads(custom_json)
        if isinstance(data, list) and data:
            rects = cast(list[dict[str, float]], data)
            return [{"x": float(r["x"]), "y": float(r["y"]), "w": float(r["w"]), "h": float(r["h"])} for r in rects]
    return PRESET_LAYOUTS.get(preset, PRESET_LAYOUTS["row-3"])


def require_slide(conn: Connection, project_id: int, slide_id: int) -> Row:
    row: Row | None = conn.execute(
        "SELECT * FROM slide WHERE id = ? AND project_id = ?", (slide_id, project_id)
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Slide {slide_id} not found in project {project_id}")
    return row


def require_panel(conn: Connection, project_id: int, panel_id: int) -> Row:
    row: Row | None = conn.execute(
        """
        SELECT pa.* FROM panel pa JOIN slide s ON s.id = pa.slide_id
        WHERE pa.id = ? AND s.project_id = ?
        """,
        (panel_id, project_id),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Panel {panel_id} not found in project {project_id}")
    return row


def _require_project(conn: Connection, project_id: int) -> None:
    if conn.execute("SELECT 1 FROM project WHERE id = ?", (project_id,)).fetchone() is None:
        raise FileNotFoundError(f"Project {project_id} not found")


def _require_media(conn: Connection, media_ids: Sequence[int | None]) -> None:
    wanted = {m for m in media_ids if m is not None}
    if not wanted:
        return
    found = {
        int(r["id"])
        for r in conn.execute(
            "SELECT id FROM media WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(wanted)),)
        )
    }
    if missing := wanted - found:
        raise FileNotFoundError(f"Media {min(missing)} not found")


@contextmanager
def editing(conn: Connection, project_id: int) -> Generator[None]:
    with transaction(conn):
        _require_project(conn, project_id)
        before = actions.project_snapshot(conn, project_id)
        yield
        after = actions.project_snapshot(conn, project_id)
        if before is not None and after is not None and _same_content(before, after):
            return
        conn.execute(
            "UPDATE project SET updated_at = ?, published = 0 WHERE id = ?",
            (now_ms(), project_id),
        )
        actions.log_project_edit(conn, before, actions.project_snapshot(conn, project_id))
        queue_project(conn, project_id)


def _same_content(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    return all(before[k] == after[k] for k in ("project", "slides", "panels", "tray", "clips"))


def project_kind(conn: Connection, project_id: int) -> ProjectKind:
    row = conn.execute("SELECT kind FROM project WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"Project {project_id} not found")
    return "video" if row["kind"] == "video" else "slides"


def _require_images_for_slides(conn: Connection, project_id: int, media_ids: Sequence[int | None]) -> None:
    wanted = sorted({m for m in media_ids if m is not None})
    if not wanted or project_kind(conn, project_id) != "slides":
        return
    videos = conn.execute(
        "SELECT 1 FROM media WHERE type = 'video' AND id IN (SELECT value FROM json_each(?)) LIMIT 1",
        (json.dumps(wanted),),
    ).fetchone()
    if videos is not None:
        raise ProjectEditError("Slides use images only. Create a video project to use videos.")


def project_media(conn: Connection, project_id: int, *, exclude_panels: frozenset[int] = frozenset()) -> set[int]:
    rows = conn.execute(
        """
        SELECT pa.id, pa.media_id FROM panel pa JOIN slide s ON s.id = pa.slide_id
        WHERE s.project_id = ? AND pa.media_id IS NOT NULL
        """,
        (project_id,),
    )
    return {int(r["media_id"]) for r in rows if int(r["id"]) not in exclude_panels}


def _project_dict(r: Row) -> dict[str, Any]:
    return {
        "id": int(r["id"]),
        "name": str(r["name"]),
        "kind": "video" if r["kind"] == "video" else "slides",
        "width": int(r["width"]),
        "height": int(r["height"]),
        "bg_color": str(r["bg_color"]),
        "gap": int(r["gap"]),
        "margin": int(r["margin"]),
        "default_fit": str(r["default_fit"]),
        "default_image_duration": float(r["default_image_duration"]),
        "crossfade": float(r["crossfade"]),
        "created_at": int(r["created_at"]),
        "updated_at": int(r["updated_at"]),
        "drive_file_id": r["drive_file_id"],
    }


def list_projects(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT {_PROJECT_COLUMNS},
               (SELECT count(*) FROM slide s WHERE s.project_id = p.id) AS slides_count,
               coalesce(
                   (SELECT pa.media_id
                    FROM slide s
                    JOIN panel pa ON pa.slide_id = s.id
                    JOIN media m ON m.id = pa.media_id
                    WHERE s.project_id = p.id AND m.status != 'missing'
                    ORDER BY s.position, pa.panel_index
                    LIMIT 1),
                   (SELECT c.media_id
                    FROM slide s
                    JOIN panel pa ON pa.slide_id = s.id
                    JOIN clip c ON c.panel_id = pa.id
                    JOIN media m ON m.id = c.media_id
                    WHERE s.project_id = p.id AND m.status != 'missing'
                    ORDER BY s.position, pa.panel_index, c.position
                    LIMIT 1)
               ) AS first_thumb_media_id
        FROM project p
        ORDER BY p.updated_at DESC, p.id DESC
        """
    ).fetchall()
    return [
        {
            **_project_dict(r),
            "slides_count": int(r["slides_count"]),
            "first_thumb_media_id": int(r["first_thumb_media_id"]) if r["first_thumb_media_id"] is not None else None,
        }
        for r in rows
    ]


def _panel_dict(pa: Row, layout: list[Rect]) -> tuple[dict[str, Any], float | None]:
    idx = int(pa["panel_index"])
    mid = pa["media_id"]
    media_info: dict[str, Any] | None = None
    source_deleted = False
    video_duration: float | None = None
    if mid is not None:
        if pa["media_name"] is None or pa["media_status"] == "missing":
            source_deleted = True
        else:
            dur = float(pa["media_duration_ms"]) / 1000.0 if pa["media_duration_ms"] is not None else None
            media_info = {
                "id": int(mid),
                "name": str(pa["media_name"]),
                "type": str(pa["media_type"]),
                "ext": str(pa["media_ext"]),
                "duration": dur,
                "width": pa["media_width"],
                "height": pa["media_height"],
                "has_thumb": bool(pa["media_has_thumb"]),
            }
            if pa["media_type"] == "video" and dur is not None:
                inp = float(pa["in_point"]) if pa["in_point"] is not None else 0.0
                outp = float(pa["out_point"]) if pa["out_point"] is not None else dur
                video_duration = max(0.1, outp - inp)
    panel = {
        "id": int(pa["id"]),
        "panel_index": idx,
        "geometry": layout[idx] if idx < len(layout) else _FULL_FRAME,
        "media_id": int(mid) if mid is not None else None,
        "media": media_info,
        "source_deleted": source_deleted,
        "fit": pa["fit"],
        "focal_x": float(pa["focal_x"]),
        "focal_y": float(pa["focal_y"]),
        "rotation": int(pa["rotation"]),
        "mirror": bool(pa["mirror"]),
        "zoom": float(pa["zoom"]),
        "in_point": float(pa["in_point"]) if pa["in_point"] is not None else None,
        "out_point": float(pa["out_point"]) if pa["out_point"] is not None else None,
        "loop": bool(pa["loop"]),
        "unmuted": bool(pa["unmuted"]),
        "locked": bool(pa["locked"]),
        "rule": str(pa["rule"]) if pa["rule"] is not None else None,
        "pick_order": str(pa["pick_order"]),
        "manual_pick": bool(pa["manual_pick"]),
    }
    return panel, video_duration


def _media_info(r: Row, prefix: str = "media_") -> dict[str, Any] | None:
    if r[f"{prefix}name"] is None or r[f"{prefix}status"] == "missing":
        return None
    dur_ms = r[f"{prefix}duration_ms"]
    return {
        "id": int(r["media_id"]),
        "name": str(r[f"{prefix}name"]),
        "type": str(r[f"{prefix}type"]),
        "ext": str(r[f"{prefix}ext"]),
        "duration": float(dur_ms) / 1000.0 if dur_ms is not None else None,
        "width": r[f"{prefix}width"],
        "height": r[f"{prefix}height"],
        "has_thumb": bool(r[f"{prefix}has_thumb"]),
    }


def clip_length(
    media: Mapping[str, Any] | None,
    in_point: float,
    out_point: float | None,
    duration: float | None,
    default_image_duration: float,
) -> float:
    if media is not None and media["type"] == "video":
        source = media["duration"]
        end = out_point if out_point is not None else source
        if end is None:
            return default_image_duration
        if source is not None:
            end = min(end, source)
        return max(_MIN_CLIP_SECONDS, end - in_point)
    if media is None and out_point is not None:
        return max(_MIN_CLIP_SECONDS, out_point - in_point)
    return duration if duration is not None else default_image_duration


def _clip_dict(c: Row, start: float, default_image_duration: float) -> dict[str, Any]:
    media = _media_info(c)
    in_point = float(c["in_point"])
    out_point = float(c["out_point"]) if c["out_point"] is not None else None
    stored = float(c["duration"]) if c["duration"] is not None else None
    length = clip_length(media, in_point, out_point, stored, default_image_duration)
    return {
        "id": int(c["id"]),
        "panel_id": int(c["panel_id"]),
        "position": int(c["position"]),
        "media_id": int(c["media_id"]) if c["media_id"] is not None else None,
        "media": media,
        "source_deleted": media is None,
        "in_point": in_point,
        "out_point": out_point,
        "image_duration": stored,
        "muted": bool(c["muted"]),
        "start": start,
        "duration": length,
    }


def get_project(conn: Connection, project_id: int) -> dict[str, Any]:
    p = conn.execute(f"SELECT {_PROJECT_COLUMNS} FROM project p WHERE p.id = ?", (project_id,)).fetchone()
    if p is None:
        raise FileNotFoundError(f"Project {project_id} not found")

    slide_rows = conn.execute(
        """
        SELECT id, position, layout_preset, custom_layout_json, duration_override
        FROM slide WHERE project_id = ? ORDER BY position
        """,
        (project_id,),
    ).fetchall()

    panels_by_slide: dict[int, list[Row]] = defaultdict(list)
    for pa in conn.execute(
        """
        SELECT pa.id, pa.slide_id, pa.panel_index, pa.media_id, pa.fit,
               pa.focal_x, pa.focal_y, pa.rotation, pa.mirror, pa.zoom, pa.in_point, pa.out_point,
               pa.loop, pa.unmuted, pa.locked, pa.rule, pa.pick_order, pa.manual_pick,
               m.name AS media_name, m.type AS media_type, m.ext AS media_ext,
               m.duration_ms AS media_duration_ms, m.width AS media_width,
               m.height AS media_height, m.status AS media_status,
               EXISTS (SELECT 1 FROM asset t WHERE t.media_id = m.id AND t.kind = 'thumb') AS media_has_thumb
        FROM panel pa
        JOIN slide s ON s.id = pa.slide_id
        LEFT JOIN media m ON m.id = pa.media_id
        WHERE s.project_id = ?
        ORDER BY pa.slide_id, pa.panel_index
        """,
        (project_id,),
    ):
        panels_by_slide[int(pa["slide_id"])].append(pa)

    clips_by_panel: dict[int, list[Row]] = defaultdict(list)
    for c in conn.execute(
        """
        SELECT c.id, c.panel_id, c.position, c.media_id, c.in_point, c.out_point, c.duration, c.muted,
               m.name AS media_name, m.type AS media_type, m.ext AS media_ext,
               m.duration_ms AS media_duration_ms, m.width AS media_width,
               m.height AS media_height, m.status AS media_status,
               EXISTS (SELECT 1 FROM asset t WHERE t.media_id = m.id AND t.kind = 'thumb') AS media_has_thumb
        FROM clip c
        JOIN panel pa ON pa.id = c.panel_id
        JOIN slide s ON s.id = pa.slide_id
        LEFT JOIN media m ON m.id = c.media_id
        WHERE s.project_id = ?
        ORDER BY c.panel_id, c.position, c.id
        """,
        (project_id,),
    ):
        clips_by_panel[int(c["panel_id"])].append(c)

    tray_by_slide: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for tr in conn.execute(
        """
        SELECT st.id, st.slide_id, st.media_id, st.position, m.name, m.type, m.ext, m.status,
               EXISTS (SELECT 1 FROM asset t WHERE t.media_id = m.id AND t.kind = 'thumb') AS media_has_thumb
        FROM slide_tray st
        JOIN slide s ON s.id = st.slide_id
        JOIN media m ON m.id = st.media_id
        WHERE s.project_id = ?
        ORDER BY st.slide_id, st.position
        """,
        (project_id,),
    ):
        tray_by_slide[int(tr["slide_id"])].append(
            {
                "id": int(tr["id"]),
                "media_id": int(tr["media_id"]),
                "name": str(tr["name"]),
                "type": str(tr["type"]),
                "ext": str(tr["ext"]),
                "has_thumb": bool(tr["media_has_thumb"]),
                "position": int(tr["position"]),
            }
        )

    project = _project_dict(p)
    is_video = project["kind"] == "video"
    default_image = float(project["default_image_duration"])
    slides: list[dict[str, Any]] = []
    timeline_start = 0.0
    for s in slide_rows:
        sid = int(s["id"])
        preset = str(s["layout_preset"])
        custom_json: str | None = s["custom_layout_json"]
        layout = get_layout_panels(preset, custom_json)
        panels: list[dict[str, Any]] = []
        content_lengths: list[float] = []
        for pa in panels_by_slide[sid]:
            panel, video_duration = _panel_dict(pa, layout)
            offset = 0.0
            clips: list[dict[str, Any]] = []
            for c in clips_by_panel[int(pa["id"])]:
                clip = _clip_dict(c, offset, default_image)
                offset += clip["duration"]
                clips.append(clip)
            panel["clips"] = clips
            panel["track_duration"] = offset
            panels.append(panel)
            if is_video:
                if clips:
                    content_lengths.append(offset)
            elif video_duration is not None:
                content_lengths.append(video_duration)
        dur_override = float(s["duration_override"]) if s["duration_override"] is not None else None
        if dur_override is not None:
            effective = dur_override
        elif content_lengths:
            effective = max(content_lengths)
        else:
            effective = default_image
        slides.append(
            {
                "id": sid,
                "position": int(s["position"]),
                "layout_preset": preset,
                "custom_layout": layout if custom_json else None,
                "duration_override": dur_override,
                "effective_duration": effective,
                "start": timeline_start,
                "panels": panels,
                "tray": tray_by_slide[sid],
            }
        )
        timeline_start += effective
    return {
        **project,
        "total_duration": timeline_start,
        "history": actions.project_history(conn, project_id),
        "slides": slides,
    }


def _slide_ids(conn: Connection, project_id: int) -> list[int]:
    return [
        int(r["id"]) for r in conn.execute("SELECT id FROM slide WHERE project_id = ? ORDER BY position", (project_id,))
    ]


def _write_order(conn: Connection, project_id: int, slide_ids: Sequence[int]) -> None:
    top = conn.execute("SELECT max(position) FROM slide WHERE project_id = ?", (project_id,)).fetchone()[0]
    offset = int(top or 0) + 1
    # Park every row above the current range first so UNIQUE (project_id, position) holds after each row update.
    conn.execute("UPDATE slide SET position = position + ? WHERE project_id = ?", (offset, project_id))
    conn.executemany(
        "UPDATE slide SET position = ? WHERE id = ? AND project_id = ?",
        [(pos, sid, project_id) for pos, sid in enumerate(slide_ids)],
    )


def _append_slide_row(
    conn: Connection, project_id: int, layout_preset: str, custom_json: str | None, duration: float | None
) -> int:
    cur = conn.execute(
        """
        INSERT INTO slide (project_id, position, layout_preset, custom_layout_json, duration_override)
        VALUES (?, (SELECT coalesce(max(position) + 1, 0) FROM slide WHERE project_id = ?), ?, ?, ?)
        """,
        (project_id, project_id, layout_preset, custom_json, duration),
    )
    if cur.lastrowid is None:
        raise RuntimeError("failed to insert slide")
    return int(cur.lastrowid)


def _move_slide(conn: Connection, project_id: int, slide_id: int, position: int) -> None:
    ids = [i for i in _slide_ids(conn, project_id) if i != slide_id]
    ids.insert(min(position, len(ids)), slide_id)
    _write_order(conn, project_id, ids)


def insert_slide(
    conn: Connection,
    project_id: int,
    layout_preset: str,
    custom_json: str | None = None,
    *,
    position: int | None = None,
) -> int:
    sid = _append_slide_row(conn, project_id, layout_preset, custom_json, None)
    conn.executemany(
        "INSERT INTO panel (slide_id, panel_index) VALUES (?, ?)",
        [(sid, idx) for idx in range(len(get_layout_panels(layout_preset, custom_json)))],
    )
    if position is not None:
        _move_slide(conn, project_id, sid, position)
    return sid


def _copy_slide_contents(conn: Connection, src_slide_id: int, dst_slide_id: int) -> None:
    conn.execute(
        f"""
        INSERT INTO panel (slide_id, {_PANEL_COPY_COLUMNS})
        SELECT ?, {_PANEL_COPY_COLUMNS} FROM panel WHERE slide_id = ? ORDER BY panel_index
        """,
        (dst_slide_id, src_slide_id),
    )
    conn.execute(
        """
        INSERT INTO clip (panel_id, position, media_id, in_point, out_point, duration, muted)
        SELECT dst.id, c.position, c.media_id, c.in_point, c.out_point, c.duration, c.muted
        FROM clip c
        JOIN panel src ON src.id = c.panel_id AND src.slide_id = ?
        JOIN panel dst ON dst.slide_id = ? AND dst.panel_index = src.panel_index
        ORDER BY c.panel_id, c.position
        """,
        (src_slide_id, dst_slide_id),
    )
    conn.execute(
        """
        INSERT INTO slide_tray (slide_id, media_id, position)
        SELECT ?, media_id, position FROM slide_tray WHERE slide_id = ? ORDER BY position
        """,
        (dst_slide_id, src_slide_id),
    )


def _copy_slide(conn: Connection, src: Row, dst_project_id: int) -> int:
    sid = _append_slide_row(
        conn, dst_project_id, str(src["layout_preset"]), src["custom_layout_json"], src["duration_override"]
    )
    _copy_slide_contents(conn, int(src["id"]), sid)
    return sid


def _append_tray(conn: Connection, slide_id: int, media_ids: Sequence[int]) -> None:
    top = conn.execute("SELECT max(position) FROM slide_tray WHERE slide_id = ?", (slide_id,)).fetchone()[0]
    start = int(top) + 1 if top is not None else 0
    conn.executemany(
        "INSERT INTO slide_tray (slide_id, media_id, position) VALUES (?, ?, ?)",
        [(slide_id, mid, start + i) for i, mid in enumerate(media_ids)],
    )


def create_project(
    conn: Connection,
    name: str,
    *,
    width: int = 1920,
    height: int = 1080,
    bg_color: str = "#000000",
    gap: int = 8,
    margin: int = 16,
    default_fit: Fit = "cover",
    default_image_duration: float = 5.0,
    crossfade: float = 0.0,
    kind: ProjectKind = "video",
) -> dict[str, Any]:
    now = now_ms()
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO project (
                name, kind, width, height, bg_color, gap, margin,
                default_fit, default_image_duration, crossfade, created_at, updated_at, uid, published
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, lower(hex(randomblob(5))), 0)
            """,
            (
                name,
                kind,
                width,
                height,
                bg_color,
                gap,
                margin,
                default_fit,
                default_image_duration,
                crossfade,
                now,
                now,
            ),
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to insert project")
        pid = int(cur.lastrowid)
        insert_slide(conn, pid, "full" if kind == "video" else "row-3")
        queue_project(conn, pid)
    return get_project(conn, pid)


def update_project_settings(conn: Connection, project_id: int, updates: Mapping[str, object]) -> dict[str, Any]:
    changes = {k: v for k, v in updates.items() if k in PROJECT_SETTINGS}
    with editing(conn, project_id):
        if changes:
            conn.execute(
                f"UPDATE project SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                (*changes.values(), project_id),
            )
    return get_project(conn, project_id)


def duplicate_project(conn: Connection, project_id: int, new_name: str | None = None) -> dict[str, Any]:
    now = now_ms()
    with transaction(conn):
        src = conn.execute("SELECT name FROM project WHERE id = ?", (project_id,)).fetchone()
        if src is None:
            raise FileNotFoundError(f"Project {project_id} not found")
        cur = conn.execute(
            """
            INSERT INTO project (
                name, kind, width, height, bg_color, gap, margin,
                default_fit, default_image_duration, crossfade, created_at, updated_at, uid, published
            )
            SELECT ?, kind, width, height, bg_color, gap, margin, default_fit, default_image_duration, crossfade,
                   ?, ?, lower(hex(randomblob(5))), 0
            FROM project WHERE id = ?
            """,
            (new_name or f"{src['name']} (copy)", now, now, project_id),
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to duplicate project")
        new_pid = int(cur.lastrowid)
        for s in conn.execute("SELECT * FROM slide WHERE project_id = ? ORDER BY position", (project_id,)).fetchall():
            _copy_slide(conn, s, new_pid)
        queue_project(conn, new_pid)
    return get_project(conn, new_pid)


def delete_project(conn: Connection, project_id: int) -> str:
    with transaction(conn):
        before = actions.project_snapshot(conn, project_id)
        if before is None:
            raise FileNotFoundError(f"Project {project_id} not found")
        uid_row = conn.execute("SELECT uid FROM project WHERE id = ?", (project_id,)).fetchone()
        conn.execute("DELETE FROM project WHERE id = ?", (project_id,))
        queue_project_delete(conn, str(uid_row["uid"]) if uid_row and uid_row["uid"] else None)
        return actions.log_project_edit(conn, before, None)


def add_slide(
    conn: Connection,
    project_id: int,
    layout_preset: LayoutPreset = "row-3",
    custom_layout: Sequence[Rect] | None = None,
    position: int | None = None,
) -> dict[str, Any]:
    with editing(conn, project_id):
        insert_slide(
            conn,
            project_id,
            layout_preset,
            json.dumps(list(custom_layout)) if custom_layout else None,
            position=position,
        )
    return get_project(conn, project_id)


def duplicate_slide(conn: Connection, project_id: int, slide_id: int) -> dict[str, Any]:
    with editing(conn, project_id):
        src = require_slide(conn, project_id, slide_id)
        new_sid = _copy_slide(conn, src, project_id)
        _move_slide(conn, project_id, new_sid, int(src["position"]) + 1)
    return get_project(conn, project_id)


def delete_slide(conn: Connection, project_id: int, slide_id: int) -> dict[str, Any]:
    with editing(conn, project_id):
        require_slide(conn, project_id, slide_id)
        conn.execute("DELETE FROM slide WHERE id = ?", (slide_id,))
        _write_order(conn, project_id, _slide_ids(conn, project_id))
    return get_project(conn, project_id)


def reorder_slides(conn: Connection, project_id: int, slide_ids: Sequence[int]) -> dict[str, Any]:
    with editing(conn, project_id):
        if sorted(slide_ids) != sorted(_slide_ids(conn, project_id)):
            raise ValueError("slide_ids must list every slide of the project exactly once")
        _write_order(conn, project_id, slide_ids)
    return get_project(conn, project_id)


def change_slide_layout(
    conn: Connection,
    project_id: int,
    slide_id: int,
    layout_preset: LayoutPreset,
    custom_layout: Sequence[Rect] | None = None,
) -> dict[str, Any]:
    custom_json = json.dumps(list(custom_layout)) if custom_layout else None
    target = len(get_layout_panels(layout_preset, custom_json))
    with editing(conn, project_id):
        require_slide(conn, project_id, slide_id)
        conn.execute(
            "UPDATE slide SET layout_preset = ?, custom_layout_json = ? WHERE id = ?",
            (layout_preset, custom_json, slide_id),
        )
        current = int(conn.execute("SELECT count(*) FROM panel WHERE slide_id = ?", (slide_id,)).fetchone()[0])
        if current > target:
            overflow = [
                int(r["media_id"])
                for r in conn.execute(
                    """
                    SELECT media_id FROM panel
                    WHERE slide_id = ? AND panel_index >= ? AND media_id IS NOT NULL
                    ORDER BY panel_index
                    """,
                    (slide_id, target),
                )
            ]
            _append_tray(conn, slide_id, overflow)
            _merge_overflow_clips(conn, slide_id, target)
            conn.execute("DELETE FROM panel WHERE slide_id = ? AND panel_index >= ?", (slide_id, target))
        elif current < target:
            conn.executemany(
                "INSERT INTO panel (slide_id, panel_index) VALUES (?, ?)",
                [(slide_id, idx) for idx in range(current, target)],
            )
    return get_project(conn, project_id)


def update_slide_duration(
    conn: Connection, project_id: int, slide_id: int, duration_override: float | None
) -> dict[str, Any]:
    with editing(conn, project_id):
        require_slide(conn, project_id, slide_id)
        conn.execute("UPDATE slide SET duration_override = ? WHERE id = ?", (duration_override, slide_id))
    return get_project(conn, project_id)


def update_panel(conn: Connection, project_id: int, panel_id: int, updates: Mapping[str, object]) -> dict[str, Any]:
    changes = {k: v for k, v in updates.items() if k in _PANEL_FIELDS and (v is not None or k in _PANEL_NULLABLE)}
    if "rule" in changes:
        changes["rule"] = normalize_rule(cast(str | None, changes["rule"])) or None
    with editing(conn, project_id):
        require_panel(conn, project_id, panel_id)
        if (media_id := changes.get("media_id")) is not None:
            _require_media(conn, [cast(int, media_id)])
            _require_images_for_slides(conn, project_id, [cast(int, media_id)])
        if changes:
            conn.execute(
                f"UPDATE panel SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                (*changes.values(), panel_id),
            )
    return get_project(conn, project_id)


def place_media_in_panel(conn: Connection, project_id: int, panel_id: int, media_id: int | None) -> dict[str, Any]:
    with editing(conn, project_id):
        require_panel(conn, project_id, panel_id)
        _require_media(conn, [media_id])
        _require_images_for_slides(conn, project_id, [media_id])
        conn.execute(
            "UPDATE panel SET media_id = ?, manual_pick = ? WHERE id = ?",
            (media_id, media_id is not None, panel_id),
        )
    return get_project(conn, project_id)


def fill_slide(conn: Connection, project_id: int, slide_id: int, media_ids: Sequence[int]) -> dict[str, Any]:
    with editing(conn, project_id):
        require_slide(conn, project_id, slide_id)
        _require_media(conn, media_ids)
        if project_kind(conn, project_id) == "video":
            first = conn.execute(
                "SELECT id FROM panel WHERE slide_id = ? ORDER BY panel_index LIMIT 1", (slide_id,)
            ).fetchone()
            if first is not None:
                _insert_clips(conn, int(first["id"]), media_ids, None)
        else:
            _fill_slide_panels(conn, project_id, slide_id, media_ids)
    return get_project(conn, project_id)


def _fill_slide_panels(conn: Connection, project_id: int, slide_id: int, media_ids: Sequence[int]) -> None:
    _require_images_for_slides(conn, project_id, media_ids)
    panel_ids = [
        int(r["id"]) for r in conn.execute("SELECT id FROM panel WHERE slide_id = ? ORDER BY panel_index", (slide_id,))
    ]
    conn.executemany(
        "UPDATE panel SET media_id = ?, manual_pick = 1 WHERE id = ?", list(zip(media_ids, panel_ids, strict=False))
    )
    _append_tray(conn, slide_id, media_ids[len(panel_ids) :])


def remove_from_tray(conn: Connection, project_id: int, tray_id: int) -> dict[str, Any]:
    with editing(conn, project_id):
        cur = conn.execute(
            "DELETE FROM slide_tray WHERE id = ? AND slide_id IN (SELECT id FROM slide WHERE project_id = ?)",
            (tray_id, project_id),
        )
        if cur.rowcount == 0:
            raise FileNotFoundError(f"Tray item {tray_id} not found in project {project_id}")
    return get_project(conn, project_id)


def add_to_open_project(conn: Connection, project_id: int, media_ids: Sequence[int]) -> dict[str, Any]:
    with editing(conn, project_id):
        _require_media(conn, media_ids)
        if project_kind(conn, project_id) == "video":
            _append_to_last_track(conn, project_id, media_ids)
        else:
            _require_images_for_slides(conn, project_id, media_ids)
            _fill_empty_panels(conn, project_id, media_ids)
    return get_project(conn, project_id)


def _append_to_last_track(conn: Connection, project_id: int, media_ids: Sequence[int]) -> None:
    track = conn.execute(
        """
        SELECT pa.id FROM panel pa JOIN slide s ON s.id = pa.slide_id
        WHERE s.project_id = ? ORDER BY s.position DESC, pa.panel_index LIMIT 1
        """,
        (project_id,),
    ).fetchone()
    if track is None:
        sid = insert_slide(conn, project_id, "full")
        track = conn.execute("SELECT id FROM panel WHERE slide_id = ?", (sid,)).fetchone()
    _insert_clips(conn, int(track["id"]), media_ids, None)


def _fill_empty_panels(conn: Connection, project_id: int, media_ids: Sequence[int]) -> None:
    empty = [
        int(r["id"])
        for r in conn.execute(
            """
            SELECT pa.id FROM panel pa JOIN slide s ON s.id = pa.slide_id
            WHERE s.project_id = ? AND pa.media_id IS NULL
            ORDER BY s.position, pa.panel_index
            """,
            (project_id,),
        )
    ]
    updates = list(zip(media_ids, empty, strict=False))
    remaining = list(media_ids[len(updates) :])
    if remaining:
        last = conn.execute(
            """
            SELECT layout_preset, custom_layout_json FROM slide
            WHERE project_id = ? ORDER BY position DESC LIMIT 1
            """,
            (project_id,),
        ).fetchone()
        preset = str(last["layout_preset"]) if last else "row-3"
        custom_json: str | None = last["custom_layout_json"] if last else None
        per_slide = len(get_layout_panels(preset, custom_json))
        while remaining:
            sid = insert_slide(conn, project_id, preset, custom_json)
            batch, remaining = remaining[:per_slide], remaining[per_slide:]
            new_panels = conn.execute("SELECT id FROM panel WHERE slide_id = ? ORDER BY panel_index", (sid,)).fetchall()
            updates.extend(zip(batch, (int(r["id"]) for r in new_panels), strict=False))
    conn.executemany("UPDATE panel SET media_id = ?, manual_pick = 1 WHERE id = ?", updates)


def list_custom_layouts(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, name, panels_json, created_at FROM custom_layout ORDER BY created_at DESC, id DESC"
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "name": str(r["name"]),
            "panels": json.loads(r["panels_json"]),
            "created_at": int(r["created_at"]),
        }
        for r in rows
    ]


def save_custom_layout(conn: Connection, name: str, panels: Sequence[Rect]) -> dict[str, Any]:
    now = now_ms()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO custom_layout (name, panels_json, created_at) VALUES (?, ?, ?)",
            (name, json.dumps(list(panels)), now),
        )
    if cur.lastrowid is None:
        raise RuntimeError("failed to save custom layout")
    return {"id": int(cur.lastrowid), "name": name, "panels": list(panels), "created_at": now}


def _merge_overflow_clips(conn: Connection, slide_id: int, keep: int) -> None:
    if keep <= 0:
        return
    dest = conn.execute("SELECT id FROM panel WHERE slide_id = ? AND panel_index = ?", (slide_id, keep - 1)).fetchone()
    if dest is None:
        return
    moved = [
        int(r["id"])
        for r in conn.execute(
            """
            SELECT c.id FROM clip c JOIN panel pa ON pa.id = c.panel_id
            WHERE pa.slide_id = ? AND pa.panel_index >= ?
            ORDER BY pa.panel_index, c.position
            """,
            (slide_id, keep),
        )
    ]
    if moved:
        ids = [*_clip_ids(conn, int(dest["id"])), *moved]
        conn.executemany("UPDATE clip SET panel_id = ? WHERE id = ?", [(int(dest["id"]), cid) for cid in moved])
        _write_clip_order(conn, ids)


def _clip_ids(conn: Connection, panel_id: int) -> list[int]:
    return [
        int(r["id"]) for r in conn.execute("SELECT id FROM clip WHERE panel_id = ? ORDER BY position, id", (panel_id,))
    ]


def _write_clip_order(conn: Connection, clip_ids: Sequence[int]) -> None:
    conn.executemany("UPDATE clip SET position = ? WHERE id = ?", [(pos, cid) for pos, cid in enumerate(clip_ids)])


def require_slides_project(conn: Connection, project_id: int) -> None:
    if project_kind(conn, project_id) != "slides":
        raise ProjectEditError("Auto-place fills slides with images; it isn't available in video projects")


def _require_video_project(conn: Connection, project_id: int) -> None:
    if project_kind(conn, project_id) != "video":
        raise ProjectEditError("Timeline clips are only available in video projects")


def require_clip(conn: Connection, project_id: int, clip_id: int) -> Row:
    row: Row | None = conn.execute(
        """
        SELECT c.*, m.type AS media_type, m.duration_ms AS media_duration_ms
        FROM clip c
        JOIN panel pa ON pa.id = c.panel_id
        JOIN slide s ON s.id = pa.slide_id
        LEFT JOIN media m ON m.id = c.media_id
        WHERE c.id = ? AND s.project_id = ?
        """,
        (clip_id, project_id),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Clip {clip_id} not found in project {project_id}")
    return row


def _insert_clips(conn: Connection, panel_id: int, media_ids: Sequence[int], position: int | None) -> list[int]:
    existing = _clip_ids(conn, panel_id)
    new_ids: list[int] = []
    for mid in media_ids:
        cur = conn.execute(
            "INSERT INTO clip (panel_id, position, media_id) VALUES (?, ?, ?)", (panel_id, len(existing), mid)
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to insert clip")
        new_ids.append(int(cur.lastrowid))
    at = len(existing) if position is None else max(0, min(position, len(existing)))
    _write_clip_order(conn, [*existing[:at], *new_ids, *existing[at:]])
    return new_ids


def add_clips(
    conn: Connection, project_id: int, panel_id: int, media_ids: Sequence[int], position: int | None = None
) -> dict[str, Any]:
    with editing(conn, project_id):
        _require_video_project(conn, project_id)
        require_panel(conn, project_id, panel_id)
        _require_media(conn, media_ids)
        _insert_clips(conn, panel_id, media_ids, position)
    return get_project(conn, project_id)


def update_clip(conn: Connection, project_id: int, clip_id: int, updates: Mapping[str, object]) -> dict[str, Any]:
    changes = {k: v for k, v in updates.items() if k in _CLIP_FIELDS}
    with editing(conn, project_id):
        row = require_clip(conn, project_id, clip_id)
        in_point = float(cast(float, changes.get("in_point", row["in_point"])))
        out_raw = changes.get("out_point", row["out_point"])
        out_point = float(cast(float, out_raw)) if out_raw is not None else None
        if row["media_type"] == "video" and row["media_duration_ms"] is not None:
            source = float(row["media_duration_ms"]) / 1000.0
            in_point = min(in_point, max(0.0, source - _MIN_CLIP_SECONDS))
            if out_point is not None:
                out_point = min(out_point, source)
                if out_point >= source - 1e-3:
                    out_point = None
        if out_point is not None and out_point - in_point < _MIN_CLIP_SECONDS - 1e-9:
            raise ProjectEditError("A clip must end after it starts")
        if "in_point" in changes:
            changes["in_point"] = in_point
        if "out_point" in changes or out_point != row["out_point"]:
            changes["out_point"] = out_point
        if "muted" in changes:
            changes["muted"] = int(bool(changes["muted"]))
        if changes:
            conn.execute(
                f"UPDATE clip SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                (*changes.values(), clip_id),
            )
    return get_project(conn, project_id)


def move_clip(conn: Connection, project_id: int, clip_id: int, panel_id: int, position: int) -> dict[str, Any]:
    with editing(conn, project_id):
        row = require_clip(conn, project_id, clip_id)
        require_panel(conn, project_id, panel_id)
        source_panel = int(row["panel_id"])
        if source_panel != panel_id:
            conn.execute("UPDATE clip SET panel_id = ? WHERE id = ?", (panel_id, clip_id))
            _write_clip_order(conn, _clip_ids(conn, source_panel))
        ids = [i for i in _clip_ids(conn, panel_id) if i != clip_id]
        ids.insert(max(0, min(position, len(ids))), clip_id)
        _write_clip_order(conn, ids)
    return get_project(conn, project_id)


def split_clip(conn: Connection, project_id: int, clip_id: int, at: float) -> dict[str, Any]:
    with editing(conn, project_id):
        row = require_clip(conn, project_id, clip_id)
        project = get_project(conn, project_id)
        length = next(
            c["duration"] for s in project["slides"] for pa in s["panels"] for c in pa["clips"] if c["id"] == clip_id
        )
        if at < _MIN_CLIP_SECONDS or at > length - _MIN_CLIP_SECONDS:
            raise ProjectEditError("Move the playhead inside the clip to split it")
        panel_id = int(row["panel_id"])
        ids = _clip_ids(conn, panel_id)
        in_point = float(row["in_point"])
        if row["media_type"] == "video" or (row["media_id"] is None and row["out_point"] is not None):
            cut = in_point + at
            first_update = ("UPDATE clip SET out_point = ? WHERE id = ?", (cut, clip_id))
            second = (cut, row["out_point"], row["duration"])
        else:
            first_update = ("UPDATE clip SET duration = ? WHERE id = ?", (at, clip_id))
            second = (in_point, row["out_point"], length - at)
        conn.execute(*first_update)
        cur = conn.execute(
            """
            INSERT INTO clip (panel_id, position, media_id, in_point, out_point, duration, muted)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (panel_id, len(ids), row["media_id"], *second, row["muted"]),
        )
        if cur.lastrowid is None:
            raise RuntimeError("failed to split clip")
        at_index = ids.index(clip_id) + 1
        _write_clip_order(conn, [*ids[:at_index], int(cur.lastrowid), *ids[at_index:]])
    return get_project(conn, project_id)


def delete_clip(conn: Connection, project_id: int, clip_id: int) -> dict[str, Any]:
    with editing(conn, project_id):
        row = require_clip(conn, project_id, clip_id)
        conn.execute("DELETE FROM clip WHERE id = ?", (clip_id,))
        _write_clip_order(conn, _clip_ids(conn, int(row["panel_id"])))
    return get_project(conn, project_id)
