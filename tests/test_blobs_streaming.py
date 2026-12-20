from __future__ import annotations

import http.client
import io
import json
from collections.abc import Generator, Iterator
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock, index_all
from triptych import blobs
from triptych.api.app import create_app
from triptych.blobs import BlobStore, BlobStream, SealedWriter, new_blob_id
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.drive.reader import DriveReader
from triptych.library.media_range import MediaRangeServer, MediaSource
from triptych.media import imaging, pdf, video
from triptych.session import AppState
from triptych.vault import SecretKey


def _make_pdf(sizes: list[tuple[int, int]]) -> bytes:
    pages = [Image.new("RGB", size, (40 * i, 90, 160)) for i, size in enumerate(sizes)]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    return out.getvalue()


def _http_get(url: str) -> tuple[int, bytes]:
    parsed = urlparse(url)
    assert parsed.hostname is not None and parsed.port is not None
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        conn.request("GET", parsed.path)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


@pytest.fixture
def drive_app(
    config: Config, clock: FakeClock, library: Path
) -> Generator[tuple[TestClient, AppState, FakeDrive, int]]:
    (library / "Paris" / "guide.pdf").write_bytes(_make_pdf([(600, 800), (800, 600)]))
    fake = FakeDrive()
    fake.seed(library)
    state = AppState(config, clock=clock, start_background=False, drive=fake)
    try:
        with TestClient(create_app(config, state), base_url="http://127.0.0.1") as client:
            assert client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
            assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
            synced = client.post("/api/drive/sync")
            assert synced.status_code == 200
            root_id = int(synced.json()["root_folder_id"])
            index_all(state)
            yield client, state, fake, root_id
    finally:
        state.lock(keep_syncing=False)


def test_blob_stream_decrypts_each_chunk_once_across_small_reads(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "blobs", SecretKey.generate())
    data = bytes((i * 31) % 251 for i in range(blobs.CHUNK * 2 + 512 * 1024))
    blob_id = store.put(data)

    parts: list[bytes] = []
    with store.open_plain(blob_id) as stream:
        initial = stream.chunks_decrypted
        assert initial == 1
        while True:
            piece = stream.read(64 * 1024)
            if not piece:
                break
            parts.append(piece)
        assert stream.chunks_decrypted - initial == 3

    assert b"".join(parts) == data

    small_data = b"hello" * 20_000
    small_id = store.put(small_data)
    small_parts: list[bytes] = []
    with store.open_plain(small_id) as stream:
        while True:
            piece = stream.read(16 * 1024)
            if not piece:
                break
            small_parts.append(piece)
        stream.seek(0)
        assert stream.read(100) == small_data[:100]
        assert stream.chunks_decrypted == 1
    assert b"".join(small_parts) == small_data


