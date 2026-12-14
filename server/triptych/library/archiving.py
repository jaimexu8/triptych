from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from triptych.catalog.db import Connection
from triptych.library import actions
from triptych.library.archive_scope import ARCHIVE_NAME, archive_folder_id, is_archived_path

if TYPE_CHECKING:
    from triptych.session import Services


def _select_drive(conn: Connection, media_ids: list[int], folder_ids: list[int]) -> tuple[list[int], list[int]]:
    drive_media: list[int] = []
    drive_folders: list[int] = []
    for mid in media_ids:
        row = conn.execute("SELECT source, rel_path, status FROM media WHERE id = ?", (mid,)).fetchone()
        if row is None or row["status"] == "missing" or row["source"] != "drive":
            continue
        if not is_archived_path(row["source"], row["rel_path"]):
            drive_media.append(mid)
    for fid in folder_ids:
        row = conn.execute("SELECT source, rel_path, parent_id FROM folder WHERE id = ?", (fid,)).fetchone()
        if row is None or row["parent_id"] is None or row["source"] != "drive":
            continue
        if not is_archived_path(row["source"], row["rel_path"]):
            drive_folders.append(fid)
    return drive_media, drive_folders


def _drive_root_folder(conn: Connection) -> int:
    row = conn.execute(
        "SELECT f.id FROM folder f JOIN drive_state s ON s.id = 1 "
        "WHERE f.source = 'drive' AND f.drive_folder_id = s.root_folder_id"
    ).fetchone()
    if row is None:
        raise ValueError("Google Drive is still loading")
    return int(row["id"])


def archive_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    batch_id: str | None = None,
    advance: Callable[[int], None] = lambda _: None,
) -> dict[str, Any]:
    if services.drive is None:
        raise ValueError("Connect Google Drive to archive files")
    bid = batch_id or actions.generate_batch_id()
    with services.edits:
        conn = services.catalog.conn()
        drive_media, drive_folders = _select_drive(conn, media_ids, folder_ids)
        archive_id = archive_folder_id(conn) or actions.ensure_folder(services, _drive_root_folder(conn), ARCHIVE_NAME)
        count = 0
        if drive_media or drive_folders:
            moved = actions.move_items(
                services, drive_media, drive_folders, archive_id, batch_id=bid, rename_on_conflict=True
            )
            count += int(moved["count"])
            advance(len(drive_media) + len(drive_folders))
    if services.drive_poller is not None:
        services.drive_poller.poke()
    return {"batch_id": bid, "count": count, "failed": [], "archive_folder_id": archive_id}
