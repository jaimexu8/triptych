from __future__ import annotations

import logging
import re
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

from triptych.catalog.db import Connection
from triptych.library import actions, archiving
from triptych.library.batch_jobs import BatchJob, ChunkFn
from triptych.library.gallery import read_gallery
from triptych.library.post_client import ImportStoppedError, PostClient
from triptych.library.post_page import Media, Post, PostError, read_post
from triptych.library.post_site import PostLink, PostSite

if TYPE_CHECKING:
    from triptych.session import Services

log = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).parents[1]
MAX_TITLE_CHARS = 80
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def folder_name(post: Post) -> str:
    title = " ".join(_UNSAFE.sub(" ", post.title).split())[:MAX_TITLE_CHARS].strip(" .")
    return f"{title} [{post.id}]".strip()


def file_name(media: Media) -> str:
    original = unquote(PurePosixPath(urlsplit(media.url).path).name)
    return _UNSAFE.sub("_", f"{media.label}_{original}")


def read_link(link: PostLink, client: PostClient) -> Post:
    if isinstance(link.site, PostSite):
        return read_post(link.site, link, client.text(link.url))
    return read_gallery(link.site, link, client)


def failure_reason(exc: Exception) -> str:
    if isinstance(exc, PostError):
        return str(exc)
    if isinstance(exc, actions.UnsupportedFileError):
        return "it is not a photo or video Triptych supports"
    own = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).is_relative_to(PACKAGE_DIR)]
    where = f" at {Path(own[-1].filename).name}:{own[-1].lineno}" if own else ""
    return f"unexpected {type(exc).__name__}{where}"


def enqueue_import(services: Services, links: list[PostLink]) -> dict[str, Any]:
    if services.drive is None or services.batch_jobs is None:
        raise ValueError("Connect Google Drive to import from links")
    destination = str(services.settings["import_folder"]).strip()
    if not destination or "/" in destination:
        raise ValueError("Choose an import folder name without a / in Settings")
    root = archiving.drive_root_folder(services.catalog.conn())

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        task = _Import(services, job.batch_id, is_cancelled, advance)
        try:
            posts = task.read_posts(links)
            job.total = sum(len(source.post.media) for source in posts)
            advance(0)
            if posts:
                with services.edits:
                    parent = actions.ensure_folder(services, root, destination)
                for source in posts:
                    task.save_post(source, parent)
        except ImportStoppedError:
            return
        except Exception as exc:
            reason = failure_reason(exc)
            log.warning("import stopped: %s", reason)
            raise ImportFailedError(reason) from None
        finally:
            job.result = task.result()
            for reason, count in task.reasons.items():
                log.warning("import problem (%dx): %s", count, reason)

    label = "Importing from link" if len(links) == 1 else f"Importing from {len(links)} links"
    return services.batch_jobs.submit("import", label, 0, run)


class ImportFailedError(Exception):
    pass


@dataclass(frozen=True)
class _Source:
    number: int
    post: Post
    client: PostClient


@dataclass
class _Import:
    services: Services
    batch_id: str
    is_cancelled: Callable[[], bool]
    advance: ChunkFn
    folders: list[str] = field(default_factory=list[str])
    imported: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list[str])
    reasons: Counter[str] = field(default_factory=Counter[str])

    def result(self) -> dict[str, Any]:
        return {
            "folders": self.folders,
            "imported": self.imported,
            "skipped": self.skipped,
            "failed": self.failed,
        }

    def _fail(self, what: str, exc: Exception) -> None:
        reason = failure_reason(exc)
        self.failed.append(f"{what}: {reason}")
        self.reasons[reason] += 1

    def read_posts(self, links: list[PostLink]) -> list[_Source]:
        posts: list[_Source] = []
        for number, link in enumerate(links, start=1):
            self._check_stopped()
            client = PostClient(link.site, self.is_cancelled)
            try:
                posts.append(_Source(number, read_link(link, client), client))
            except ImportStoppedError:
                raise
            except Exception as exc:
                self._fail(f"Link {number}", exc)
        return posts

    def save_post(self, source: _Source, parent: int) -> None:
        post = source.post
        conn = self.services.catalog.conn()
        folder = _find_post_folder(conn, parent, post.id)
        present = _file_stems(conn, folder) if folder is not None else set[str]()
        for position, media in enumerate(post.media, start=1):
            self._check_stopped()
            name = file_name(media)
            if PurePosixPath(name).stem in present:
                self.skipped += 1
            else:
                try:
                    self._save_file(post, source.client, parent, media)
                except actions.DuplicateUploadError:
                    self.skipped += 1
                except (PostError, actions.UnsupportedFileError) as exc:
                    self._fail(f"Link {source.number}, file {position}", exc)
            self.advance(1)

    def _save_file(self, post: Post, client: PostClient, parent: int, media: Media) -> None:
        conn = self.services.catalog.conn()
        with self.services.lanes.network.slot():
            data = client.file(media.url)
        if actions.library_copies(conn, {(actions.drive_md5(data), len(data))}):
            self.skipped += 1
            return
        folder = _find_post_folder(conn, parent, post.id)
        if folder is None:
            folder = self._create_folder(parent, folder_name(post))
        actions.upload_file(
            self.services, folder, file_name(media), data, batch_id=self.batch_id, refuse_duplicates=True
        )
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
