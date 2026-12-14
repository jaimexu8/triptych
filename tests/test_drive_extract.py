from __future__ import annotations

import io
import json
import struct
import threading
import time
import zipfile
from collections.abc import Generator, Mapping
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from PIL import Image

from conftest import PASSPHRASE, FakeClock
from triptych.catalog.db import transaction
from triptych.config import Config
from triptych.drive.cache import evict_cached_files
from triptych.drive.client import ByteStream
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.drive.model import DriveFile
from triptych.drive.oauth import UrllibTransport
from triptych.drive.outbox import PENDING_PREFIX, UPLOAD_MARKER_KEY
from triptych.jobs import Priority
from triptych.library import actions, archives, batch_jobs
from triptych.session import AppState, Services


def _png(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 16), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class SlowDrive(FakeDrive):
    def __init__(self) -> None:
        super().__init__()
        self.active = 0
        self.peak = 0
        self.uploads = 0
        self._count = threading.Lock()

    def upload(self, name: str, data: bytes, parent: str, app_properties: Mapping[str, str] | None = None) -> DriveFile:
        with self._count:
            self.active += 1
            self.uploads += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.05)
            return super().upload(name, data, parent, app_properties)
        finally:
            with self._count:
                self.active -= 1


@pytest.fixture
def drive() -> SlowDrive:
    return SlowDrive()


@pytest.fixture
def state(config: Config, clock: FakeClock, drive: SlowDrive, library: Path) -> Generator[AppState]:
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    app_state.add_source(str(library), PASSPHRASE)
    yield app_state
    app_state.lock()


def _sync(srv: Services) -> None:
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()


def _flush(srv: Services) -> None:
    assert srv.drive_outbox is not None
    srv.drive_outbox.flush()
    _sync(srv)


def _add_zip(srv: Services, drive: FakeDrive, entries: dict[str, bytes]) -> int:
    drive.add_file("pack.zip", _zip(entries), ROOT_ID)
    _sync(srv)
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE source = 'drive' AND name = 'pack.zip'").fetchone()
    return int(row["id"])


def _remote(drive: FakeDrive) -> dict[str, str]:
    files = {f.id: f for f in drive.list_all()}

    def path(f: DriveFile) -> str:
        parent = files.get(f.parent or "")
        return f.name if parent is None or parent.id == ROOT_ID else f"{path(parent)}/{f.name}"

    return {path(f): f.id for f in files.values() if not f.trashed and f.id != ROOT_ID and not f.is_folder}


ENTRIES = {
    "pack/a.png": _png((255, 0, 0)),
    "pack/sub/b.png": _png((0, 255, 0)),
    "pack/sub/c.png": _png((0, 0, 255)),
}


def test_drive_extraction_is_usable_before_anything_is_uploaded(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)

    result = archives.extract_archive(srv, zip_id)

    assert result["extracted_files"] == 3
    assert drive.uploads == 0
    conn = srv.catalog.conn()
    rows = conn.execute(
        "SELECT id, rel_path, drive_file_id, blob_id, status FROM media "
        "WHERE source = 'drive' AND type = 'image' ORDER BY rel_path"
    ).fetchall()
    assert [r["rel_path"] for r in rows] == ["pack/a.png", "pack/sub/b.png", "pack/sub/c.png"]
    assert all(r["drive_file_id"].startswith(PENDING_PREFIX) and r["blob_id"] and r["status"] == "ok" for r in rows)
    assert srv.blobs is not None
    assert srv.blobs.get(rows[0]["blob_id"]) == ENTRIES["pack/a.png"]
    thumb = srv.assets.ensure(int(rows[0]["id"]), "thumb", Priority.INTERACTIVE)
    srv.work.drain()
    assert thumb.result() is True
    assert drive.uploads == 0


