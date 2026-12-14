from __future__ import annotations

import io
import threading
import zipfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.library import archives
from triptych.library.archives import (
    RangeSeekableFile,
    extract_archive,
    inspect_zip,
    open_zip_archive,
    plan_extraction,
    read_zip_entry,
)
from triptych.session import AppState


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (32, 32), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def sample_zip(library: Path) -> Path:
    zip_path = library / "bundle.zip"
    png_data = _make_sample_png()
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("photo1.png", png_data)
        zf.writestr("sub/photo2.png", png_data)
        zf.writestr("readme.txt", "Hello world from zip!")
    return zip_path


@pytest.fixture
def api(
    config: Config, clock: FakeClock, library: Path, sample_zip: Path
) -> Generator[tuple[TestClient, AppState, int]]:
    _ = sample_zip
    fake = FakeDrive()
    fake.seed(library)
    state = AppState(config, clock=clock, start_background=False, drive=fake)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        drive_sync = state.services().drive_sync
        assert drive_sync is not None
        drive_sync.run_once()

        # Find media_id for bundle.zip
        conn = state.services().catalog.conn()
        row = conn.execute("SELECT id FROM media WHERE name = 'bundle.zip'").fetchone()
        assert row is not None
        zip_id = int(row["id"])

        yield c, state, zip_id
    state.lock()


def test_inspect_and_read_zip_entries(api: tuple[TestClient, AppState, int]) -> None:
    _, state, zip_id = api
    services = state.services()

    zf, row = open_zip_archive(services, zip_id)
    with zf:
        assert row["name"] == "bundle.zip"
        info = inspect_zip(zf)
        assert info["counts"]["image"] == 2
        assert info["counts"]["other"] == 1
        assert "photo1.png" in info["samples"]

        # Read photo1.png
        data = read_zip_entry(zf, "photo1.png")
        assert data[:8] == b"\x89PNG\r\n\x1a\n"

        # Path traversal should be rejected
        with pytest.raises(ValueError, match="path traversal"):
            read_zip_entry(zf, "../escaped.txt")


def test_zip_api_endpoints(api: tuple[TestClient, AppState, int]) -> None:
    client, _, zip_id = api

    # Preview endpoint
    preview = client.get(f"/api/zip/{zip_id}/preview").json()
    assert preview["counts"]["image"] == 2
    assert preview["counts"]["other"] == 1

    # Browse endpoint
    browse = client.get(f"/api/zip/{zip_id}/browse").json()
    assert browse["name"] == "bundle.zip"
    assert isinstance(browse["folder_id"], int)
    assert isinstance(browse["breadcrumb"], list)
    assert len(browse["breadcrumb"]) >= 1
    assert len(browse["entries"]) >= 3

    # Thumbnail endpoint
    thumb = client.get(f"/api/zip/{zip_id}/entry/thumb", params={"entry": "photo1.png"})
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/jpeg"
    assert thumb.content[:3] == b"\xff\xd8\xff"

    # Raw entry streaming endpoint with range
    raw = client.get(f"/api/zip/{zip_id}/entry/raw", params={"entry": "readme.txt"}, headers={"Range": "bytes=0-4"})
    assert raw.status_code == 206
    assert raw.content == b"Hello"


def test_extract_single_zip_entry(api: tuple[TestClient, AppState, int]) -> None:
    client, state, zip_id = api

    res = client.post(f"/api/zip/{zip_id}/extract-entry", json={"entry": "sub/photo2.png"})
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "photo2.png"
    row = state.services().catalog.conn().execute("SELECT id FROM media WHERE name = 'photo2.png'").fetchone()
    assert row is not None
    file_resp = client.get(f"/api/media/{row['id']}/file")
    assert file_resp.status_code == 200
    assert file_resp.content[:8] == b"\x89PNG\r\n\x1a\n"

    bad = client.post(f"/api/zip/{zip_id}/extract-entry", json={"entry": "../escaped.txt"})
    assert bad.status_code == 400


def test_extract_zip_archive(api: tuple[TestClient, AppState, int]) -> None:
    client, state, zip_id = api

    res = client.post("/api/zip/extract", json={"media_ids": [zip_id], "media_only": True})
    assert res.status_code == 202
    job = res.json()["job"]
    assert job["kind"] == "extract"
    assert job["total"] == 2
    assert [j["id"] for j in client.get("/api/status").json()["active_jobs"]] == [job["id"]]

    state.services().work.drain()
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["status"] == "completed"
    assert done["done"] == 2
    assert done["result"]["extracted"] == [{"media_id": zip_id, "folder_name": "bundle", "files": 2}]
    assert done["result"]["failed"] == []

    conn = state.services().catalog.conn()
    rels = {
        str(r["rel_path"])
        for r in conn.execute("SELECT rel_path FROM media WHERE rel_path LIKE 'bundle/%' AND status != 'missing'")
    }
    assert rels == {"bundle/photo1.png", "bundle/sub/photo2.png"}


