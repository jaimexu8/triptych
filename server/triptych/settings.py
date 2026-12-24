from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, cast

from triptych.catalog.db import Connection, transaction
from triptych.lanes import PERFORMANCE_MODES
from triptych.library.browse import SORT_FIELDS


class InvalidSettingError(Exception):
    pass


@dataclass(frozen=True)
class Spec:
    default: Any
    kind: type
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] | None = None
    item: type | None = None


SPECS: dict[str, Spec] = {
    "auto_lock_minutes": Spec(5, int, 1, 240),
    "sync_while_locked": Spec(True, bool),
    "hover_previews": Spec(True, bool),
    "reel_clip_ms": Spec(1500, int, 500, 5000),
    "reel_max_clips": Spec(10, int, 1, 10),
    "premake_reels": Spec(False, bool),
    "sidebar_visible": Spec(True, bool),
    "hotbar_visible": Spec(True, bool),
    "view_mode": Spec("grid", str, choices=("grid", "list")),
    "thumb_size": Spec(180, int, 96, 400),
    "sort_field": Spec("name", str, choices=SORT_FIELDS),
    "sort_desc": Spec(False, bool),
    "list_columns": Spec({}, dict),
    "focus_info_visible": Spec(True, bool),
    "filmstrip_visible": Spec(True, bool),
    "filmstrip_collapsed": Spec(False, bool),
    "focus_neighbors": Spec(False, bool),
    "focus_neighbor_skip_fit": Spec(False, bool),
    "video_loop": Spec(True, bool),
    "video_muted": Spec(False, bool),
    "auto_advance": Spec(True, bool),
    "auto_advance_trash": Spec(True, bool),
    "auto_advance_move": Spec(True, bool),
    "auto_advance_tag": Spec(False, bool),
    "hotkeys": Spec({}, dict, item=str),
    "drive_poll_seconds": Spec(60, int, 15, 3600),
    "recent_move_targets": Spec([], list, item=int),
    "local_export_dir": Spec("", str),
    "drive_export_folder": Spec("Triptych Exports", str),
    "import_folder": Spec("Imports", str),
    "performance": Spec("reserve", str, choices=PERFORMANCE_MODES),
}


def _entries(value: object) -> list[object]:
    if isinstance(value, dict):
        return list(cast(dict[object, object], value).values())
    return list(cast(list[object], value))


def validate(key: str, value: Any) -> Any:
    spec = SPECS.get(key)
    if spec is None:
        raise InvalidSettingError(f"unknown setting {key}")
    if (spec.kind is int and isinstance(value, bool)) or not isinstance(value, spec.kind):
        raise InvalidSettingError(f"{key} must be {spec.kind.__name__}")
    if (spec.low is not None and value < spec.low) or (spec.high is not None and value > spec.high):
        raise InvalidSettingError(f"{key} is out of range")
    if spec.item is not None and not all(isinstance(i, spec.item) and not isinstance(i, bool) for i in _entries(value)):
        raise InvalidSettingError(f"{key} entries must be {spec.item.__name__}")
    if spec.choices is not None and value not in spec.choices:
        raise InvalidSettingError(f"{key} must be one of {', '.join(spec.choices)}")
    return value


def load_all(conn: Connection) -> dict[str, Any]:
    values = {key: spec.default for key, spec in SPECS.items()}
    for row in conn.execute("SELECT key, value FROM setting"):
        if row["key"] in SPECS:
            try:
                values[row["key"]] = validate(row["key"], json.loads(row["value"]))
            except (InvalidSettingError, ValueError):
                continue
    return values


def save(conn: Connection, changes: dict[str, Any]) -> dict[str, Any]:
    checked = {key: validate(key, value) for key, value in changes.items()}
    with transaction(conn):
        for key, value in checked.items():
            conn.execute(
                "INSERT INTO setting (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
    return load_all(conn)
