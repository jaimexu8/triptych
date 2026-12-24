from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

from triptych.catalog.db import Connection
from triptych.library import actions, archiving
from triptych.library.batch_jobs import BatchJob, ChunkFn
from triptych.library.post_client import ImportStoppedError, PostClient
from triptych.library.post_page import Post, PostError
from triptych.library.post_site import PostSite

if TYPE_CHECKING:
    from triptych.session import Services

MAX_TITLE_CHARS = 80
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def folder_name(post: Post) -> str:
    title = " ".join(_UNSAFE.sub(" ", post.title).split())[:MAX_TITLE_CHARS].strip(" .")
    return f"{title} [{post.id}]".strip()


def file_name(position: int, url: str) -> str:
    original = _UNSAFE.sub("_", unquote(PurePosixPath(urlsplit(url).path).name))
    return f"{position:03d}_{original}"


def enqueue_import(services: Services, site: PostSite, post_ids: list[str]) -> dict[str, Any]:
    if services.drive is None or services.batch_jobs is None:
        raise ValueError("Connect Google Drive to import from links")
    destination = str(services.settings["import_folder"]).strip()
    if not destination or "/" in destination:
        raise ValueError("Choose an import folder name without a / in Settings")
    root = archiving.drive_root_folder(services.catalog.conn())

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        task = _Import(services, PostClient(site, is_cancelled), job.batch_id, is_cancelled, advance)
        try:
            posts = task.read_posts(post_ids)
            job.total = sum(len(post.media) for post in posts)
            advance(0)
            if posts:
                with services.edits:
                    parent = actions.ensure_folder(services, root, destination)
                for post in posts:
                    task.save_post(post, parent)
        except ImportStoppedError:
            return
        finally:
            job.result = task.result()

    label = "Importing from link" if len(post_ids) == 1 else f"Importing from {len(post_ids)} links"
    return services.batch_jobs.submit("import", label, 0, run)


@dataclass
class _Import:
    services: Services
    client: PostClient
    batch_id: str
    is_cancelled: Callable[[], bool]
    advance: ChunkFn
    folders: list[str] = field(default_factory=list[str])
    imported: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list[str])

    def result(self) -> dict[str, Any]:
        return {
            "folders": self.folders,
            "imported": self.imported,
            "skipped": self.skipped,
            "failed": self.failed,
        }

    def read_posts(self, post_ids: list[str]) -> list[Post]:
        posts: list[Post] = []
        for post_id in post_ids:
            self._check_stopped()
            try:
                posts.append(self.client.post(post_id))
            except PostError as exc:
                self.failed.append(f"Post {post_id}: {exc}")
        return posts

    def save_post(self, post: Post, parent: int) -> None:
        conn = self.services.catalog.conn()
        folder = _find_post_folder(conn, parent, post.id)
        present = _file_stems(conn, folder) if folder is not None else set[str]()
        for position, url in enumerate(post.media, start=1):
            self._check_stopped()
            name = file_name(position, url)
            if PurePosixPath(name).stem in present:
                self.skipped += 1
            else:
                try:
                    self._save_file(post, parent, name, url)
                except actions.DuplicateUploadError:
                    self.skipped += 1
                except (PostError, ValueError) as exc:
                    self.failed.append(f"{name}: {exc}")
            self.advance(1)

    def _save_file(self, post: Post, parent: int, name: str, url: str) -> None:
        conn = self.services.catalog.conn()
        with self.services.lanes.network.slot():
            data = self.client.file(url)
        if actions.library_copies(conn, {(actions.drive_md5(data), len(data))}):
            self.skipped += 1
            return
        folder = _find_post_folder(conn, parent, post.id)
        if folder is None:
            folder = self._create_folder(parent, folder_name(post))
        actions.upload_file(self.services, folder, name, data, batch_id=self.batch_id, refuse_duplicates=True)
        self.imported += 1
        if folder_name(post) not in self.folders:
            self.folders.append(folder_name(post))

    def _create_folder(self, parent: int, name: str) -> int:
        conn = self.services.catalog.conn()
        with self.services.edits:
            folder = actions.ensure_folder(self.services, parent, name)
            row = conn.execute("SELECT drive_folder_id, rel_path FROM folder WHERE id = ?", (folder,)).fetchone()
            state = {
                "folder_id": folder,
                "parent_id": parent,
                "source": "drive",
                "drive_id": row["drive_folder_id"],
                "rel_path": row["rel_path"],
                "name": name,
            }
            actions.log_action(conn, self.batch_id, "upload", None, folder, before=None, after=state)
        return folder

    def _check_stopped(self) -> None:
        if self.is_cancelled():
            raise ImportStoppedError


def _find_post_folder(conn: Connection, parent: int, post_id: str) -> int | None:
    rows = conn.execute("SELECT id, name FROM folder WHERE parent_id = ? ORDER BY id", (parent,))
    return next((int(row["id"]) for row in rows if str(row["name"]).endswith(f"[{post_id}]")), None)


def _file_stems(conn: Connection, folder: int) -> set[str]:
    rows = conn.execute("SELECT name FROM media WHERE folder_id = ? AND status != 'missing'", (folder,))
    return {PurePosixPath(str(row["name"])).stem for row in rows}