def test_extract_strips_single_wrapping_folder_and_junk(api: tuple[TestClient, AppState, int]) -> None:
    _, state, _ = api
    png = _make_sample_png()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("monkey/", "")
        zf.writestr("monkey/a.png", png)
        zf.writestr("monkey/sub/b.png", png)
        zf.writestr("monkey/.DS_Store", "junk")
        zf.writestr("__MACOSX/monkey/._a.png", "resource fork")
    services = state.services()
    assert isinstance(services.drive, FakeDrive) and services.drive_sync is not None
    services.drive.add_file("chicken.zip", buf.getvalue(), ROOT_ID)
    services.drive_sync.run_once()
    conn = services.catalog.conn()
    chicken = int(conn.execute("SELECT id FROM media WHERE name = 'chicken.zip'").fetchone()["id"])

    res = extract_archive(services, chicken, media_only=False)

    assert res["extracted_files"] == 2
    rels = sorted(
        str(r["rel_path"])
        for r in conn.execute("SELECT rel_path FROM media WHERE rel_path LIKE 'chicken/%' AND status != 'missing'")
    )
    assert rels == ["chicken/a.png", "chicken/sub/b.png"]
    assert conn.execute("SELECT 1 FROM folder WHERE rel_path = '__MACOSX'").fetchone() is None


def test_extracted_folder_and_files_appear_while_extraction_runs(api: tuple[TestClient, AppState, int]) -> None:
    _, state, _ = api
    png = _make_sample_png()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(3):
            zf.writestr(f"p{i}.png", png)
    services = state.services()
    assert isinstance(services.drive, FakeDrive) and services.drive_sync is not None
    services.drive.add_file("album.zip", buf.getvalue(), ROOT_ID)
    services.drive_sync.run_once()
    conn = services.catalog.conn()
    album = int(conn.execute("SELECT id FROM media WHERE name = 'album.zip'").fetchone()["id"])
    seen: list[tuple[bool, list[str], bool]] = []

    def edits_free() -> bool:
        result: list[bool] = []

        def probe() -> None:
            acquired = services.edits.acquire(timeout=2)
            if acquired:
                services.edits.release()
            result.append(acquired)

        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        return result[0]

    def advance(_: int) -> None:
        folder = conn.execute("SELECT id FROM folder WHERE rel_path = 'album'").fetchone()
        names = [
            str(r["name"])
            for r in conn.execute(
                "SELECT name FROM media WHERE rel_path >= 'album/' AND rel_path < 'album0' ORDER BY name"
            )
        ]
        seen.append((folder is not None, names, edits_free()))

    extract_archive(services, album, media_only=True, advance=advance)

    assert seen[0] == (True, ["p0.png"], True)
    assert seen[-1] == (True, ["p0.png", "p1.png", "p2.png"], True)


def test_zip_preview_samples_are_spread_and_thumbnails_cached(
    api: tuple[TestClient, AppState, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, _ = api
    png = _make_sample_png()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(20):
            zf.writestr(f"img_{i:02d}.png", png)
    services = state.services()
    assert isinstance(services.drive, FakeDrive) and services.drive_sync is not None
    services.drive.add_file("many.zip", buf.getvalue(), ROOT_ID)
    services.drive_sync.run_once()
    conn = services.catalog.conn()
    many = int(conn.execute("SELECT id FROM media WHERE name = 'many.zip'").fetchone()["id"])

    samples = client.get(f"/api/zip/{many}/preview").json()["samples"]
    assert samples[0] == "img_00.png"
    assert samples[-1] == "img_19.png"
    assert len(samples) == 9

    renders: list[bytes] = []
    real = archives.render_zip_entry_thumbnail

    def counting(data: bytes) -> bytes:
        renders.append(data)
        return real(data)

    monkeypatch.setattr(archives, "render_zip_entry_thumbnail", counting)
    for _ in range(2):
        assert client.get(f"/api/zip/{many}/entry/thumb", params={"entry": "img_05.png"}).status_code == 200
    assert len(renders) == 1


def test_reading_many_small_entries_uses_few_range_reads() -> None:
    png = _make_sample_png()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(300):
            zf.writestr(f"album/photo_{i:03d}.png", png)
    data = buf.getvalue()
    calls: list[tuple[int, int]] = []

    def read_range(start: int, length: int) -> bytes:
        calls.append((start, length))
        return data[start : start + length]

    with zipfile.ZipFile(RangeSeekableFile(len(data), read_range)) as zf:
        plan = plan_extraction(zf, media_only=True)
        assert len(plan) == 300
        assert all(len(e.parts) == 1 for e in plan)
        for entry in plan:
            assert zf.read(entry.info) == png

    assert len(calls) <= 5
