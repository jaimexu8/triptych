from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from triptych.jobs import Priority, WorkQueue
from triptych.library import actions, archives, archiving

if TYPE_CHECKING:
    from triptych.session import Services

BATCH_BACKGROUND_THRESHOLD = 50
CHUNK_SIZE = 25
MAX_FINISHED_HISTORY = 20

BatchJobKind = Literal["tag", "important", "move", "copy", "trash", "batch_rename", "archive", "extract"]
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
    error: str | None = None
    result: dict[str, Any] | None = None
    created_at: int = field(default_factory=_now_ms)
    updated_at: int = field(default_factory=_now_ms)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "status": self.status,
            "done": self.done,
            "total": self.total,
            "batch_id": self.batch_id,
            "error": self.error,
            "result": self.result,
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

    def submit(self, kind: BatchJobKind, label: str, total: int, runner: JobRunner) -> dict[str, Any]:
        job = BatchJob(
            id=f"job-{secrets.token_hex(6)}",
            kind=kind,
            label=label,
            total=max(0, total),
            batch_id=actions.generate_batch_id(),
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
            if job.status in ("queued", "running"):
                job.cancel_event.set()
                if job.status == "queued":
                    job.status = "cancelled"
                    job.updated_at = _now_ms()
            snap = job.snapshot()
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


def enqueue_extract(
    services: Services, media_ids: list[int], media_only: bool, archive: bool, password: str | None
) -> dict[str, Any]:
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

        def one(mid: int) -> None:
            if is_cancelled():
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
                )
            except Exception as exc:
                outcomes[mid] = (None, f"{name}: {exc}", False)
                return
            done = {"media_id": mid, "folder_name": res["folder_name"], "files": res["extracted_files"]}
            if not archive or is_cancelled():
                outcomes[mid] = (done, None, False)
                return
            try:
                archived = archiving.archive_items(services, [mid], [], batch_id=job.batch_id)
            except Exception:
                archived = {"count": 0}
            outcomes[mid] = (done, None, not archived.get("count"))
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
    return _manager(services).submit("extract", label, total, run)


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
