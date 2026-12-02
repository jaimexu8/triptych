from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from triptych.catalog.db import Connection, transaction
from triptych.contained import open_contained, open_contained_dir
from triptych.drive.client import DriveClient, DriveError
from triptych.drive.model import DriveFile
from triptych.drive.outbox import PENDING_PREFIX
from triptych.library import actions
from triptych.library.archive_scope import ARCHIVE_NAME, archive_folder_id, is_archived_path
from triptych.library.folder_store import STORE_DIR

if TYPE_CHECKING:
    from triptych.session import Services

log = logging.getLogger(__name__)

_SKIPPED_NAMES = frozenset({STORE_DIR, ".DS_Store"})
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@dataclass
class _Split:
    drive_media: list[int] = field(default_factory=list[int])
    drive_folders: list[int] = field(default_factory=list[int])
    local_media: list[int] = field(default_factory=list[int])
    local_folders: list[int] = field(default_factory=list[int])


@dataclass
class _Uploaded:
    local_media: list[int] = field(default_factory=list[int])
    local_folders: list[int] = field(default_factory=list[int])
    created: list[tuple[int, str, bool]] = field(default_factory=list[tuple[int, str, bool]])
    failed: list[str] = field(default_factory=list[str])


def _split(conn: Connection, media_ids: list[int], folder_ids: list[int]) -> _Split:
    split = _Split()
    for mid in media_ids:
        row = conn.execute("SELECT source, rel_path, status FROM media WHERE id = ?", (mid,)).fetchone()
        if row is None or row["status"] == "missing" or is_archived_path(row["source"], row["rel_path"]):
            continue
        (split.drive_media if row["source"] == "drive" else split.local_media).append(mid)
    for fid in folder_ids:
        row = conn.execute("SELECT source, rel_path, parent_id FROM folder WHERE id = ?", (fid,)).fetchone()
        if row is None or row["parent_id"] is None or is_archived_path(row["source"], row["rel_path"]):
            continue
        (split.drive_folders if row["source"] == "drive" else split.local_folders).append(fid)
    return split


def _drive_root_folder(conn: Connection) -> int:
    row = conn.execute(
        "SELECT f.id FROM folder f JOIN drive_state s ON s.id = 1 "
        "WHERE f.source = 'drive' AND f.drive_folder_id = s.root_folder_id"
    ).fetchone()
    if row is None:
        raise ValueError("Google Drive is still loading")
    return int(row["id"])


def _real_drive_id(services: Services, folder_id: int) -> str:
    if services.drive_outbox is not None:
        services.drive_outbox.flush()
    conn = services.catalog.conn()
    row = conn.execute("SELECT drive_folder_id FROM folder WHERE id = ?", (folder_id,)).fetchone()
    drive_id = str(row["drive_folder_id"]) if row else ""
    if not drive_id or drive_id.startswith(PENDING_PREFIX):
        raise ValueError("Google Drive can't be reached")
    return drive_id


def _upload_file(client: DriveClient, name: str, dir_fd: int, parent: str) -> DriveFile:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as stream:
        return client.upload_stream(name, stream, os.fstat(stream.fileno()).st_size, parent)


def _upload_tree(client: DriveClient, dir_fd: int, name: str, parent: str) -> DriveFile:
    folder = client.create_folder(name, parent)
    try:
        with os.scandir(dir_fd) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.name in _SKIPPED_NAMES:
                continue
            if entry.is_dir(follow_symlinks=False):
                sub = os.open(entry.name, _DIR_FLAGS, dir_fd=dir_fd)
                try:
                    _upload_tree(client, sub, entry.name, folder.id)
                finally:
                    os.close(sub)
            elif entry.is_file(follow_symlinks=False):
                _upload_file(client, entry.name, dir_fd, folder.id)
    except (DriveError, OSError):
        client.set_trashed(folder.id, True)
        raise
    return folder