@pytest.mark.parametrize("sealed", [False, True])
def test_iter_range_across_chunk_boundaries(tmp_path: Path, sealed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    store = BlobStore(tmp_path / "blobs", SecretKey.generate())
    data = bytes((i * 17 + 3) % 253 for i in range(blobs.CHUNK * 2 + 131_072))
    if sealed:
        blob_id = new_blob_id()
        writer = SealedWriter(store.root, store.public_key())
        writer.put_stream(blob_id, [data[i : i + 300_000] for i in range(0, len(data), 300_000)])
    else:
        blob_id = store.put(data)

    opened = 0
    orig_open = store.open_plain

    def spy_open(bid: str) -> BlobStream:
        nonlocal opened
        opened += 1
        return orig_open(bid)

    monkeypatch.setattr(store, "open_plain", spy_open)

    full_slices = list(store.iter_range(blob_id, 0, len(data) - 1, chunk_size=256 * 1024))
    assert b"".join(full_slices) == data
    assert all(len(s) <= 256 * 1024 for s in full_slices)
    assert opened == 1

    start = blobs.CHUNK - 123
    end = blobs.CHUNK + 456
    assert b"".join(store.iter_range(blob_id, start, end, chunk_size=64 * 1024)) == data[start : end + 1]
    assert b"".join(store.iter_range(blob_id, blobs.CHUNK, blobs.CHUNK)) == data[blobs.CHUNK : blobs.CHUNK + 1]
    assert b"".join(store.iter_range(blob_id, len(data) - 50, len(data) + 500)) == data[-50:]

    assert list(store.iter_range(blob_id, 10, 5)) == []
    assert list(store.iter_range(blob_id, 0, -1)) == []
    assert list(store.iter_range(blob_id, len(data), len(data) + 10)) == []

    empty_id = store.put(b"")
    assert list(store.iter_range(empty_id, 0, 0)) == []
    assert list(store.iter_range(empty_id, 0, -1)) == []


def test_write_chunks_observes_small_and_streamed_files(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "blobs", SecretKey.generate())

    small_obs: list[tuple[float, int]] = []
    small = b"tiny payload"
    small_id = store.put(small, observe=lambda dt, n: small_obs.append((dt, n)))
    assert store.get(small_id) == small
    assert len(small_obs) == 1
    assert small_obs[0][0] >= 0.0
    assert small_obs[0][1] == len(small) + blobs.TAG

    exact_obs: list[tuple[float, int]] = []
    exact = b"x" * blobs.CHUNK
    exact_id = store.put(exact, observe=lambda dt, n: exact_obs.append((dt, n)))
    assert store.get(exact_id) == exact
    assert len(exact_obs) == 1
    assert exact_obs[0][1] == blobs.CHUNK + blobs.TAG

    stream_obs: list[tuple[float, int]] = []
    pieces = [b"a" * 600_000, b"b" * 600_000, b"c" * 600_000]
    stream_id = store.put_stream(pieces, observe=lambda dt, n: stream_obs.append((dt, n)))
    assert store.get(stream_id) == b"".join(pieces)
    assert len(stream_obs) == 2
    assert stream_obs[0][1] == blobs.CHUNK + blobs.TAG
    assert stream_obs[1][1] == (1_800_000 - blobs.CHUNK) + blobs.TAG


def test_assets_missing_many_filters_without_decrypting(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, state, _, _ = drive_app
    services = state.services()
    conn = services.catalog.conn()
    rows = conn.execute(
        "SELECT id FROM media WHERE type = 'image' AND name != 'broken.jpg' ORDER BY id LIMIT 5"
    ).fetchall()
    assert len(rows) == 5
    a_id, b_id, c_id, d_id, e_id = [int(r["id"]) for r in rows]

    for mid in (a_id, b_id, c_id, d_id):
        services.assets.queue(mid, "thumb")
    services.work.drain()

    conn.execute("UPDATE media SET mtime = mtime + 1 WHERE id = ?", (b_id,))
    c_blob = services.assets.get_blob(c_id, "thumb")
    assert c_blob is not None
    services.thumbs.delete(c_blob.blob_id)
    conn.execute("UPDATE asset SET blob_id = 'corrupt-id' WHERE media_id = ? AND kind = 'thumb'", (d_id,))

    def forbid_get(blob_id: str) -> bytes:
        raise AssertionError(f"blobs.get({blob_id}) must not be called")

    monkeypatch.setattr(services.thumbs, "get", forbid_get)

    assert services.assets.missing_many([], "thumb") == []
    missing = services.assets.missing_many([a_id, b_id, c_id, d_id, e_id, 999_999, a_id], "thumb")
    assert missing == [b_id, c_id, d_id, e_id, 999_999]

    large_ids = [a_id, *range(100_000, 100_950)]
    large_missing = services.assets.missing_many(large_ids, "thumb")
    assert a_id not in large_missing
    assert len(large_missing) == 950


def test_request_thumbs_skips_existing_without_decrypting(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, _, _ = drive_app
    services = state.services()
    conn = services.catalog.conn()
    rows = conn.execute(
        "SELECT id FROM media WHERE type = 'image' AND name != 'broken.jpg' ORDER BY id LIMIT 2"
    ).fetchall()
    existing_id, new_id = int(rows[0]["id"]), int(rows[1]["id"])

    assert client.post("/api/thumbs/request", json={"ids": [existing_id]}).status_code == 204
    services.work.drain()
    assert services.assets.has(existing_id, "thumb")

    def forbid_get(blob_id: str) -> bytes:
        raise AssertionError(f"thumbs.get({blob_id}) must not be called")

    monkeypatch.setattr(services.thumbs, "get", forbid_get)

    assert client.post("/api/thumbs/request", json={"ids": [existing_id, new_id]}).status_code == 204
    assert services.work.pending() == 1
    services.work.drain()
    assert services.assets.has(new_id, "thumb")


def test_drive_response_streams_via_iter_range_and_falls_back_when_blob_missing(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, _, _ = drive_app
    services = state.services()
    assert services.blobs is not None and services.drive is not None
    conn = services.catalog.conn()
    row = conn.execute("SELECT id, drive_file_id, size_bytes FROM media WHERE name = 'square.png'").fetchone()
    assert row is not None
    media_id = int(row["id"])
    raw = services.drive.download(str(row["drive_file_id"]), 0, int(row["size_bytes"]) - 1)
    blob_id = services.blobs.put(raw)
    conn.execute("UPDATE media SET blob_id = ?, sync_state = 'cached' WHERE id = ?", (blob_id, media_id))

    def forbid_read_range(bid: str, start: int, length: int) -> bytes:
        raise AssertionError("read_range must not be called; stream via iter_range")

    monkeypatch.setattr(services.blobs, "read_range", forbid_read_range)

    full = client.get(f"/api/media/{media_id}/file")
    assert full.status_code == 200
    assert full.content == raw

    partial = client.get(f"/api/media/{media_id}/file", headers={"Range": "bytes=4-19"})
    assert partial.status_code == 206
    assert partial.content == raw[4:20]

    services.blobs.delete(blob_id)
    fallback = client.get(f"/api/media/{media_id}/file")
    assert fallback.status_code == 200
    assert fallback.content == raw


def test_media_range_server_refcounts_overlapping_registrations(tmp_path: Path) -> None:
    store = BlobStore(tmp_path / "blobs", SecretKey.generate())
    payload = b"0123456789abcdef" * 1024
    blob_id = store.put(payload)

    class _Readers:
        blobs: BlobStore | None = store
        drive_reader: DriveReader | None = None

    src = MediaSource(
        media_id=42, source="drive", size_bytes=len(payload), ext="mp4", blob_id=blob_id, drive_file_id="d1"
    )
    with MediaRangeServer(_Readers()) as server:
        url1 = server.register(src)
        url2 = server.register(src)
        assert url1 == url2

        server.unregister(42)
        status, body = _http_get(url1)
        assert status == 200
        assert body == payload

        server.unregister(42)
        status_after, _ = _http_get(url1)
        assert status_after == 404


def test_pdf_page_and_size_caches_avoid_rerendering_and_invalidate(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, _, _ = drive_app
    services = state.services()
    conn = services.catalog.conn()
    row = conn.execute("SELECT id FROM media WHERE name = 'guide.pdf'").fetchone()
    assert row is not None
    pdf_id = int(row["id"])

    render_calls = 0
    orig_render = pdf.render_page

    def spy_render(source: pdf.Source, index: int, width_px: int) -> bytes:
        nonlocal render_calls
        render_calls += 1
        return orig_render(source, index, width_px)

    size_calls = 0
    orig_sizes = pdf.page_sizes

    def spy_sizes(source: pdf.Source) -> list[pdf.PageSize]:
        nonlocal size_calls
        size_calls += 1
        return orig_sizes(source)

    monkeypatch.setattr(pdf, "render_page", spy_render)
    monkeypatch.setattr(pdf, "page_sizes", spy_sizes)

    first_info = client.get(f"/api/media/{pdf_id}")
    second_info = client.get(f"/api/media/{pdf_id}")
    assert first_info.status_code == 200 and second_info.status_code == 200
    assert first_info.json()["pages"] == second_info.json()["pages"] == [{"w": 600, "h": 800}, {"w": 800, "h": 600}]
    assert size_calls == 1

    first_page = client.get(f"/api/media/{pdf_id}/pages/2", params={"width": 900})
    second_page = client.get(f"/api/media/{pdf_id}/pages/2", params={"width": 900})
    assert first_page.status_code == 200 and second_page.status_code == 200
    assert first_page.content == second_page.content
    assert render_calls == 1

    conn.execute("UPDATE media SET mtime = mtime + 10 WHERE id = ?", (pdf_id,))
    third_info = client.get(f"/api/media/{pdf_id}")
    third_page = client.get(f"/api/media/{pdf_id}/pages/2", params={"width": 900})
    assert third_info.status_code == 200 and third_page.status_code == 200
    assert size_calls == 2
    assert render_calls == 2


def test_pdf_thumbnail_encodes_jpeg_directly_without_png_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbid_from_bytes(data: bytes) -> bytes:
        raise AssertionError("pdf.thumbnail must not PNG round-trip via imaging.thumbnail_from_bytes")

    monkeypatch.setattr(imaging, "thumbnail_from_bytes", forbid_from_bytes)
    raw = pdf.thumbnail(_make_pdf([(600, 800)]))
    img = Image.open(io.BytesIO(raw))
    assert img.format == "JPEG"
    assert max(img.size) <= imaging.THUMB_EDGE


def test_sweep_orphan_blobs_preserves_media_uploads_and_partials(
    drive_app: tuple[TestClient, AppState, FakeDrive, int],
) -> None:
    _, state, _, _ = drive_app
    services = state.services()
    assert services.blobs is not None
    conn = services.catalog.conn()

    media_row = conn.execute("SELECT id FROM media WHERE type = 'image' LIMIT 1").fetchone()
    assert media_row is not None
    media_id = int(media_row["id"])

    media_blob = services.blobs.put(b"media-content")
    pending_blob = services.blobs.put(b"pending-upload")
    failed_blob = services.blobs.put(b"failed-upload")
    orphan_blob = services.blobs.put(b"orphan-content")

    conn.execute("UPDATE media SET blob_id = ? WHERE id = ?", (media_blob, media_id))
    conn.execute(
        "INSERT INTO sync_queue (op, payload, status, created_at) VALUES ('upload', ?, 'pending', 1)",
        (json.dumps({"blob": pending_blob, "parent": "root", "name": "a.jpg", "created": "pending:1"}),),
    )
    conn.execute(
        "INSERT INTO sync_queue (op, payload, status, created_at) VALUES ('upload', ?, 'failed', 2)",
        (json.dumps({"blob": failed_blob, "parent": "root", "name": "b.jpg", "created": "pending:2"}),),
    )

    part_file = services.blobs.path_for(media_blob).with_name(orphan_blob + ".part")
    part_file.write_bytes(b"in-progress")

    removed = services.sweep_orphan_blobs()
    assert removed == 1
    assert services.blobs.exists(media_blob)
    assert services.blobs.exists(pending_blob)
    assert services.blobs.exists(failed_blob)
    assert not services.blobs.exists(orphan_blob)
    assert part_file.is_file()


def test_assets_store_throttles_eviction_and_explicit_evict_still_works(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, state, _, _ = drive_app
    services = state.services()
    conn = services.catalog.conn()
    row = conn.execute("SELECT id FROM media WHERE name = 'square.png'").fetchone()
    assert row is not None
    media_id = int(row["id"])

    evict_calls = 0
    orig_evict = services.assets.evict

    def spy_evict(cap_bytes: int = 2 * (1 << 30)) -> int:
        nonlocal evict_calls
        evict_calls += 1
        return orig_evict(cap_bytes)

    def fake_thumb(_data: bytes) -> bytes:
        return b"\xff\xd8\xff\xd9"

    monkeypatch.setattr(services.assets, "evict", spy_evict)
    monkeypatch.setattr(imaging, "thumbnail_from_bytes", fake_thumb)

    for i in range(1, 32):
        conn.execute("UPDATE media SET mtime = ? WHERE id = ?", (1000 + i, media_id))
        services.assets.queue(media_id, "thumb")
        services.work.drain()
    assert evict_calls == 0

    conn.execute("UPDATE media SET mtime = 2000 WHERE id = ?", (media_id,))
    services.assets.queue(media_id, "thumb")
    services.work.drain()
    assert evict_calls == 1

    services.assets.free_unprotected()
    assert evict_calls == 2


def test_assets_iter_range_streams_chunks(drive_app: tuple[TestClient, AppState, FakeDrive, int]) -> None:
    _, state, _, _ = drive_app
    services = state.services()
    payload = b"proxy-data-" * 30_000
    blob_id = services.thumbs.put(payload)
    stream: Iterator[bytes] = services.assets.iter_range(blob_id, 100, 100_099, chunk_size=32 * 1024)
    chunks = list(stream)
    assert b"".join(chunks) == payload[100:100_100]
    assert all(len(c) <= 32 * 1024 for c in chunks)


def test_assets_shares_media_range_server_and_sees_set_drive_updates(
    drive_app: tuple[TestClient, AppState, FakeDrive, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, state, fake, _ = drive_app
    services = state.services()
    conn = services.catalog.conn()

    v1 = fake.upload("clip1.mp4", b"FIRST-VIDEO-BYTES", fake.root_id())
    conn.execute(
        "INSERT INTO media (source, rel_path, name, name_key, type, ext, size_bytes, mtime, status, drive_file_id) "
        "VALUES ('drive', 'clip1.mp4', 'clip1.mp4', 'clip1.mp4', 'video', 'mp4', ?, 100, 'ok', ?)",
        (len(b"FIRST-VIDEO-BYTES"), v1.id),
    )
    mid = int(conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (v1.id,)).fetchone()["id"])

    seen_ports: list[int | None] = []
    seen_bodies: list[bytes] = []

    def fake_poster(url: str, duration_ms: int | None) -> bytes:
        seen_ports.append(urlparse(url).port)
        status, body = _http_get(url)
        assert status == 200
        seen_bodies.append(body)
        return b"\xff\xd8\xff\xd9"

    monkeypatch.setattr(video, "poster_from_url", fake_poster)

    services.assets.queue(mid, "thumb")
    services.work.drain()

    fake2 = FakeDrive()
    v2 = fake2.upload("clip2.mp4", b"SECOND-VIDEO-DATA", fake2.root_id())
    conn.execute(
        "UPDATE media SET drive_file_id = ?, size_bytes = ?, mtime = 200 WHERE id = ?",
        (v2.id, len(b"SECOND-VIDEO-DATA"), mid),
    )
    services.assets.set_drive(fake2, DriveReader(fake2))

    services.assets.queue(mid, "thumb")
    services.work.drain()

    assert len(seen_ports) == 2
    assert seen_ports[0] == seen_ports[1]
    assert seen_bodies == [b"FIRST-VIDEO-BYTES", b"SECOND-VIDEO-DATA"]