def test_extract_drops_truncated_blob_and_redownloads(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    assert srv.blobs is not None
    full = _zip(ENTRIES)
    file = drive.add_file("pack.zip", full, ROOT_ID)
    _sync(srv)
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE drive_file_id = ?", (file.id,)).fetchone()
    zip_id = int(row["id"])
    bad_id = srv.blobs.put(full[: max(64, len(full) // 4)])
    with transaction(srv.catalog.conn()):
        srv.catalog.conn().execute(
            "UPDATE media SET blob_id = ?, size_bytes = ? WHERE id = ?",
            (bad_id, srv.blobs.plain_size(bad_id), zip_id),
        )

    result = archives.extract_archive(srv, zip_id)

    assert result["extracted_files"] == 3
    again = srv.catalog.conn().execute("SELECT blob_id, size_bytes FROM media WHERE id = ?", (zip_id,)).fetchone()
    assert again["blob_id"] != bad_id
    assert int(again["size_bytes"]) == len(full)
    assert not srv.blobs.exists(bad_id)


def test_extract_redownloads_when_local_headers_are_corrupt(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    assert srv.blobs is not None
    full = _zip(ENTRIES)
    file = drive.add_file("pack.zip", full, ROOT_ID)
    _sync(srv)
    row = (
        srv.catalog.conn().execute("SELECT id, content_hash FROM media WHERE drive_file_id = ?", (file.id,)).fetchone()
    )
    zip_id = int(row["id"])
    damaged = bytearray(full)
    second = damaged.find(b"PK\x03\x04", 4)
    assert second > 0
    damaged[second : second + 4] = b"XXXX"
    bad_id = srv.blobs.put(bytes(damaged))
    with transaction(srv.catalog.conn()):
        srv.catalog.conn().execute(
            "UPDATE media SET blob_id = ?, size_bytes = ?, content_hash = ? WHERE id = ?",
            (bad_id, len(damaged), row["content_hash"], zip_id),
        )

    result = archives.extract_archive(srv, zip_id)

    assert result["extracted_files"] == 3
    again = srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (zip_id,)).fetchone()
    assert again["blob_id"] != bad_id
    assert not srv.blobs.exists(bad_id)


def _zip_with_dir(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("pack/", b"")
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _eocd_offset(data: bytes) -> int:
    return int(struct.unpack("<4sHHHHIIH", data[-22:])[6])


def _insert_gap_before_cd(raw: bytes, gap: bytes) -> bytes:
    offset_cd = _eocd_offset(raw)
    return raw[:offset_cd] + gap + raw[offset_cd:]


def _entry_offsets(raw: bytes) -> list[int]:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        return [info.header_offset for info in zf.infolist()]


def test_extract_and_archive_zip_with_gap_before_central_directory(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    entries = {f"pack/写真_{i}.png": _png((i * 40 % 256, i * 20 % 256, 100)) for i in range(6)}
    base = _zip_with_dir(entries)
    padded = _insert_gap_before_cd(base, b"\x1d\x82\xd1\xd6" * 64)

    with zipfile.ZipFile(io.BytesIO(padded)) as raw_zf, pytest.raises(zipfile.BadZipFile, match="Bad magic number"):
        raw_zf.read("pack/写真_0.png")

    drive.add_file("pack.zip", padded, ROOT_ID)
    _sync(srv)
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE source = 'drive' AND name = 'pack.zip'").fetchone()
    zip_id = int(row["id"])

    job = batch_jobs.enqueue_extract(srv, [zip_id], media_only=True, archive=True, password=None)
    srv.work.drain()
    assert srv.batch_jobs is not None
    done = srv.batch_jobs.get(job["id"])
    assert done is not None
    assert done["status"] == "completed"
    assert done["result"]["failed"] == []
    assert done["result"]["archive_failed"] == []
    assert done["result"]["extracted"] == [{"media_id": zip_id, "folder_name": "pack", "files": 6}]

    _flush(srv)
    remote = _remote(drive)
    assert "Archive/pack.zip" in remote
    assert {p for p in remote if p.startswith("pack/")} == set(entries)


def test_extract_zip_with_mid_archive_gap_multiple_gaps_sfx_and_negative_concat(
    state: AppState, drive: SlowDrive
) -> None:
    srv = state.services()
    entries = {f"pack/img_{i}.png": _png((i * 30 % 256, 50, 200)) for i in range(6)}
    base = _zip_with_dir(entries)
    offsets = _entry_offsets(base)
    offset_cd = _eocd_offset(base)

    mid_pos = offsets[3]
    mid_gap = base[:mid_pos] + (b"\xaa" * 512) + base[mid_pos:]

    two_gaps = (
        base[: offsets[2]]
        + (b"\xbb" * 300)
        + base[offsets[2] : offsets[5]]
        + (b"\xcc" * 400)
        + base[offsets[5] : offset_cd]
        + (b"\xdd" * 200)
        + base[offset_cd:]
    )

    sfx = b"MZ\x90\x00SFX_STUB" + (b"\x00" * 1024) + base

    eocd = list(struct.unpack("<4sHHHHIIH", base[-22:]))
    eocd[6] = int(eocd[6]) + 128
    neg_concat = base[:-22] + struct.pack("<4sHHHHIIH", *eocd)

    for label, payload in [
        ("mid_gap.zip", mid_gap),
        ("two_gaps.zip", two_gaps),
        ("sfx.zip", sfx),
        ("neg_concat.zip", neg_concat),
    ]:
        drive.add_file(label, payload, ROOT_ID)
    _sync(srv)

    for label in ("mid_gap.zip", "two_gaps.zip", "sfx.zip", "neg_concat.zip"):
        row = (
            srv.catalog.conn().execute("SELECT id FROM media WHERE source = 'drive' AND name = ?", (label,)).fetchone()
        )
        zip_id = int(row["id"])
        res = archives.extract_archive(srv, zip_id)
        assert res["extracted_files"] == 6
        zf, _ = archives.open_zip_archive(srv, zip_id)
        with zf:
            for name, expected in entries.items():
                assert archives.read_zip_entry(zf, name) == expected


def test_queued_uploads_run_in_parallel_and_land_in_the_right_folders(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    entries = {f"pack/photo_{i}.png": _png((i, i, i)) for i in range(12)}
    entries["pack/sub/deep.png"] = _png((9, 9, 9))
    zip_id = _add_zip(srv, drive, entries)
    archives.extract_archive(srv, zip_id)

    _flush(srv)

    assert drive.uploads == 13
    assert drive.peak > 1
    remote = _remote(drive)
    assert {p for p in remote if p.startswith("pack/")} == {f"pack/photo_{i}.png" for i in range(12)} | {
        "pack/sub/deep.png"
    }
    conn = srv.catalog.conn()
    assert conn.execute("SELECT count(*) FROM sync_queue").fetchone()[0] == 0
    staged = conn.execute(
        "SELECT drive_file_id, blob_id FROM media WHERE source = 'drive' AND rel_path = 'pack/sub/deep.png'"
    ).fetchone()
    assert staged["drive_file_id"] == remote["pack/sub/deep.png"]
    assert staged["blob_id"] is not None


def _queue_resumed_upload(srv: Services, staged_id: str) -> None:
    assert srv.blobs is not None
    blob = srv.blobs.put(b"data")
    payload = {"created": staged_id, "parent": ROOT_ID, "name": "x.png", "blob": blob, "sent": True}
    srv.catalog.conn().execute(
        "INSERT INTO sync_queue (op, payload, created_at) VALUES ('upload', ?, 0)", (json.dumps(payload),)
    )


def test_an_upload_interrupted_after_drive_accepted_it_is_not_duplicated(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    _queue_resumed_upload(srv, "pending:interrupted")
    already = drive.upload("x.png", b"data", ROOT_ID, {UPLOAD_MARKER_KEY: "pending:interrupted"})
    assert srv.drive_outbox is not None

    srv.drive_outbox.flush()

    assert drive.uploads == 1
    assert [f.id for f in drive.list_all() if f.name == "x.png"] == [already.id]
    conn = srv.catalog.conn()
    assert conn.execute("SELECT count(*) FROM sync_queue").fetchone()[0] == 0
    alias = conn.execute("SELECT drive_id FROM drive_alias WHERE pending_id = 'pending:interrupted'").fetchone()
    assert alias["drive_id"] == already.id


def test_an_upload_interrupted_before_drive_accepted_it_is_sent_once(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    _queue_resumed_upload(srv, "pending:lost")
    assert srv.drive_outbox is not None

    srv.drive_outbox.flush()

    assert drive.uploads == 1
    assert [f.app_properties.get(UPLOAD_MARKER_KEY) for f in drive.list_all() if f.name == "x.png"] == ["pending:lost"]


def test_staged_files_are_never_evicted_before_they_upload(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    archives.extract_archive(srv, zip_id)
    conn = srv.catalog.conn()

    assert conn.execute("SELECT blob_id FROM media WHERE id = ?", (zip_id,)).fetchone()["blob_id"] is not None
    assert evict_cached_files(srv, 0) == 1
    assert conn.execute("SELECT blob_id FROM media WHERE id = ?", (zip_id,)).fetchone()["blob_id"] is None
    staged = conn.execute("SELECT blob_id FROM media WHERE blob_id IS NOT NULL").fetchall()
    assert len(staged) == 3
    assert srv.blobs is not None
    assert all(srv.blobs.path_for(r["blob_id"]).is_file() for r in staged)

    _flush(srv)

    assert evict_cached_files(srv, 0) == 3


def test_queued_uploads_resume_after_the_app_is_locked_and_reopened(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    archives.extract_archive(srv, zip_id)
    state.lock()
    assert drive.uploads == 0

    state.unlock(PASSPHRASE)
    _flush(state.services())

    assert {p for p in _remote(drive) if p.startswith("pack/")} == set(ENTRIES)


def test_undoing_a_drive_extraction_trashes_the_new_folder(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    result = archives.extract_archive(srv, zip_id)
    _flush(srv)

    actions.undo_batch(srv, result["batch_id"])
    _flush(srv)

    pack = [f for f in drive.list_all() if f.name == "pack" and f.is_folder]
    assert [f.trashed for f in pack] == [True]
    visible = srv.catalog.conn().execute(
        "SELECT count(*) FROM media WHERE source = 'drive' AND type = 'image' AND status != 'missing'"
    )
    assert visible.fetchone()[0] == 0


def test_extracting_twice_makes_a_second_folder(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, {"pack/a.png": ENTRIES["pack/a.png"]})
    archives.extract_archive(srv, zip_id)
    second = archives.extract_archive(srv, zip_id)
    _flush(srv)

    assert second["extracted_files"] == 1
    names = sorted(f.name for f in drive.list_all() if f.is_folder and f.parent == ROOT_ID)
    assert names == ["pack", "pack copy"]


def test_a_cut_off_drive_extraction_resumes_into_the_same_folder_without_duplicates(
    state: AppState, drive: SlowDrive
) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    done = [0]
    folders: list[int] = []

    def count(n: int) -> None:
        done[0] += n

    first = archives.extract_archive(
        srv, zip_id, advance=count, is_cancelled=lambda: done[0] >= 1, on_folder=folders.append
    )
    second = archives.extract_archive(srv, zip_id, resume=archives.ResumePoint(folders[0]))
    _flush(srv)

    assert (first["extracted_files"], second["extracted_files"]) == (1, 2)
    assert {p for p in _remote(drive) if p != "pack.zip"} == set(ENTRIES)


def _pending_extracts(srv: Services) -> int:
    return int(srv.catalog.conn().execute("SELECT count(*) FROM pending_extract").fetchone()[0])


def test_an_extraction_interrupted_by_locking_finishes_after_unlock(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    batch_jobs.enqueue_extract(srv, [zip_id], True, False, None, origin="Mac")
    state.lock()

    state.unlock(PASSPHRASE)
    srv = state.services()
    assert _pending_extracts(srv) == 1
    resumed = batch_jobs.resume_extractions(srv)
    srv.work.drain()
    _flush(srv)

    assert [job["origin"] for job in resumed] == ["Mac"]
    assert srv.batch_jobs is not None
    finished = srv.batch_jobs.get(resumed[0]["id"])
    assert finished is not None
    assert finished["status"] == "completed"
    assert _pending_extracts(srv) == 0
    assert {p for p in _remote(drive) if p != "pack.zip"} == set(ENTRIES)


def test_a_cancelled_extraction_does_not_resume(state: AppState, drive: SlowDrive) -> None:
    srv = state.services()
    zip_id = _add_zip(srv, drive, ENTRIES)
    job = batch_jobs.enqueue_extract(srv, [zip_id], True, False, None)
    assert srv.batch_jobs is not None
    srv.batch_jobs.cancel(job["id"])
    state.lock()

    state.unlock(PASSPHRASE)

    assert _pending_extracts(state.services()) == 0
    assert batch_jobs.resume_extractions(state.services()) == []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    peers: ClassVar[set[int]] = set()

    def do_GET(self) -> None:
        type(self).peers.add(self.client_address[1])
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_transport_reuses_one_connection_for_repeated_requests() -> None:
    _Handler.peers = set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        transport = UrllibTransport()
        url = f"http://127.0.0.1:{server.server_address[1]}/x"
        for _ in range(5):
            assert transport.request("GET", url).status == 200
    finally:
        server.shutdown()
        server.server_close()
    assert len(_Handler.peers) == 1


class UnprocessedDrive(SlowDrive):
    def add_file(
        self, name: str, content: bytes, parent: str = ROOT_ID, *, modified_ms: int = 1_700_000_000_000
    ) -> DriveFile:
        file = super().add_file(name, content, parent, modified_ms=modified_ms)
        if not name.endswith(".png"):
            return file
        with self._lock:
            return self._record(replace(file, width=None, height=None, has_thumbnail=False))


def test_extracted_images_know_their_size_before_and_after_drive_reports_it(
    config: Config, clock: FakeClock, library: Path
) -> None:
    drive = UnprocessedDrive()
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    app_state.add_source(str(library), PASSPHRASE)
    try:
        srv = app_state.services()
        zip_id = _add_zip(srv, drive, ENTRIES)
        archives.extract_archive(srv, zip_id)
        conn = srv.catalog.conn()
        query = "SELECT width, height FROM media WHERE source = 'drive' AND rel_path = 'pack/a.png'"
        assert tuple(conn.execute(query).fetchone()) == (24, 16)

        _flush(srv)

        assert drive.uploads == 3
        assert tuple(conn.execute(query).fetchone()) == (24, 16)
    finally:
        app_state.lock()


def test_rolling_outbox_does_not_wait_for_slow_upload_before_starting_later_ones(
    config: Config, clock: FakeClock, library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("triptych.drive.outbox.UPLOAD_WORKERS", 2)
    release_slow = threading.Event()
    fast_done = 0
    fast_lock = threading.Lock()

    class BlockingDrive(FakeDrive):
        def upload(
            self, name: str, data: bytes, parent: str, app_properties: Mapping[str, str] | None = None
        ) -> DriveFile:
            nonlocal fast_done
            if name == "slow.png":
                assert release_slow.wait(timeout=5.0), "later fast uploads should finish while slow.png is in flight"
            file = super().upload(name, data, parent, app_properties)
            if name != "slow.png":
                with fast_lock:
                    fast_done += 1
                    if fast_done == 3:
                        release_slow.set()
            return file

    drive = BlockingDrive()
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    app_state.add_source(str(library), PASSPHRASE)
    try:
        srv = app_state.services()
        assert srv.blobs is not None and srv.drive_outbox is not None
        conn = srv.catalog.conn()
        for name in ("slow.png", "fast_1.png", "fast_2.png", "fast_3.png"):
            blob = srv.blobs.put(b"img")
            payload = {"created": f"pending:{name}", "parent": ROOT_ID, "name": name, "blob": blob}
            conn.execute(
                "INSERT INTO sync_queue (op, payload, created_at) VALUES ('upload', ?, 0)", (json.dumps(payload),)
            )
        conn.commit()

        assert srv.drive_outbox.flush() == 4
        assert fast_done == 3
        assert release_slow.is_set()
    finally:
        app_state.lock()


def test_large_outbox_upload_streams_with_marker(
    config: Config, clock: FakeClock, library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("triptych.drive.outbox.STREAM_UPLOAD_THRESHOLD", 16)
    streamed: list[tuple[str, int, dict[str, str]]] = []

    class TrackingDrive(FakeDrive):
        def upload_stream(
            self,
            name: str,
            stream: ByteStream,
            size: int,
            parent: str,
            app_properties: Mapping[str, str] | None = None,
        ) -> DriveFile:
            streamed.append((name, size, dict(app_properties or {})))
            return super().upload_stream(name, stream, size, parent, app_properties)

    drive = TrackingDrive()
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    app_state.add_source(str(library), PASSPHRASE)
    try:
        srv = app_state.services()
        assert srv.blobs is not None and srv.drive_outbox is not None
        data = b"0123456789abcdef" * 10
        blob = srv.blobs.put(data)
        with srv.blobs.open_plain(blob) as reader:
            assert reader.size == len(data)
            assert reader.read(5) == b"01234"
            assert reader.seek(10) == 10
            assert reader.read(6) == b"abcdef"
        conn = srv.catalog.conn()
        payload = {"created": "pending:big", "parent": ROOT_ID, "name": "big.mp4", "blob": blob}
        conn.execute("INSERT INTO sync_queue (op, payload, created_at) VALUES ('upload', ?, 0)", (json.dumps(payload),))
        conn.commit()

        assert srv.drive_outbox.flush() == 1
        assert streamed == [("big.mp4", len(data), {UPLOAD_MARKER_KEY: "pending:big"})]
        uploaded = [f for f in drive.list_all() if f.name == "big.mp4"]
        assert len(uploaded) == 1
        assert uploaded[0].app_properties.get(UPLOAD_MARKER_KEY) == "pending:big"
        assert drive.download(uploaded[0].id, 0, len(data) - 1) == data
    finally:
        app_state.lock()
