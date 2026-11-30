from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.cache import cache_drive_file, evict_cached_files, get_storage_stats
from triptych.drive.fake import FakeDrive
from triptych.session import AppState


@pytest.fixture
def drive(library: Path) -> FakeDrive:
    fake = FakeDrive(page_size=7)
    fake.seed(library)
    return fake


@pytest.fixture
def api(config: Config, clock: FakeClock, drive: FakeDrive) -> Generator[tuple[TestClient, AppState]]:
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        yield c, state
    state.lock()


def drive_media(client: TestClient, root: int, *path: str) -> dict[str, object]:
    folder = root
    for name in path[:-1]:
        page = client.get("/api/browse", params={"view": "folder", "folder_id": folder}).json()
        folder = next(i["id"] for i in page["items"] if i["name"] == name)
    page = client.get("/api/browse", params={"view": "folder", "folder_id": folder}).json()
    return next(i for i in page["items"] if i["name"] == path[-1])


def test_drive_storage_stats_and_config_endpoints(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]

    stats = client.get("/api/drive/storage").json()
    assert "pinned_bytes" in stats
    assert "cached_bytes" in stats
    assert "cache_limit_bytes" in stats
    assert "warmer" in stats

    updated = client.put(
        "/api/drive/storage",
        json={
            "cache_limit_bytes": 1024 * 1024 * 500,
            "keep_important_offline": True,
            "pinned_folders": [str(root)],
        },
    ).json()
    assert updated["cache_limit_bytes"] == 1024 * 1024 * 500
    assert updated["keep_important_offline"] is True
    assert updated["pinned_folders"] == [str(root)]

    # Media under root should now be pinned
    conn = state.services().catalog.conn()
    pinned_count = conn.execute(
        "SELECT count(*) FROM media WHERE source = 'drive' AND sync_state = 'pinned'"
    ).fetchone()[0]
    assert pinned_count > 0


def test_cache_drive_file_and_stream_from_blob(api: tuple[TestClient, AppState], library: Path) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    mid = int(str(eiffel["id"]))

    services = state.services()
    blob_id = cache_drive_file(services, mid)
    assert blob_id is not None
    assert services.blobs is not None
    assert services.blobs.path_for(blob_id).is_file()

    conn = services.catalog.conn()
    row = conn.execute("SELECT sync_state, blob_id FROM media WHERE id = ?", (mid,)).fetchone()
    assert row["sync_state"] == "cached"
    assert row["blob_id"] == blob_id

    # Now verify reading /media/{id}/file serves from local blob range
    content = (library / "Paris/eiffel.png").read_bytes()
    res = client.get(f"/api/media/{mid}/file", headers={"Range": "bytes=10-29"})
    assert res.status_code == 206
    assert res.content == content[10:30]


def test_evict_cached_files_preserves_important(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    square = drive_media(client, root, "square.png")
    eiffel_id = int(str(eiffel["id"]))
    square_id = int(str(square["id"]))

    # Mark eiffel as important
    res = client.post("/api/media/important/bulk", json={"media_ids": [eiffel_id], "important": True})
    assert res.status_code == 200

    services = state.services()
    cache_drive_file(services, eiffel_id)
    cache_drive_file(services, square_id)

    stats = get_storage_stats(services)
    assert stats["cached_bytes"] > 0

    # Evict with limit 0 bytes
    evicted = evict_cached_files(services, 0)
    assert evicted == 1  # square was evicted

    conn = services.catalog.conn()
    eiffel_row = conn.execute("SELECT sync_state, blob_id FROM media WHERE id = ?", (eiffel_id,)).fetchone()
    square_row = conn.execute("SELECT sync_state, blob_id FROM media WHERE id = ?", (square_id,)).fetchone()

    # eiffel remains cached because it is important!
    assert eiffel_row["sync_state"] == "cached"
    assert eiffel_row["blob_id"] is not None

    # square was evicted back to cloud
    assert square_row["sync_state"] == "cloud"
    assert square_row["blob_id"] is None


def test_free_space_endpoint(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    square = drive_media(client, root, "square.png")
    square_id = int(str(square["id"]))

    services = state.services()
    cache_drive_file(services, square_id)

    res = client.post("/api/drive/free-space").json()
    assert res["freed_files"] >= 1
    assert res["freed_bytes"] > 0

    conn = services.catalog.conn()
    row = conn.execute("SELECT sync_state, blob_id FROM media WHERE id = ?", (square_id,)).fetchone()
    assert row["sync_state"] == "cloud"
    assert row["blob_id"] is None
