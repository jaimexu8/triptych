from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from triptych.catalog.db import Connection, transaction
from triptych.jobs import Priority, WorkQueue
from triptych.library import actions, archives, archiving, pdf_pages
from triptych.media import pdf
from triptych.request_origin import current_origin

if TYPE_CHECKING:
    from triptych.session import Services

BATCH_BACKGROUND_THRESHOLD = 50
CHUNK_SIZE = 25
MAX_FINISHED_HISTORY = 20

BatchJobKind = Literal[
    "tag", "important", "move", "copy", "trash", "batch_rename", "archive", "extract", "pdf_pages", "import"
]
BatchJobStatus = Literal["queued", "running", "completed", "cancelled", "failed"]


def _now_ms() -> int:
    return int(time.time() * 1000)


def should_background(total: int, background: bool | None) -> bool:
    if background is not None:
        return background
    return total >= BATCH_BACKGROUND_THRESHOLD


@dataclass
class BatchJob:
    id: str
    kind: BatchJobKind
    label: str
    total: int
    batch_id: str
    status: BatchJobStatus = "queued"
    done: int = 0
    paused: bool = False
    resumed: bool = False
    error: str | None = None
    result: dict[str, Any] | None = None
    origin: str | None = None
    created_at: int = field(default_factory=_now_ms)
    updated_at: int = field(default_factory=_now_ms)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    on_user_cancel: Callable[[], None] | None = field(default=None, repr=False)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "status": self.status,
            "done": self.done,
            "total": self.total,
            "paused": self.paused,
            "resumed": self.resumed,
            "batch_id": self.batch_id,
            "error": self.error,
            "result": self.result,
            "origin": self.origin,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


ChunkFn = Callable[[int], None]
JobRunner = Callable[[BatchJob, Callable[[], bool], ChunkFn], None]