def _upload_local(
    services: Services, client: DriveClient, archive_id: int, split: _Split, advance: Callable[[int], None]
) -> _Uploaded:
    conn = services.catalog.conn()
    parent = _real_drive_id(services, archive_id)
    used: set[str] = set()
    result = _Uploaded()
    for mid in split.local_media:
        row = conn.execute("SELECT name, local_folder_id, rel_path FROM media WHERE id = ?", (mid,)).fetchone()
        root = services.roots.get(int(row["local_folder_id"])) if row else None
        if row is None or root is None:
            continue
        name = actions.free_drive_name(conn, archive_id, str(row["name"]), False, used)
        try:
            with open_contained(root, str(row["rel_path"])) as opened, os.fdopen(os.dup(opened.fd), "rb") as stream:
                uploaded = client.upload_stream(name, stream, opened.size, parent)
        except (DriveError, OSError) as exc:
            log.info("archive upload of media %s failed: %s", mid, type(exc).__name__)
            result.failed.append(str(row["name"]))
        else:
            used.add(name)
            result.local_media.append(mid)
            result.created.append((mid, uploaded.id, False))
        advance(1)
    for fid in split.local_folders:
        row = conn.execute("SELECT name, local_folder_id, rel_path FROM folder WHERE id = ?", (fid,)).fetchone()
        root = services.roots.get(int(row["local_folder_id"])) if row else None
        if row is None or root is None:
            continue
        name = actions.free_drive_name(conn, archive_id, str(row["name"]), True, used)
        try:
            dir_fd = open_contained_dir(root, str(row["rel_path"]))
            try:
                uploaded = _upload_tree(client, dir_fd, name, parent)
            finally:
                os.close(dir_fd)
        except (DriveError, OSError) as exc:
            log.info("archive upload of folder %s failed: %s", fid, type(exc).__name__)
            result.failed.append(str(row["name"]))
        else:
            used.add(name)
            result.local_folders.append(fid)
            result.created.append((fid, uploaded.id, True))
        advance(1)
    return result


def _log_created(conn: Connection, batch_id: str, created: list[tuple[int, str, bool]]) -> None:
    for source_id, drive_id, is_folder in created:
        if is_folder:
            row = conn.execute(
                "SELECT id, parent_id, rel_path, name FROM folder WHERE source = 'drive' AND drive_folder_id = ?",
                (drive_id,),
            ).fetchone()
            if row is None:
                continue
            after: dict[str, Any] = {
                "folder_id": row["id"],
                "parent_id": row["parent_id"],
                "source": "drive",
                "local_folder_id": None,
                "drive_id": drive_id,
                "rel_path": row["rel_path"],
                "name": row["name"],
            }
            actions.log_action(
                conn, batch_id, "copy", None, int(row["id"]), before={"source_folder_id": source_id}, after=after
            )
            continue
        row = conn.execute(
            "SELECT id, folder_id, rel_path, name, status FROM media WHERE source = 'drive' AND drive_file_id = ?",
            (drive_id,),
        ).fetchone()
        if row is None:
            continue
        after = {
            "media_id": row["id"],
            "folder_id": row["folder_id"],
            "source": "drive",
            "local_folder_id": None,
            "drive_id": drive_id,
            "rel_path": row["rel_path"],
            "name": row["name"],
            "status": row["status"],
        }
        actions.log_action(
            conn, batch_id, "copy", int(row["id"]), None, before={"source_media_id": source_id}, after=after
        )


def archive_items(
    services: Services,
    media_ids: list[int],
    folder_ids: list[int],
    batch_id: str | None = None,
    advance: Callable[[int], None] = lambda _: None,
) -> dict[str, Any]:
    client = services.drive
    if client is None:
        raise ValueError("Connect Google Drive to archive files")
    bid = batch_id or actions.generate_batch_id()
    with services.edits:
        conn = services.catalog.conn()
        split = _split(conn, media_ids, folder_ids)
        archive_id = archive_folder_id(conn) or actions.ensure_folder(services, _drive_root_folder(conn), ARCHIVE_NAME)
        count = 0
        if split.drive_media or split.drive_folders:
            moved = actions.move_items(
                services, split.drive_media, split.drive_folders, archive_id, batch_id=bid, rename_on_conflict=True
            )
            count += int(moved["count"])
            advance(len(split.drive_media) + len(split.drive_folders))
        failed: list[str] = []
        if split.local_media or split.local_folders:
            uploaded = _upload_local(services, client, archive_id, split, advance)
            failed = uploaded.failed
            if uploaded.created and services.drive_sync is not None:
                services.drive_sync.run_once()
            with transaction(conn):
                _log_created(conn, bid, uploaded.created)
            trashed = actions.trash_items(services, uploaded.local_media, uploaded.local_folders, batch_id=bid)
            count += int(trashed["count"])
    if services.drive_poller is not None:
        services.drive_poller.poke()
    return {"batch_id": bid, "count": count, "failed": failed, "archive_folder_id": archive_id}
