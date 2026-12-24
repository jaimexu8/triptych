from __future__ import annotations

import json
import logging
import re
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

from triptych.catalog.db import Connection, transaction
from triptych.library import actions, archiving, import_sources
from triptych.library.batch_jobs import BatchJob, ChunkFn
from triptych.library.gallery import read_gallery
from triptych.library.post_client import ImportBlockedError, ImportStoppedError, PostClient
from triptych.library.post_page import Media, Post, PostError, read_post
from triptych.library.post_site import ImportSites, PostLink, PostSite
from triptych.request_origin import current_origin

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
    if isinstance(exc, (PostError, ImportBlockedError)):
        return str(exc)
    if isinstance(exc, actions.UnsupportedFileError):
        return "it is not a photo or video Triptych supports"
    own = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).is_relative_to(PACKAGE_DIR)]
    where = f" at {Path(own[-1].filename).name}:{own[-1].lineno}" if own else ""
    return f"unexpected {type(exc).__name__}{where}"


@dataclass(frozen=True)
class PendingImport:
    id: int
    destination: str
    origin: str | None


def _record_pending(conn: Connection, links: list[PostLink], destination: str) -> PendingImport:
    origin = current_origin.get()
    with transaction(conn):
        cur = conn.execute(
            "INSERT OR REPLACE INTO pending_import (addresses, destination, origin, created_at) VALUES (?, ?, ?, ?)",
            (json.dumps([link.url for link in links]), destination, origin, int(time.time() * 1000)),
        )
    if cur.lastrowid is None:
        raise RuntimeError("could not record the import")
    return PendingImport(int(cur.lastrowid), destination, origin)


def _forget_pending(conn: Connection, pending_id: int) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM pending_import WHERE id = ?", (pending_id,))


def resume_imports(services: Services, sites: ImportSites) -> list[dict[str, Any]]:
    rows = (
        services.catalog.conn()
        .execute("SELECT id, addresses, destination, origin FROM pending_import ORDER BY id")
        .fetchall()
    )
    resumed: list[dict[str, Any]] = []
    for row in rows:
        pending = PendingImport(int(row["id"]), str(row["destination"]), row["origin"])
        try:
            resumed.append(enqueue_import(services, sites.links(json.loads(row["addresses"])), resume=pending))
        except ValueError as exc:
            log.warning("an unfinished import has to wait: %s", type(exc).__name__)
    return resumed


def enqueue_import(services: Services, links: list[PostLink], *, resume: PendingImport | None = None) -> dict[str, Any]:
    if services.drive is None or services.batch_jobs is None:
        raise ValueError("Connect Google Drive to import from links")
    destination = resume.destination if resume is not None else str(services.settings["import_folder"]).strip()
    if not destination or "/" in destination:
        raise ValueError("Choose an import folder name without a / in Settings")
    root = archiving.drive_root_folder(services.catalog.conn())
    pending = resume or _record_pending(services.catalog.conn(), links, destination)

    def forget() -> None:
        _forget_pending(services.catalog.conn(), pending.id)

    def run(job: BatchJob, _is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        def on_pause(paused: bool) -> None:
            job.paused = paused
            advance(0)

        task = _Import(services, root, destination, job.batch_id, job.cancel_event, advance, on_pause)
        blocked = False
        try:
            posts = task.read_posts(links)
            job.total = sum(len(source.post.media) for source in posts)
            advance(0)
            for source in posts:
                task.save_post(source)
        except ImportStoppedError:
            return
        except Exception as exc:
            blocked = isinstance(exc, ImportBlockedError)
            reason = failure_reason(exc)
            log.warning("import stopped: %s", reason)
            raise ImportFailedError(reason) from None
        finally:
            job.result = task.result()
            for reason, count in task.reasons.items():
                log.warning("import problem (%dx): %s", count, reason)
            if not blocked and not services.stopping.is_set():
                forget()

    label = "Importing from link" if len(links) == 1 else f"Importing from {len(links)} links"
    return services.batch_jobs.submit(
        "import", label, 0, run, origin=pending.origin, on_user_cancel=forget, resumed=resume is not None
    )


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
    root: int
    destination: str
    batch_id: str
    stop: threading.Event
    advance: ChunkFn
    on_pause: Callable[[bool], None]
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
            client = PostClient(
                link.site,
                self.stop,
                paces=self.services.import_paces,
                slot=self.services.lanes.network.slot,
                on_pause=self.on_pause,
            )
            try:
                posts.append(_Source(number, read_link(link, client), client))
            except (ImportStoppedError, ImportBlockedError):
                raise
            except Exception as exc:
                self._fail(f"Link {number}", exc)
        return posts

    def save_post(self, source: _Source) -> None:
        post = source.post
        conn = self.services.catalog.conn()
        folder = self._find_post_folder(conn, post.id)
        present = _files_by_stem(conn, folder) if folder is not None else dict[str, int]()
        for position, media in enumerate(post.media, start=1):
            self._check_stopped()
            in_place = present.get(PurePosixPath(file_name(media)).stem)
            if in_place is not None:
                import_sources.remember(conn, media.url, in_place)
                self.skipped += 1
            elif import_sources.in_library(conn, media.url):
                self.skipped += 1
            else:
                try:
                    self._save_file(post, source.client, media)
                except actions.DuplicateUploadError as exc:
                    import_sources.remember(conn, media.url, int(exc.copies[0]["id"]))
                    self.skipped += 1
                except (PostError, actions.UnsupportedFileError) as exc:
                    self._fail(f"Link {source.number}, file {position}", exc)
            self.advance(1)

    def _save_file(self, post: Post, client: PostClient, media: Media) -> None:
        conn = self.services.catalog.conn()
        data = client.file(media.url)
        copies = actions.library_copies(conn, {(actions.drive_md5(data), len(data))})
        if copies:
            import_sources.remember(conn, media.url, int(copies[0]["id"]))
            self.skipped += 1
            return
        folder = self._find_post_folder(conn, post.id)
        if folder is None:
            folder = self._create_folder(folder_name(post))
        saved = actions.upload_file(
            self.services, folder, file_name(media), data, batch_id=self.batch_id, refuse_duplicates=True
        )
        import_sources.remember(conn, media.url, int(saved["media_id"]))
        self.imported += 1
        if folder_name(post) not in self.folders:
            self.folders.append(folder_name(post))

    def _find_post_folder(self, conn: Connection, post_id: str) -> int | None:
        rows = conn.execute(
            """
            SELECT f.id, f.name FROM folder f JOIN folder p ON p.id = f.parent_id
            WHERE p.parent_id = ? AND p.name = ? ORDER BY f.id
            """,
            (self.root, self.destination),
        )
        return next((int(row["id"]) for row in rows if str(row["name"]).endswith(f"[{post_id}]")), None)

    def _create_folder(self, name: str) -> int:
        conn = self.services.catalog.conn()
        with self.services.edits:
            parent = actions.ensure_folder(self.services, self.root, self.destination)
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
        if self.stop.is_set():
            raise ImportStoppedError


def _files_by_stem(conn: Connection, folder: int) -> dict[str, int]:
    rows = conn.execute("SELECT id, name FROM media WHERE folder_id = ? AND status != 'missing'", (folder,))
    return {PurePosixPath(str(row["name"])).stem: int(row["id"]) for row in rows}