class BatchJobManager:
    def __init__(self, work: WorkQueue, on_change: Callable[[], None]) -> None:
        self._work = work
        self._on_change = on_change
        self._lock = threading.Lock()
        self._jobs: dict[str, BatchJob] = {}
        self._order: list[str] = []

    def submit(
        self,
        kind: BatchJobKind,
        label: str,
        total: int,
        runner: JobRunner,
        *,
        origin: str | None = None,
        on_user_cancel: Callable[[], None] | None = None,
        resumed: bool = False,
    ) -> dict[str, Any]:
        job = BatchJob(
            id=f"job-{secrets.token_hex(6)}",
            kind=kind,
            label=label,
            total=max(0, total),
            batch_id=actions.generate_batch_id(),
            origin=origin if origin is not None else current_origin.get(),
            on_user_cancel=on_user_cancel,
            resumed=resumed,
        )
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._prune_locked()
            snap = job.snapshot()
        self._on_change()
        self._work.submit(("batch_job", job.id), Priority.USER_JOB, lambda: self._execute(job, runner))
        return snap

    def _execute(self, job: BatchJob, runner: JobRunner) -> None:
        with self._lock:
            if job.cancel_event.is_set() or job.status == "cancelled":
                job.status = "cancelled"
                job.updated_at = _now_ms()
                self._on_change()
                return
            job.status = "running"
            job.updated_at = _now_ms()
        self._on_change()

        def is_cancelled() -> bool:
            return job.cancel_event.is_set()

        def advance(count: int) -> None:
            with self._lock:
                job.done = min(job.total, job.done + count)
                job.updated_at = _now_ms()
            self._on_change()

        try:
            runner(job, is_cancelled, advance)
        except Exception as exc:
            with self._lock:
                job.status = "failed"
                job.error = str(exc) or type(exc).__name__
                job.updated_at = _now_ms()
            self._on_change()
            return

        with self._lock:
            if job.cancel_event.is_set():
                job.status = "cancelled"
            else:
                job.status = "completed"
                job.done = job.total
            job.updated_at = _now_ms()
        self._on_change()

    def _prune_locked(self) -> None:
        finished = [jid for jid in self._order if self._jobs[jid].status in ("completed", "cancelled", "failed")]
        if len(finished) <= MAX_FINISHED_HISTORY:
            return
        for stale in finished[:-MAX_FINISHED_HISTORY]:
            self._jobs.pop(stale, None)
            self._order.remove(stale)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.snapshot() if job is not None else None

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._jobs[jid].snapshot() for jid in reversed(self._order) if jid in self._jobs]

    def active_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                self._jobs[jid].snapshot()
                for jid in self._order
                if jid in self._jobs and self._jobs[jid].status in ("queued", "running")
            ]

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            cancelling = job.status in ("queued", "running")
            if cancelling:
                job.cancel_event.set()
                if job.status == "queued":
                    job.status = "cancelled"
                    job.updated_at = _now_ms()
            snap = job.snapshot()
        if cancelling and job.on_user_cancel is not None:
            job.on_user_cancel()
        self._on_change()
        return snap

    def cancel_all(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                if job.status in ("queued", "running"):
                    job.cancel_event.set()
                    if job.status == "queued":
                        job.status = "cancelled"
                        job.updated_at = _now_ms()


def _chunks[T](items: list[T], size: int | None = None) -> list[list[T]]:
    step = CHUNK_SIZE if size is None else size
    return [items[i : i + step] for i in range(0, len(items), step)]


def _manager(services: Services) -> BatchJobManager:
    mgr = services.batch_jobs
    if mgr is None:
        raise RuntimeError("batch job manager is not initialized")
    return mgr


def enqueue_bulk_tag(
    services: Services,
    media_ids: list[int],
    tag_id: int,
    mode: actions.TagMode,
    folder_ids: list[int] | None = None,
) -> tuple[dict[str, Any], Literal["assigned", "removed"]]:
    folder_ids = folder_ids or []
    resolved = actions.resolve_tag_mode(services.catalog.conn(), media_ids, folder_ids, tag_id, mode)
    action_label: Literal["assigned", "removed"] = "assigned" if resolved == "assign" else "removed"
    verb = "Tagging" if resolved == "assign" else "Untagging"
    total = len(media_ids) + len(folder_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        if folder_ids:
            actions.change_tags(services, [], tag_id, resolved, batch_id=job.batch_id, folder_ids=folder_ids)
            advance(len(folder_ids))
        for chunk in _chunks(media_ids):
            if is_cancelled():
                return
            actions.change_tags(services, chunk, tag_id, resolved, batch_id=job.batch_id)
            advance(len(chunk))

    snap = _manager(services).submit("tag", f"{verb} {total} items", total, run)
    return snap, action_label


def enqueue_set_importance(
    services: Services, kind: Literal["media", "folder"], ids: list[int], important: bool
) -> dict[str, Any]:
    verb = "Adding favorites" if important else "Removing favorites"

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        for chunk in _chunks(ids):
            if is_cancelled():
                return
            actions.set_importance(services, kind, chunk, important, batch_id=job.batch_id)
            advance(len(chunk))

    return _manager(services).submit("important", f"{verb} ({len(ids)})", len(ids), run)


def enqueue_move(
    services: Services, media_ids: list[int], folder_ids: list[int], target_folder_id: int
) -> dict[str, Any]:
    total = len(media_ids) + len(folder_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        for chunk in _chunks(media_ids):
            if is_cancelled():
                return
            actions.move_items(services, chunk, [], target_folder_id, batch_id=job.batch_id)
            advance(len(chunk))
        for chunk in _chunks(folder_ids):
            if is_cancelled():
                return
            actions.move_items(services, [], chunk, target_folder_id, batch_id=job.batch_id)
            advance(len(chunk))

    return _manager(services).submit("move", f"Moving {total} items", total, run)


def enqueue_copy(
    services: Services, media_ids: list[int], folder_ids: list[int], target_folder_id: int
) -> dict[str, Any]:
    total = len(media_ids) + len(folder_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        for chunk in _chunks(media_ids):
            if is_cancelled():
                return
            actions.copy_items(services, chunk, [], target_folder_id, batch_id=job.batch_id)
            advance(len(chunk))
        for chunk in _chunks(folder_ids):
            if is_cancelled():
                return
            actions.copy_items(services, [], chunk, target_folder_id, batch_id=job.batch_id)
            advance(len(chunk))

    return _manager(services).submit("copy", f"Copying {total} items", total, run)


def enqueue_trash(services: Services, media_ids: list[int], folder_ids: list[int]) -> dict[str, Any]:
    total = len(media_ids) + len(folder_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        for chunk in _chunks(media_ids):
            if is_cancelled():
                return
            actions.trash_items(services, chunk, [], batch_id=job.batch_id)
            advance(len(chunk))
        for chunk in _chunks(folder_ids):
            if is_cancelled():
                return
            actions.trash_items(services, [], chunk, batch_id=job.batch_id)
            advance(len(chunk))

    return _manager(services).submit("trash", f"Trashing {total} items", total, run)


def enqueue_pdf_pages(services: Services, media_ids: list[int], *, archive: bool = False) -> dict[str, Any]:
    rows = services.catalog.conn().execute(
        f"SELECT id, name FROM media WHERE type = 'pdf' AND id IN ({','.join('?' for _ in media_ids)})", media_ids
    )
    names = {int(r["id"]): str(r["name"]) for r in rows}
    if not names:
        raise ValueError("no pdfs selected")
    counts: dict[int, int] = {}
    for mid, name in names.items():
        try:
            counts[mid] = pdf.page_count(pdf_pages.read_pdf(services, mid))
        except (pdf.PdfError, OSError) as exc:
            raise ValueError(f"{name} can't be read ({exc})") from exc
    total = sum(counts.values()) + (len(counts) if archive else 0)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        done: list[dict[str, Any]] = []
        failed: list[str] = []
        archive_failed: list[str] = []
        job.result = {"converted": done, "failed": failed, "archive_failed": archive_failed}
        for mid, name in names.items():
            if is_cancelled():
                return
            try:
                done.append(
                    pdf_pages.pages_to_images(
                        services, mid, batch_id=job.batch_id, advance=advance, is_cancelled=is_cancelled
                    )
                )
            except (ValueError, OSError, pdf.PdfError) as exc:
                failed.append(f"{name}: {exc}")
                continue
            if not archive or is_cancelled():
                continue
            try:
                archived = archiving.archive_items(services, [mid], [], batch_id=job.batch_id)
            except Exception:
                archived = {"count": 0}
            if not archived.get("count"):
                archive_failed.append(name)
            advance(1)

    only = next(iter(names.values()))
    if archive:
        label = f"Converting and archiving {only}" if len(names) == 1 else f"Converting and archiving {len(names)} pdfs"
    else:
        label = f"Converting {only} to images" if len(names) == 1 else f"Converting {len(names)} pdfs to images"
    return _manager(services).submit("pdf_pages", label, total, run)


def enqueue_archive(services: Services, media_ids: list[int], folder_ids: list[int]) -> dict[str, Any]:
    total = len(media_ids) + len(folder_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        if not is_cancelled():
            archiving.archive_items(services, media_ids, folder_ids, batch_id=job.batch_id, advance=advance)

    return _manager(services).submit("archive", f"Archiving {total} items", total, run)


def _count_extractable(services: Services, media_id: int, media_only: bool) -> int:
    try:
        zf, _ = archives.open_zip_archive(services, media_id)
    except Exception:
        return 0
    with zf:
        return archives.count_extractable(zf, media_only)


@dataclass(frozen=True)
class PendingExtract:
    id: int
    media_id: int
    folder_id: int | None


def _record_pending(
    conn: Connection,
    media_ids: list[int],
    *,
    media_only: bool,
    archive: bool,
    password: str | None,
    origin: str | None,
) -> dict[int, PendingExtract]:
    recorded: dict[int, PendingExtract] = {}
    with transaction(conn):
        for mid in media_ids:
            cur = conn.execute(
                "INSERT INTO pending_extract (media_id, media_only, archive, password, origin, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (mid, int(media_only), int(archive), password, origin, _now_ms()),
            )
            if cur.lastrowid is None:
                raise RuntimeError("could not record the extraction")
            recorded[mid] = PendingExtract(int(cur.lastrowid), mid, None)
    return recorded


def _forget_pending(conn: Connection, pending_id: int) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM pending_extract WHERE id = ?", (pending_id,))


def _remember_folder(conn: Connection, pending_id: int, folder_id: int) -> None:
    with transaction(conn):
        conn.execute("UPDATE pending_extract SET folder_id = ? WHERE id = ?", (folder_id, pending_id))


def resume_extractions(services: Services) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    rows = conn.execute(
        "SELECT p.id, p.media_id, p.media_only, p.archive, p.password, p.origin, p.folder_id "
        "FROM pending_extract p JOIN media m ON m.id = p.media_id AND m.status != 'missing' ORDER BY p.id"
    ).fetchall()
    with transaction(conn):
        conn.execute(
            "DELETE FROM pending_extract WHERE media_id NOT IN (SELECT id FROM media WHERE status != 'missing')"
        )
    resumed: list[dict[str, Any]] = []
    for row in rows:
        pending = PendingExtract(int(row["id"]), int(row["media_id"]), row["folder_id"])
        resumed.append(
            enqueue_extract(
                services,
                [pending.media_id],
                bool(row["media_only"]),
                bool(row["archive"]),
                row["password"],
                origin=row["origin"],
                resume={pending.media_id: pending},
            )
        )
    return resumed


def enqueue_extract(
    services: Services,
    media_ids: list[int],
    media_only: bool,
    archive: bool,
    password: str | None,
    *,
    origin: str | None = None,
    resume: dict[int, PendingExtract] | None = None,
) -> dict[str, Any]:
    conn = services.catalog.conn()
    job_origin = origin if origin is not None else current_origin.get()
    pending = (
        resume
        if resume is not None
        else _record_pending(
            conn, media_ids, media_only=media_only, archive=archive, password=password, origin=job_origin
        )
    )
    names = {
        int(r["id"]): str(r["name"])
        for r in services.catalog.conn().execute(
            f"SELECT id, name FROM media WHERE id IN ({','.join('?' for _ in media_ids)})", media_ids
        )
    }
    total = sum(_count_extractable(services, mid, media_only) for mid in media_ids)
    if archive:
        total += len(media_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        extracted: list[dict[str, Any]] = []
        failed: list[str] = []
        archive_failed: list[str] = []
        job.result = {"extracted": extracted, "failed": failed, "archive_failed": archive_failed}
        outcomes: dict[int, tuple[dict[str, Any] | None, str | None, bool]] = {}

        def settle(record: PendingExtract) -> None:
            if not services.stopping.is_set():
                _forget_pending(services.catalog.conn(), record.id)

        def one(mid: int) -> None:
            record = pending[mid]
            if is_cancelled():
                settle(record)
                return
            name = names.get(mid, str(mid))
            try:
                res = archives.extract_archive(
                    services,
                    mid,
                    media_only,
                    password,
                    batch_id=job.batch_id,
                    advance=advance,
                    is_cancelled=is_cancelled,
                    resume=archives.ResumePoint(record.folder_id) if resume is not None else None,
                    on_folder=lambda folder_id: _remember_folder(services.catalog.conn(), record.id, folder_id),
                )
            except Exception as exc:
                outcomes[mid] = (None, f"{name}: {exc}", False)
                settle(record)
                return
            done = {"media_id": mid, "folder_name": res["folder_name"], "files": res["extracted_files"]}
            if not archive or is_cancelled():
                outcomes[mid] = (done, None, False)
                settle(record)
                return
            try:
                archived = archiving.archive_items(services, [mid], [], batch_id=job.batch_id)
            except Exception:
                archived = {"count": 0}
            outcomes[mid] = (done, None, not archived.get("count"))
            settle(record)
            advance(1)

        parallel = max(1, min(len(media_ids), services.lanes.cpu.limit))
        with ThreadPoolExecutor(max_workers=parallel, thread_name_prefix="extract") as pool:
            list(pool.map(one, media_ids))
        for mid in media_ids:
            if mid not in outcomes:
                continue
            done, error, archive_missed = outcomes[mid]
            if done is not None:
                extracted.append(done)
            if error is not None:
                failed.append(error)
            if archive_missed:
                archive_failed.append(names.get(mid, str(mid)))

    label = (
        f"Extracting {names[media_ids[0]]}"
        if len(media_ids) == 1 and media_ids[0] in names
        else (f"Extracting {len(media_ids)} archives")
    )

    def forget_all() -> None:
        for record in pending.values():
            _forget_pending(services.catalog.conn(), record.id)

    return _manager(services).submit("extract", label, total, run, origin=job_origin, on_user_cancel=forget_all)


def enqueue_batch_rename(
    services: Services, media_ids: list[int], pattern: str, start_index: int = 1, step: int = 1
) -> dict[str, Any]:
    total = len(media_ids)

    def run(job: BatchJob, is_cancelled: Callable[[], bool], advance: ChunkFn) -> None:
        cursor = start_index
        for chunk in _chunks(media_ids):
            if is_cancelled():
                return
            actions.batch_rename(services, chunk, pattern, cursor, step, batch_id=job.batch_id)
            cursor += len(chunk) * step
            advance(len(chunk))

    return _manager(services).submit("batch_rename", f"Renaming {total} items", total, run)
