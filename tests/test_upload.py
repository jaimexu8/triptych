from __future__ import annotations

import io
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock, index_all
from test_api import setup_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.drive.outbox import PENDING_PREFIX
from triptych.library import actions
from triptych.session import AppState, Services

OCTET = {"Content-Type": "application/octet-stream"}


def _png(width: int = 30, height: int = 20) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def client(config: Config, state: AppState, library: Path) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        setup_library(c, library)
        index_all(state)
        yield c


def _folder(client: TestClient, name: str) -> int:
    root = client.get("/api/browse", params={"view": "sources"}).json()["items"][0]["id"]
    items = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == name)


def _names(client: TestClient, folder_id: int) -> list[str]:
    items = client.get("/api/browse", params={"view": "folder", "folder_id": folder_id}).json()["items"]
    return [i["name"] for i in items if i["kind"] == "media"]


def test_upload_writes_into_the_local_folder_and_indexes_it(client: TestClient, state: AppState, library: Path) -> None:
    paris = _folder(client, "Paris")
    data = _png()

    response = client.post(f"/api/folders/{paris}/upload", params={"name": "new.png"}, content=data, headers=OCTET)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "new.png"
    assert (library / "Paris" / "new.png").read_bytes() == data
    assert "new.png" in _names(client, paris)
    index_all(state)
    info = client.get(f"/api/media/{body['media_id']}").json()
    assert (info["width"], info["height"]) == (30, 20)


def test_upload_never_overwrites_and_can_be_undone(client: TestClient, library: Path) -> None:
    paris = _folder(client, "Paris")
    original = (library / "Paris" / "eiffel.png").read_bytes()
    first = client.post(
        f"/api/folders/{paris}/upload", params={"name": "eiffel.png"}, content=_png(), headers=OCTET
    ).json()
    second = client.post(
        f"/api/folders/{paris}/upload",
        params={"name": "eiffel.png", "batch_id": first["batch_id"]},
        content=_png(),
        headers=OCTET,
    ).json()

    assert [first["name"], second["name"]] == ["eiffel copy.png", "eiffel copy 2.png"]
    assert (library / "Paris" / "eiffel.png").read_bytes() == original

    undone = client.post("/api/actions/undo", json={"batch_id": first["batch_id"]})
    assert undone.status_code == 200, undone.text
    assert not (library / "Paris" / "eiffel copy.png").exists()
    assert not (library / "Paris" / "eiffel copy 2.png").exists()
    assert "eiffel copy.png" not in _names(client, paris)


def test_upload_refuses_non_media_and_unsafe_names(client: TestClient, library: Path) -> None:
    paris = _folder(client, "Paris")
    url = f"/api/folders/{paris}/upload"
    assert client.post(url, params={"name": "notes.txt"}, content=b"hi", headers=OCTET).status_code == 400
    assert client.post(url, params={"name": "../escape.png"}, content=_png(), headers=OCTET).status_code == 400
    assert client.post(url, params={"name": "form.png"}, content=_png()).status_code == 415
    assert not (library / "Paris" / "notes.txt").exists()
    assert not (library.parent / "escape.png").exists()


@pytest.fixture
def drive(library: Path) -> FakeDrive:
    fake = FakeDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def srv(config: Config, clock: FakeClock, drive: FakeDrive, library: Path) -> Generator[Services]:
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    app_state.add_source(str(library), PASSPHRASE)
    services = app_state.services()
    assert services.drive_sync is not None
    services.drive_sync.run_once()
    yield services
    app_state.lock()


def test_upload_to_drive_shows_at_once_and_reaches_drive_in_the_background(srv: Services, drive: FakeDrive) -> None:
    conn = srv.catalog.conn()
    paris = conn.execute("SELECT id FROM folder WHERE source = 'drive' AND rel_path = 'Paris'").fetchone()["id"]
    data = _png(40, 10)

    result = actions.upload_file(srv, int(paris), "drop.png", data, mtime=1_700_000_000_000)

    row = conn.execute("SELECT * FROM media WHERE id = ?", (result["media_id"],)).fetchone()
    assert row["drive_file_id"].startswith(PENDING_PREFIX)
    assert (row["rel_path"], row["width"], row["height"], row["mtime"]) == ("Paris/drop.png", 40, 10, 1_700_000_000_000)
    assert not [f for f in drive.list_all() if f.name == "drop.png"]

    assert srv.drive_outbox is not None and srv.drive_sync is not None
    srv.drive_outbox.flush()
    srv.drive_sync.run_once()

    uploaded = [f for f in drive.list_all() if f.name == "drop.png"]
    assert len(uploaded) == 1
    assert drive.peek(uploaded[0].parent or "").name == "Paris"
    assert drive.download(uploaded[0].id, 0, len(data) - 1) == data
