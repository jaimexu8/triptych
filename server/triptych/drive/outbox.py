from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, Literal

from triptych.blobs import BlobCorruptError, BlobStore
from triptych.catalog.db import Catalog, Connection, Row, transaction
from triptych.drive.client import (
    BLOCKED,
    RETRYABLE,
    DriveClient,
    DriveError,
    DriveFullError,
    DriveNotFoundError,
    DriveSignInError,
    DriveUnavailableError,
)
from triptych.drive.model import DriveFile
from triptych.drive.oauth import OAuthError
from triptych.lanes import Lanes

log = logging.getLogger(__name__)

Op = Literal["rename", "move", "trash", "untrash", "new_folder", "copy", "props", "appdata", "upload", "log"]
Block = Literal["full", "sign_in"]
PENDING_PREFIX = "pending:"
MAX_BACKOFF_S = 64
UPLOAD_WORKERS = 12
STREAM_UPLOAD_THRESHOLD = 5 * 1024 * 1024
UPLOAD_MARKER_KEY = "triptych_upload"
FOLDER_MARKER_KEY = "triptych_folder"
_HELD = (*RETRYABLE, *BLOCKED)
BLOCKED_BY: dict[str, Block] = {
    DriveFullError.__name__: "full",
    DriveSignInError.__name__: "sign_in",
    OAuthError.__name__: "sign_in",
}


class StagedFileError(DriveError):
    pass


@dataclass(frozen=True)
class _Upload:
    marker: str
    parent: str
    name: str
    blob: str
    resumed: bool


def _now_ms() -> int:
    return int(time.time() * 1000)


def pending_id() -> str:
    return f"{PENDING_PREFIX}{uuid.uuid4().hex}"


def enqueue(conn: Connection, op: Op, **payload: Any) -> None:
    conn.execute(
        "INSERT INTO sync_queue (op, payload, created_at) VALUES (?, ?, ?)", (op, json.dumps(payload), _now_ms())
    )


def pending_targets(conn: Connection) -> set[str]:
    targets: set[str] = set()
    for row in conn.execute("SELECT payload FROM sync_queue WHERE status = 'pending'"):
        payload = json.loads(row["payload"])
        for key in ("target", "created"):
            value = payload.get(key)
            if value:
                targets.add(_resolve(conn, value))
    return targets


def _resolve(conn: Connection, drive_id: str) -> str:
    if not drive_id.startswith(PENDING_PREFIX):
        return drive_id
    row = conn.execute("SELECT drive_id FROM drive_alias WHERE pending_id = ?", (drive_id,)).fetchone()
    return row["drive_id"] if row else drive_id


