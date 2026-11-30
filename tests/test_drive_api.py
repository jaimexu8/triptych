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


def test_drive_status_and_first_sync(api: tuple[TestClient, AppState]) -> None:
    client, _ = api
    before = client.get("/api/drive").json()
    assert before["connected"] is True
    assert before["indexed"] is False
    after = client.post("/api/drive/sync").json()
    assert after["indexed"] is True
    assert after["account"] == "fake@example.com"
    assert after["root_folder_id"] is not None
    assert after["last_error"] is None


def test_drive_folders_browse_flat_and_thumbnails(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    top = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()
    names = [i["name"] for i in top["items"]]
    assert {"Family", "Paris", "Trips", "square.png"} <= set(names)
    square = next(i for i in top["items"] if i["name"] == "square.png")
    assert square["location"] == "cloud"
    assert square["has_thumb"] is False

    flat = client.get("/api/browse", params={"view": "folder", "folder_id": root, "flat": True}).json()
    assert flat["total"] == flat["media"] > len([i for i in top["items"] if i["kind"] == "media"])
    everything = client.get("/api/browse", params={"view": "all", "search": "beach_12"}).json()
    assert [i["name"] for i in everything["items"]] == ["beach_12.jpg"]

    client.post("/api/thumbs/request", json={"ids": [square["id"]]})
    state.services().work.drain()
    thumb = client.get(f"/api/media/{square['id']}/thumb")
    assert thumb.status_code == 200
    assert thumb.content[:3] == b"\xff\xd8\xff"


def test_drive_folder_importance_covers_its_files(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    top = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()
    trips = next(i["id"] for i in top["items"] if i["name"] == "Trips")
    client.post("/api/folders/important", json={"folder_ids": [trips], "important": True})
    row = (
        state.services()
        .catalog.conn()
        .execute("SELECT important_effective FROM media WHERE source = 'drive' AND rel_path = 'Trips/2023/beach_1.jpg'")
        .fetchone()
    )
    assert row[0] == 1
