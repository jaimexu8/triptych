from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.config import Config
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


def test_warmer_stats_and_warm_all(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    eiffel_id = int(str(eiffel["id"]))

    services = state.services()
    assert services.warmer is not None

    stats_before = services.warmer.stats()
    assert stats_before.important_count == 0

    # Mark eiffel important
    res = client.post("/api/media/important/bulk", json={"media_ids": [eiffel_id], "important": True})
    assert res.status_code == 200

    stats_after = services.warmer.stats()
    assert stats_after.important_count == 1
    assert stats_after.missing_thumbs >= 1

    # Drain work queue to process the warmed thumbnail
    services.work.drain()

    # Re-warm to update warm_state
    services.warmer.warm_all()
    conn = services.catalog.conn()
    row = conn.execute("SELECT * FROM warm_state WHERE media_id = ?", (eiffel_id,)).fetchone()
    assert row is not None
    assert row["protected"] == 1
    assert row["thumb_ready"] == 1

    # Unmark importance
    client.post("/api/media/important/bulk", json={"media_ids": [eiffel_id], "important": False})
    services.warmer.warm_all()

    row_after = conn.execute("SELECT protected FROM warm_state WHERE media_id = ?", (eiffel_id,)).fetchone()
    assert row_after["protected"] == 0


def test_assets_evict_protects_important_media(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    square = drive_media(client, root, "square.png")
    eiffel_id = int(str(eiffel["id"]))
    square_id = int(str(square["id"]))

    # Mark eiffel as important, leave square normal
    res = client.post("/api/media/important/bulk", json={"media_ids": [eiffel_id], "important": True})
    assert res.status_code == 200

    services = state.services()
    client.post("/api/thumbs/request", json={"ids": [eiffel_id, square_id]})
    services.work.drain()

    # Both have thumbs
    assert services.assets.has(eiffel_id, "thumb") is True
    assert services.assets.has(square_id, "thumb") is True

    # Evict with 0 cap
    services.assets.evict(cap_bytes=0)

    # Eiffel's thumb is protected because it's important!
    assert services.assets.has(eiffel_id, "thumb") is True

    # Square's thumb is evicted
    assert services.assets.has(square_id, "thumb") is False