class Outbox:
    def __init__(
        self,
        catalog: Catalog,
        client: DriveClient,
        on_change: Callable[[], None],
        resync: Callable[[str], None],
        *,
        blobs: BlobStore | None = None,
        lanes: Lanes | None = None,
    ) -> None:
        self._catalog = catalog
        self._blobs = blobs
        self._lanes = lanes
        self._uploads = ThreadPoolExecutor(max_workers=UPLOAD_WORKERS, thread_name_prefix="drive-upload")
        self._client = client
        self._on_change = on_change
        self._resync = resync
        self._lock = threading.Lock()
        self._folders: dict[str, str] = {}

    def close(self) -> None:
        self._uploads.shutdown(wait=True, cancel_futures=True)

    def counts(self) -> tuple[int, int]:
        rows = self._catalog.conn().execute("SELECT status, count(*) AS n FROM sync_queue GROUP BY status")
        found = {r["status"]: int(r["n"]) for r in rows}
        return found.get("pending", 0), found.get("failed", 0)

    def requeue(self) -> None:
        with transaction(self._catalog.conn()) as conn:
            conn.execute("UPDATE sync_queue SET status = 'pending', attempts = 0, next_attempt_at = 0")

    def unsaved(self) -> list[str]:
        rows = self._catalog.conn().execute(
            "SELECT m.name FROM sync_queue q JOIN media m ON m.drive_file_id = json_extract(q.payload, '$.created') "
            "WHERE q.op = 'upload' AND q.status = 'failed' AND m.status != 'missing' ORDER BY q.id"
        )
        return [str(r["name"]) for r in rows]

    def blocked_by(self) -> Block | None:
        row = (
            self._catalog.conn()
            .execute("SELECT last_error FROM sync_queue WHERE status = 'pending' AND attempts > 0 ORDER BY id LIMIT 1")
            .fetchone()
        )
        return None if row is None else BLOCKED_BY.get(row["last_error"])

    def next_attempt_in(self) -> float | None:
        row = (
            self._catalog.conn()
            .execute("SELECT next_attempt_at FROM sync_queue WHERE status = 'pending' ORDER BY id LIMIT 1")
            .fetchone()
        )
        if row is None:
            return None
        return max(0.0, (int(row["next_attempt_at"]) - _now_ms()) / 1000)

    def flush(self, limit: int | None = None) -> int:
        with self._lock:
            conn = self._catalog.conn()
            done = 0
            sent = 0
            while limit is None or sent < limit:
                head = self._next_due(conn)
                if head is None:
                    break
                if head["op"] == "upload":
                    remaining = None if limit is None else limit - sent
                    finished, dispatched, retry = self._flush_uploads(conn, remaining)
                    done += finished
                    sent += dispatched
                    if retry:
                        break
                    continue
                payload: dict[str, Any] = json.loads(head["payload"])
                try:
                    outcome: DriveFile | DriveError | None = self._send(conn, head["op"], payload)
                except DriveError as exc:
                    outcome = exc
                sent += 1
                status = self._settle(conn, head, outcome)
                if status == "done":
                    done += 1
                    self._on_change()
                if status == "retry":
                    break
            return done

    def _next_due(self, conn: Connection) -> Row | None:
        row = conn.execute("SELECT * FROM sync_queue WHERE status = 'pending' ORDER BY id LIMIT 1").fetchone()
        if row is None or int(row["next_attempt_at"]) > _now_ms():
            return None
        return row

    def _settle(self, conn: Connection, row: Row, outcome: DriveFile | DriveError | None) -> str:
        payload: dict[str, Any] = json.loads(row["payload"])
        refused = isinstance(outcome, DriveError) and not isinstance(outcome, _HELD)
        kept = refused and self._only_local(conn, row["op"], payload)
        if refused and not kept:
            try:
                self._take_drives_version(conn, row["op"], payload)
            except _HELD as exc:
                outcome = exc
        if isinstance(outcome, _HELD):
            attempts = int(row["attempts"]) + 1
            delay = min(MAX_BACKOFF_S, 2 ** (attempts - 1)) + secrets.randbelow(1000) / 1000
            with transaction(conn):
                conn.execute(
                    "UPDATE sync_queue SET attempts = ?, next_attempt_at = ?, last_error = ? WHERE id = ?",
                    (attempts, _now_ms() + int(delay * 1000), type(outcome).__name__, row["id"]),
                )
            return "retry"
        if isinstance(outcome, DriveError):
            log.warning("drive refused %s: %s", row["op"], type(outcome).__name__)
            with transaction(conn):
                if kept:
                    conn.execute(
                        "UPDATE sync_queue SET status = 'failed', last_error = ? WHERE id = ?",
                        (type(outcome).__name__, row["id"]),
                    )
                else:
                    conn.execute("DELETE FROM sync_queue WHERE id = ?", (row["id"],))
            return "refused"
        with transaction(conn):
            if outcome is not None and payload.get("created"):
                self._adopt(conn, payload["created"], outcome.id)
            if row["op"] == "appdata" and not payload.get("delete"):
                name = str(payload["name"])
                if name.startswith("triptych-project-") and name.endswith(".json"):
                    uid = name[len("triptych-project-") : -len(".json")]
                    if uid:
                        conn.execute(
                            "UPDATE project SET published = 1, drive_file_id = ? WHERE uid = ?",
                            (name, uid),
                        )
            conn.execute("DELETE FROM sync_queue WHERE id = ?", (row["id"],))
        return "done"

    def _flush_uploads(self, conn: Connection, limit: int | None) -> tuple[int, int, bool]:
        in_flight: dict[Future[DriveFile | DriveError], Row] = {}
        last_id = 0
        done = 0
        dispatched = 0
        retry = False
        queue_blocked = False

        def fill() -> None:
            nonlocal last_id, dispatched, queue_blocked
            if retry or queue_blocked:
                return
            slots = UPLOAD_WORKERS - len(in_flight)
            if limit is not None:
                slots = min(slots, limit - dispatched)
            if slots <= 0:
                return
            rows = conn.execute(
                "SELECT * FROM sync_queue WHERE status = 'pending' AND id > ? ORDER BY id LIMIT ?",
                (last_id, slots),
            ).fetchall()
            if not rows:
                return
            now = _now_ms()
            ready: list[Row] = []
            for row in rows:
                if row["op"] != "upload" or int(row["next_attempt_at"]) > now:
                    queue_blocked = True
                    break
                ready.append(row)
            if not ready:
                return
            jobs: list[tuple[Row, _Upload]] = []
            with transaction(conn):
                for row in ready:
                    payload: dict[str, Any] = json.loads(row["payload"])
                    job = _Upload(
                        marker=str(payload["created"]),
                        parent=_resolve(conn, str(payload["parent"])),
                        name=str(payload["name"]),
                        blob=str(payload["blob"]),
                        resumed=bool(payload.get("sent")) or int(row["attempts"]) > 0,
                    )
                    if not payload.get("sent"):
                        payload["sent"] = True
                        conn.execute("UPDATE sync_queue SET payload = ? WHERE id = ?", (json.dumps(payload), row["id"]))
                    jobs.append((row, job))
            for row, job in jobs:
                in_flight[self._uploads.submit(self._upload, job)] = row
                last_id = int(row["id"])
                dispatched += 1

        fill()
        while in_flight:
            completed, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            changed = False
            for fut in completed:
                row = in_flight.pop(fut)
                status = self._settle(conn, row, fut.result())
                if status == "done":
                    done += 1
                    changed = True
                elif status == "retry":
                    retry = True
            if changed:
                self._on_change()
            fill()
        return done, dispatched, retry

    def _upload(self, job: _Upload) -> DriveFile | DriveError:
        if self._lanes is None:
            return self._upload_now(job)
        with self._lanes.network.slot():
            outcome = self._upload_now(job)
        if isinstance(outcome, RETRYABLE):
            self._lanes.network.backoff()
        return outcome

    def _upload_now(self, job: _Upload) -> DriveFile | DriveError:
        root = self._client.root_id()
        if job.parent != root and not job.parent.startswith(PENDING_PREFIX):
            outcome = self._upload_into(job, job.parent)
            if not isinstance(outcome, DriveError) or isinstance(outcome, (*_HELD, StagedFileError)):
                return outcome
        return self._upload_into(job, root)

    def _upload_into(self, job: _Upload, parent: str) -> DriveFile | DriveError:
        try:
            if job.resumed:
                found = self._client.find_by_property(parent, UPLOAD_MARKER_KEY, job.marker)
                if found is not None:
                    return found
            if self._blobs is None:
                return DriveUnavailableError("the staged file store is locked")
            try:
                with self._blobs.open_plain(job.blob) as stream:
                    if stream.size > STREAM_UPLOAD_THRESHOLD:
                        return self._client.upload_stream(
                            job.name, stream, stream.size, parent, {UPLOAD_MARKER_KEY: job.marker}
                        )
                    data = stream.read()
            except (FileNotFoundError, BlobCorruptError):
                return StagedFileError("the staged file is missing or damaged")
            return self._client.upload(job.name, data, parent, {UPLOAD_MARKER_KEY: job.marker})
        except DriveError as exc:
            return exc

    def _send(self, conn: Connection, op: str, payload: dict[str, Any]) -> DriveFile | None:
        def r(key: str) -> str:
            found = _resolve(conn, str(payload[key]))
            if found.startswith(PENDING_PREFIX):
                raise DriveNotFoundError(f"the {key} is not on Drive")
            return found

        match op:
            case "rename":
                return self._client.rename(r("target"), str(payload["name"]))
            case "move":
                old = payload.get("old_parent")
                return self._client.move(r("target"), r("parent"), _resolve(conn, old) if old else None)
            case "trash" | "untrash":
                return self._client.set_trashed(r("target"), op == "trash")
            case "new_folder":
                try:
                    return self._client.create_folder(str(payload["name"]), r("parent"))
                except _HELD:
                    raise
                except DriveError:
                    return self._client.create_folder(str(payload["name"]), self._client.root_id())
            case "copy":
                return self._client.copy(r("source"), r("parent"), str(payload["name"]))
            case "props":
                return self._client.set_properties(r("target"), dict(payload["properties"]))
            case "log":
                folder_name, data = str(payload["folder"]), str(payload["content"]).encode()
                try:
                    return self._client.upload(str(payload["name"]), data, self._marked_folder(folder_name))
                except DriveNotFoundError:
                    self._folders.pop(folder_name, None)
                    return self._client.upload(str(payload["name"]), data, self._marked_folder(folder_name))
            case "appdata":
                name = str(payload["name"])
                if payload.get("delete"):
                    self._client.delete_appdata(name)
                    return None
                data = bytes.fromhex(payload["data"]) if "data" in payload else payload["content"].encode()
                self._client.write_appdata(name, data)
                return None
            case _:
                raise DriveError(f"unknown queued change {op}")

    def _marked_folder(self, name: str) -> str:
        cached = self._folders.get(name)
        if cached is not None:
            return cached
        root = self._client.root_id()
        found = self._client.find_by_property(root, FOLDER_MARKER_KEY, name)
        if found is None:
            found = self._client.create_folder(name, root)
            self._client.set_properties(found.id, {FOLDER_MARKER_KEY: name})
        self._folders[name] = found.id
        return found.id

    def _adopt(self, conn: Connection, temporary: str, real: str) -> None:
        conn.execute("INSERT OR REPLACE INTO drive_alias (pending_id, drive_id) VALUES (?, ?)", (temporary, real))
        conn.execute("UPDATE folder SET drive_folder_id = ? WHERE drive_folder_id = ?", (real, temporary))
        conn.execute("UPDATE folder SET drive_parent_id = ? WHERE drive_parent_id = ?", (real, temporary))
        conn.execute("UPDATE media SET drive_file_id = ? WHERE drive_file_id = ?", (real, temporary))
        conn.execute("UPDATE media SET drive_parent_id = ? WHERE drive_parent_id = ?", (real, temporary))

    def _only_local(self, conn: Connection, op: str, payload: dict[str, Any]) -> bool:
        if op in ("upload", "new_folder"):
            return True
        refs = [str(payload[key]) for key in ("target", "source", "parent") if payload.get(key)]
        return any(
            conn.execute(
                "SELECT 1 FROM sync_queue WHERE status = 'failed' AND json_extract(payload, '$.created') = ?", (ref,)
            ).fetchone()
            for ref in refs
            if ref.startswith(PENDING_PREFIX)
        )

    def _take_drives_version(self, conn: Connection, op: str, payload: dict[str, Any]) -> None:
        if op == "copy":
            conn.execute("UPDATE media SET status = 'missing' WHERE drive_file_id = ?", (payload["created"],))
            self._on_change()
            return
        target = _resolve(conn, str(payload.get("target") or PENDING_PREFIX))
        if target.startswith(PENDING_PREFIX):
            return
        try:
            self._resync(target)
        except _HELD:
            raise
        except DriveError as exc:
            log.warning("could not re-read a refused drive change: %s", type(exc).__name__)
