from __future__ import annotations

import io
import zipfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.config import Config
from triptych.library.archives import inspect_zip, open_zip_archive, read_zip_entry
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
    state = AppState(config, clock=clock, start_background=False)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        assert c.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE}).status_code == 201
        state.services().indexer.run_until_idle()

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


def test_extract_single_zip_entry(api: tuple[TestClient, AppState, int], library: Path) -> None:
    client, _, zip_id = api

    res = client.post(f"/api/zip/{zip_id}/extract-entry", json={"entry": "sub/photo2.png"})
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "photo2.png"
    extracted = library / "photo2.png"
    assert extracted.is_file()
    assert extracted.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    bad = client.post(f"/api/zip/{zip_id}/extract-entry", json={"entry": "../escaped.txt"})
    assert bad.status_code == 400


def test_extract_zip_archive(api: tuple[TestClient, AppState, int], library: Path) -> None:
    client, _, zip_id = api

    # Extract media only
    res = client.post(f"/api/zip/{zip_id}/extract", json={"media_only": True}).json()
    assert res["extracted_files"] == 2  # Only 2 images, readme.txt skipped
    assert res["folder_name"] == "bundle"

    # Verify extracted files exist on disk
    assert (library / "bundle" / "photo1.png").is_file()
    assert (library / "bundle" / "sub" / "photo2.png").is_file()
    assert not (library / "bundle" / "readme.txt").exists()
