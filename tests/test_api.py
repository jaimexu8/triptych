from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, index_all
from triptych.api.app import COOKIE, create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.session import AppState


@pytest.fixture
def client(config: Config, state: AppState) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        yield c


def enter(client: TestClient) -> None:
    response = client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False)
    assert response.status_code == 303
    assert COOKIE in response.cookies


def setup_library(client: TestClient, state: AppState, library: Path) -> int:
    drive = FakeDrive()
    drive.seed(library)
    state.set_drive(drive)
    enter(client)
    assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
    synced = client.post("/api/drive/sync")
    assert synced.status_code == 200, synced.text
    return int(synced.json()["root_folder_id"])


def test_everything_needs_the_session_token(client: TestClient) -> None:
    assert client.get("/api/session").status_code == 403
    assert client.get("/api/enter", params={"t": "wrong"}).status_code == 403
    enter(client)
    assert client.get("/api/session").json()["state"] == "setup"


def test_locked_server_answers_only_session_endpoints(client: TestClient, state: AppState) -> None:
    enter(client)
    assert client.post("/api/setup", json={"passphrase": "short"}).status_code == 400
    assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
    assert client.post("/api/lock").status_code == 204
    for path in ("/api/browse", "/api/settings", "/api/status", "/api/tags"):
        assert client.get(path).status_code == 423, path
    assert client.post("/api/unlock", json={"passphrase": "wrong one"}).status_code == 401
    assert client.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    assert client.get("/api/session").json()["state"] == "unlocked"
    assert client.get("/api/session").json()["opening"] is None


def test_browse_media_and_thumbs(client: TestClient, state: AppState, library: Path) -> None:
    root_id = setup_library(client, state, library)
    index_all(state)
    folder = client.get("/api/browse", params={"view": "folder", "folder_id": root_id, "sort": "name"}).json()
    kinds = [i["kind"] for i in folder["items"]]
    assert kinds.index("media") == folder["folders"]
    media = next(i for i in folder["items"] if i["kind"] == "media" and i["name"] != "broken.jpg")
    assert client.post("/api/thumbs/request", json={"ids": [media["id"]]}).status_code == 204
    state.services().work.drain()
    thumb = client.get(f"/api/media/{media['id']}/thumb")
    assert thumb.status_code == 200
    assert thumb.headers["cache-control"] == "no-store"
    assert thumb.content[:3] == b"\xff\xd8\xff"
    info = client.get(f"/api/media/{media['id']}").json()
    assert info["name"] == media["name"]
    file = client.get(f"/api/media/{media['id']}/file", headers={"Range": "bytes=0-9"})
    assert file.status_code == 206
    assert len(file.content) == 10
    all_files = client.get("/api/browse", params={"view": "all", "sort": "size", "desc": True, "limit": 5}).json()
    sizes = [i["size_bytes"] for i in all_files["items"]]
    assert sizes == sorted(sizes, reverse=True)
    summary = client.post(
        "/api/selection/summary", json={"view": {"view": "all"}, "all": True, "keys": [all_files["items"][0]["key"]]}
    ).json()
    assert summary["count"] == all_files["total"] - 1
    preview = client.get(f"/api/folders/{root_id}/preview").json()
    assert len(preview["samples"]) >= 8
    assert preview["more"] > 0


def test_opened_media_appear_in_recent(client: TestClient, state: AppState, library: Path) -> None:
    setup_library(client, state, library)
    index_all(state)
    first = client.get("/api/browse", params={"view": "all", "limit": 2}).json()["items"]
    for item in first:
        assert client.post(f"/api/media/{item['id']}/opened").status_code == 204
    recent = client.get("/api/browse", params={"view": "recent"}).json()
    assert {i["id"] for i in recent["items"]} == {i["id"] for i in first}


def test_settings_are_validated_and_persist(client: TestClient, state: AppState) -> None:
    enter(client)
    client.post("/api/setup", json={"passphrase": PASSPHRASE})
    assert client.get("/api/settings").json()["auto_lock_minutes"] == 5
    assert client.put("/api/settings", json={"auto_lock_minutes": "soon"}).status_code == 400
    assert client.put("/api/settings", json={"nope": 1}).status_code == 400
    assert client.put("/api/settings", json={"auto_lock_minutes": 0}).status_code == 400
    assert client.put("/api/settings", json={"hotkeys": {"trash": 5}}).status_code == 400
    assert client.put("/api/settings", json={"recent_move_targets": [1, "x"]}).status_code == 400
    assert client.put("/api/settings", json={"hotkeys": {"trash": "X"}}).status_code == 200
    assert client.put("/api/settings", json={"auto_lock_minutes": 9, "sort_field": "taken"}).status_code == 200
    state.lock()
    state.unlock(PASSPHRASE)
    saved = client.get("/api/settings").json()
    assert (saved["auto_lock_minutes"], saved["sort_field"]) == (9, "taken")
