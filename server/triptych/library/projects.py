from __future__ import annotations

import json
import time
from typing import Any, cast

from triptych.catalog.db import Connection

PRESET_LAYOUTS: dict[str, list[dict[str, float]]] = {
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


def get_layout_panels(preset: str, custom_json: str | None = None) -> list[dict[str, float]]:
    if custom_json:
        try:
            data: object = json.loads(custom_json)
            if isinstance(data, list):
                raw_list = cast(list[object], data)
                panels: list[dict[str, float]] = []
                for item in raw_list:
                    if isinstance(item, dict):
                        p = cast(dict[str, object], item)
                        x = float(str(p.get("x", 0.0)))
                        y = float(str(p.get("y", 0.0)))
                        w = float(str(p.get("w", 1.0)))
                        h = float(str(p.get("h", 1.0)))
                        panels.append({"x": x, "y": y, "w": w, "h": h})
                if panels:
                    return panels
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            pass
    return PRESET_LAYOUTS.get(preset, PRESET_LAYOUTS["row-3"])


def list_projects(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT p.id, p.name, p.width, p.height, p.bg_color, p.gap, p.margin,
               p.default_fit, p.default_image_duration, p.crossfade,
               p.created_at, p.updated_at, p.drive_file_id,
               COUNT(s.id) AS slides_count
        FROM project p
        LEFT JOIN slide s ON s.project_id = p.id
        GROUP BY p.id
        ORDER BY p.updated_at DESC
        """
    ).fetchall()

    projects: list[dict[str, Any]] = []
    for r in rows:
        pid = int(r["id"])
        # Find first slide first media for thumbnail
        first_media = conn.execute(
            """
            SELECT m.id, m.name, m.type, m.ext, m.status
            FROM slide s
            JOIN panel pa ON pa.slide_id = s.id
            JOIN media m ON m.id = pa.media_id
            WHERE s.project_id = ? AND m.status != 'missing'
            ORDER BY s.position ASC, pa.panel_index ASC
            LIMIT 1
            """,
            (pid,),
        ).fetchone()

        projects.append(
            {
                "id": pid,
                "name": str(r["name"]),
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
                "slides_count": int(r["slides_count"]),
                "first_thumb_media_id": int(first_media["id"]) if first_media else None,
            }
        )
    return projects


def get_project(conn: Connection, project_id: int) -> dict[str, Any]:
    p = conn.execute(
        """
        SELECT id, name, width, height, bg_color, gap, margin,
               default_fit, default_image_duration, crossfade,
               created_at, updated_at, drive_file_id
        FROM project
        WHERE id = ?
        """,
        (project_id,),
    ).fetchone()
    if p is None:
        raise FileNotFoundError(f"Project {project_id} not found")

    default_image_dur = float(p["default_image_duration"])

    slide_rows = conn.execute(
        """
        SELECT id, position, layout_preset, custom_layout_json, duration_override
        FROM slide
        WHERE project_id = ?
        ORDER BY position ASC
        """,
        (project_id,),
    ).fetchall()

    slides: list[dict[str, Any]] = []
    for s in slide_rows:
        sid = int(s["id"])
        preset = str(s["layout_preset"])
        custom_json = s["custom_layout_json"]
        layout_geom = get_layout_panels(preset, custom_json)

        panel_rows = conn.execute(
            """
            SELECT pa.id, pa.panel_index, pa.media_id, pa.fit,
                   pa.focal_x, pa.focal_y, pa.in_point, pa.out_point,
                   pa.loop, pa.unmuted,
                   m.name AS media_name, m.type AS media_type, m.ext AS media_ext,
                   m.duration_ms AS media_duration_ms, m.width AS media_width,
                   m.height AS media_height, m.status AS media_status
            FROM panel pa
            LEFT JOIN media m ON m.id = pa.media_id
            WHERE pa.slide_id = ?
            ORDER BY pa.panel_index ASC
            """,
            (sid,),
        ).fetchall()

        panels: list[dict[str, Any]] = []
        video_durations: list[float] = []

        for pa in panel_rows:
            idx = int(pa["panel_index"])
            geom = layout_geom[idx] if idx < len(layout_geom) else {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
            mid = pa["media_id"]
            media_info: dict[str, Any] | None = None
            source_deleted = False

            if mid is not None:
                if pa["media_name"] is None or pa["media_status"] == "missing":
                    source_deleted = True
                else:
                    dur = (float(pa["media_duration_ms"]) / 1000.0) if pa["media_duration_ms"] is not None else None
                    media_info = {
                        "id": int(mid),
                        "name": str(pa["media_name"]),
                        "type": str(pa["media_type"]),
                        "ext": str(pa["media_ext"]),
                        "duration": dur,
                        "width": pa["media_width"],
                        "height": pa["media_height"],
                        "has_thumb": pa["media_status"] == "ok",
                    }
                    if pa["media_type"] == "video" and dur is not None:
                        inp = float(pa["in_point"]) if pa["in_point"] is not None else 0.0
                        outp = float(pa["out_point"]) if pa["out_point"] is not None else dur
                        effective_dur = max(0.1, outp - inp)
                        video_durations.append(effective_dur)

            panels.append(
                {
                    "id": int(pa["id"]),
                    "panel_index": idx,
                    "geometry": geom,
                    "media_id": int(mid) if mid is not None else None,
                    "media": media_info,
                    "source_deleted": source_deleted,
                    "fit": pa["fit"],
                    "focal_x": float(pa["focal_x"]),
                    "focal_y": float(pa["focal_y"]),
                    "in_point": float(pa["in_point"]) if pa["in_point"] is not None else None,
                    "out_point": float(pa["out_point"]) if pa["out_point"] is not None else None,
                    "loop": bool(pa["loop"]),
                    "unmuted": bool(pa["unmuted"]),
                }
            )

        # Slide Tray items
        tray_rows = conn.execute(
            """
            SELECT st.id, st.media_id, st.position,
                   m.name, m.type, m.ext, m.status
            FROM slide_tray st
            JOIN media m ON m.id = st.media_id
            WHERE st.slide_id = ?
            ORDER BY st.position ASC
            """,
            (sid,),
        ).fetchall()

        tray = [
            {
                "id": int(tr["id"]),
                "media_id": int(tr["media_id"]),
                "name": str(tr["name"]),
                "type": str(tr["type"]),
                "ext": str(tr["ext"]),
                "has_thumb": tr["status"] == "ok",
                "position": int(tr["position"]),
            }
            for tr in tray_rows
        ]

        # Slide duration calculation
        dur_override = float(s["duration_override"]) if s["duration_override"] is not None else None
        if dur_override is not None:
            effective_slide_dur = dur_override
        elif len(video_durations) > 0:
            effective_slide_dur = max(video_durations)
        else:
            effective_slide_dur = default_image_dur

        slides.append(
            {
                "id": sid,
                "position": int(s["position"]),
                "layout_preset": preset,
                "custom_layout": layout_geom if custom_json else None,
                "duration_override": dur_override,
                "effective_duration": effective_slide_dur,
                "panels": panels,
                "tray": tray,
            }
        )

    return {
        "id": int(p["id"]),
        "name": str(p["name"]),
        "width": int(p["width"]),
        "height": int(p["height"]),
        "bg_color": str(p["bg_color"]),
        "gap": int(p["gap"]),
        "margin": int(p["margin"]),
        "default_fit": str(p["default_fit"]),
        "default_image_duration": default_image_dur,
        "crossfade": float(p["crossfade"]),
        "created_at": int(p["created_at"]),
        "updated_at": int(p["updated_at"]),
        "drive_file_id": p["drive_file_id"],
        "slides": slides,
    }


def create_project(
    conn: Connection,
    name: str,
    *,
    width: int = 1920,
    height: int = 1080,
    bg_color: str = "#000000",
    gap: int = 8,
    margin: int = 16,
    default_fit: str = "cover",
    default_image_duration: float = 5.0,
    crossfade: float = 0.0,
) -> dict[str, Any]:
    now = int(time.time())
    cur = conn.execute(
        """
        INSERT INTO project (
            name, width, height, bg_color, gap, margin,
            default_fit, default_image_duration, crossfade,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (name, width, height, bg_color, gap, margin, default_fit, default_image_duration, crossfade, now, now),
    )
    if cur.lastrowid is None:
        raise RuntimeError("Failed to insert project")
    pid = int(cur.lastrowid)

    # Create initial slide with row-3 preset
    add_slide(conn, pid, layout_preset="row-3", position=0)
    return get_project(conn, pid)


def update_project_settings(conn: Connection, project_id: int, updates: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "name",
        "width",
        "height",
        "bg_color",
        "gap",
        "margin",
        "default_fit",
        "default_image_duration",
        "crossfade",
    }
    clauses: list[str] = []
    params: list[Any] = []
    for k, v in updates.items():
        if k in allowed:
            clauses.append(f"{k} = ?")
            params.append(v)

    if clauses:
        now = int(time.time())
        clauses.append("updated_at = ?")
        params.append(now)
        params.append(project_id)
        conn.execute(f"UPDATE project SET {', '.join(clauses)} WHERE id = ?", params)

    return get_project(conn, project_id)


def duplicate_project(conn: Connection, project_id: int, new_name: str | None = None) -> dict[str, Any]:
    src = get_project(conn, project_id)
    name = new_name or f"{src['name']} (copy)"
    created = create_project(
        conn,
        name=name,
        width=src["width"],
        height=src["height"],
        bg_color=src["bg_color"],
        gap=src["gap"],
        margin=src["margin"],
        default_fit=src["default_fit"],
        default_image_duration=src["default_image_duration"],
        crossfade=src["crossfade"],
    )
    new_pid = created["id"]

    # Remove the default initial slide created in create_project
    conn.execute("DELETE FROM slide WHERE project_id = ?", (new_pid,))

    for s in src["slides"]:
        cur = conn.execute(
            """
            INSERT INTO slide (project_id, position, layout_preset, custom_layout_json, duration_override)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                new_pid,
                s["position"],
                s["layout_preset"],
                json.dumps(s["custom_layout"]) if s["custom_layout"] else None,
                s["duration_override"],
            ),
        )
        if cur.lastrowid is None:
            raise RuntimeError("Failed to duplicate slide")
        new_sid = int(cur.lastrowid)
        for pa in s["panels"]:
            conn.execute(
                """
                INSERT INTO panel (
                    slide_id, panel_index, media_id, fit, focal_x, focal_y, in_point, out_point, loop, unmuted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_sid,
                    pa["panel_index"],
                    pa["media_id"],
                    pa["fit"],
                    pa["focal_x"],
                    pa["focal_y"],
                    pa["in_point"],
                    pa["out_point"],
                    1 if pa["loop"] else 0,
                    1 if pa["unmuted"] else 0,
                ),
            )
        for tr in s["tray"]:
            conn.execute(
                """
                INSERT INTO slide_tray (slide_id, media_id, position)
                VALUES (?, ?, ?)
                """,
                (new_sid, tr["media_id"], tr["position"]),
            )

    return get_project(conn, new_pid)


def delete_project(conn: Connection, project_id: int) -> None:
    conn.execute("DELETE FROM project WHERE id = ?", (project_id,))


def add_slide(
    conn: Connection,
    project_id: int,
    layout_preset: str = "row-3",
    custom_layout: list[dict[str, float]] | None = None,
    position: int | None = None,
) -> dict[str, Any]:
    if position is None:
        last = conn.execute("SELECT MAX(position) FROM slide WHERE project_id = ?", (project_id,)).fetchone()
        position = (int(last[0]) + 1) if (last and last[0] is not None) else 0
    else:
        # Shift later slides
        conn.execute(
            "UPDATE slide SET position = position + 1 WHERE project_id = ? AND position >= ?", (project_id, position)
        )

    custom_json = json.dumps(custom_layout) if custom_layout else None
    cur = conn.execute(
        """
        INSERT INTO slide (project_id, position, layout_preset, custom_layout_json)
        VALUES (?, ?, ?, ?)
        """,
        (project_id, position, layout_preset, custom_json),
    )
    if cur.lastrowid is None:
        raise RuntimeError("Failed to add slide")
    sid = int(cur.lastrowid)

    # Initialize empty panels
    layout_geom = get_layout_panels(layout_preset, custom_json)
    for idx in range(len(layout_geom)):
        conn.execute(
            """
            INSERT INTO panel (slide_id, panel_index)
            VALUES (?, ?)
            """,
            (sid, idx),
        )

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def duplicate_slide(conn: Connection, project_id: int, slide_id: int) -> dict[str, Any]:
    src_slide = conn.execute("SELECT * FROM slide WHERE id = ? AND project_id = ?", (slide_id, project_id)).fetchone()
    if src_slide is None:
        raise FileNotFoundError(f"Slide {slide_id} not found in project {project_id}")

    pos = int(src_slide["position"]) + 1
    conn.execute("UPDATE slide SET position = position + 1 WHERE project_id = ? AND position >= ?", (project_id, pos))

    cur = conn.execute(
        """
        INSERT INTO slide (project_id, position, layout_preset, custom_layout_json, duration_override)
        VALUES (?, ?, ?, ?, ?)
        """,
        (project_id, pos, src_slide["layout_preset"], src_slide["custom_layout_json"], src_slide["duration_override"]),
    )
    if cur.lastrowid is None:
        raise RuntimeError("Failed to duplicate slide")
    new_sid = int(cur.lastrowid)

    panels = conn.execute("SELECT * FROM panel WHERE slide_id = ? ORDER BY panel_index ASC", (slide_id,)).fetchall()
    for pa in panels:
        conn.execute(
            """
            INSERT INTO panel (
                slide_id, panel_index, media_id, fit, focal_x, focal_y, in_point, out_point, loop, unmuted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_sid,
                pa["panel_index"],
                pa["media_id"],
                pa["fit"],
                pa["focal_x"],
                pa["focal_y"],
                pa["in_point"],
                pa["out_point"],
                pa["loop"],
                pa["unmuted"],
            ),
        )

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def delete_slide(conn: Connection, project_id: int, slide_id: int) -> dict[str, Any]:
    s = conn.execute("SELECT position FROM slide WHERE id = ? AND project_id = ?", (slide_id, project_id)).fetchone()
    if s is None:
        raise FileNotFoundError(f"Slide {slide_id} not found")
    pos = int(s["position"])

    conn.execute("DELETE FROM slide WHERE id = ?", (slide_id,))
    conn.execute("UPDATE slide SET position = position - 1 WHERE project_id = ? AND position > ?", (project_id, pos))
    touch_project(conn, project_id)
    return get_project(conn, project_id)


def reorder_slides(conn: Connection, project_id: int, slide_ids: list[int]) -> dict[str, Any]:
    for idx, sid in enumerate(slide_ids):
        conn.execute("UPDATE slide SET position = ? WHERE id = ? AND project_id = ?", (idx, sid, project_id))
    touch_project(conn, project_id)
    return get_project(conn, project_id)


def change_slide_layout(
    conn: Connection,
    project_id: int,
    slide_id: int,
    layout_preset: str,
    custom_layout: list[dict[str, float]] | None = None,
) -> dict[str, Any]:
    custom_json = json.dumps(custom_layout) if custom_layout else None
    layout_geom = get_layout_panels(layout_preset, custom_json)
    target_count = len(layout_geom)

    conn.execute(
        "UPDATE slide SET layout_preset = ?, custom_layout_json = ? WHERE id = ?",
        (layout_preset, custom_json, slide_id),
    )

    current_panels = conn.execute(
        "SELECT * FROM panel WHERE slide_id = ? ORDER BY panel_index ASC", (slide_id,)
    ).fetchall()
    curr_count = len(current_panels)

    if curr_count > target_count:
        # Extra panels: if they hold media, move media to slide_tray!
        overflow = current_panels[target_count:]
        for pa in overflow:
            mid = pa["media_id"]
            if mid is not None:
                max_pos = conn.execute(
                    "SELECT MAX(position) FROM slide_tray WHERE slide_id = ?", (slide_id,)
                ).fetchone()
                tray_pos = (int(max_pos[0]) + 1) if (max_pos and max_pos[0] is not None) else 0
                conn.execute(
                    "INSERT INTO slide_tray (slide_id, media_id, position) VALUES (?, ?, ?)",
                    (slide_id, mid, tray_pos),
                )
            conn.execute("DELETE FROM panel WHERE id = ?", (pa["id"],))
    elif curr_count < target_count:
        # Add new empty panels
        for idx in range(curr_count, target_count):
            conn.execute("INSERT INTO panel (slide_id, panel_index) VALUES (?, ?)", (slide_id, idx))

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def update_slide_duration(
    conn: Connection, project_id: int, slide_id: int, duration_override: float | None
) -> dict[str, Any]:
    conn.execute("UPDATE slide SET duration_override = ? WHERE id = ?", (duration_override, slide_id))
    touch_project(conn, project_id)
    return get_project(conn, project_id)


def update_panel(
    conn: Connection,
    project_id: int,
    panel_id: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    allowed = {
        "media_id",
        "fit",
        "focal_x",
        "focal_y",
        "in_point",
        "out_point",
        "loop",
        "unmuted",
    }
    clauses: list[str] = []
    params: list[Any] = []
    for k, v in updates.items():
        if k in allowed:
            clauses.append(f"{k} = ?")
            if k in ("loop", "unmuted") and isinstance(v, bool):
                params.append(1 if v else 0)
            else:
                params.append(v)

    if clauses:
        params.append(panel_id)
        conn.execute(f"UPDATE panel SET {', '.join(clauses)} WHERE id = ?", params)

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def place_media_in_panel(conn: Connection, project_id: int, panel_id: int, media_id: int | None) -> dict[str, Any]:
    conn.execute("UPDATE panel SET media_id = ? WHERE id = ?", (media_id, panel_id))
    touch_project(conn, project_id)
    return get_project(conn, project_id)


def fill_slide(conn: Connection, project_id: int, slide_id: int, media_ids: list[int]) -> dict[str, Any]:
    panels = conn.execute("SELECT id FROM panel WHERE slide_id = ? ORDER BY panel_index ASC", (slide_id,)).fetchall()
    for idx, mid in enumerate(media_ids):
        if idx < len(panels):
            conn.execute("UPDATE panel SET media_id = ? WHERE id = ?", (mid, panels[idx]["id"]))
        else:
            # Put remaining in tray
            max_pos = conn.execute("SELECT MAX(position) FROM slide_tray WHERE slide_id = ?", (slide_id,)).fetchone()
            tray_pos = (int(max_pos[0]) + 1) if (max_pos and max_pos[0] is not None) else 0
            conn.execute(
                "INSERT INTO slide_tray (slide_id, media_id, position) VALUES (?, ?, ?)", (slide_id, mid, tray_pos)
            )

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def remove_from_tray(conn: Connection, project_id: int, tray_id: int) -> dict[str, Any]:
    conn.execute("DELETE FROM slide_tray WHERE id = ?", (tray_id,))
    touch_project(conn, project_id)
    return get_project(conn, project_id)


def add_to_open_project(conn: Connection, project_id: int, media_ids: list[int]) -> dict[str, Any]:
    """Adds media items to the open project's next available empty panels."""
    if not media_ids:
        return get_project(conn, project_id)

    remaining = list(media_ids)

    # Find all empty panels across existing slides
    empty_panels = conn.execute(
        """
        SELECT pa.id
        FROM panel pa
        JOIN slide s ON s.id = pa.slide_id
        WHERE s.project_id = ? AND pa.media_id IS NULL
        ORDER BY s.position ASC, pa.panel_index ASC
        """,
        (project_id,),
    ).fetchall()

    for ep in empty_panels:
        if not remaining:
            break
        mid = remaining.pop(0)
        conn.execute("UPDATE panel SET media_id = ? WHERE id = ?", (mid, ep["id"]))

    # If media remains, create new slides and fill them
    while remaining:
        # Determine layout preset to use from last slide or default row-3
        last_slide = conn.execute(
            "SELECT layout_preset FROM slide WHERE project_id = ? ORDER BY position DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        preset = str(last_slide["layout_preset"]) if last_slide else "row-3"
        add_slide(conn, project_id, layout_preset=preset)

        new_empty = conn.execute(
            """
            SELECT pa.id
            FROM panel pa
            JOIN slide s ON s.id = pa.slide_id
            WHERE s.project_id = ? AND pa.media_id IS NULL
            ORDER BY s.position ASC, pa.panel_index ASC
            """,
            (project_id,),
        ).fetchall()

        for nep in new_empty:
            if not remaining:
                break
            mid = remaining.pop(0)
            conn.execute("UPDATE panel SET media_id = ? WHERE id = ?", (mid, nep["id"]))

    touch_project(conn, project_id)
    return get_project(conn, project_id)


def touch_project(conn: Connection, project_id: int) -> None:
    now = int(time.time())
    conn.execute("UPDATE project SET updated_at = ? WHERE id = ?", (now, project_id))


def list_custom_layouts(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, name, panels_json, created_at FROM custom_layout ORDER BY created_at DESC"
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


def save_custom_layout(conn: Connection, name: str, panels: list[dict[str, float]]) -> dict[str, Any]:
    now = int(time.time())
    panels_json = json.dumps(panels)
    cur = conn.execute(
        "INSERT INTO custom_layout (name, panels_json, created_at) VALUES (?, ?, ?)",
        (name, panels_json, now),
    )
    if cur.lastrowid is None:
        raise RuntimeError("Failed to save custom layout")
    return {"id": int(cur.lastrowid), "name": name, "panels": panels, "created_at": now}
