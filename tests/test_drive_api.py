from __future__ import annotations

import io
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock
from test_pdf import make_pdf
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.jobs import Priority
from triptych.library.assets import NotGeneratedError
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
    assert [(i["kind"], i["name"]) for i in everything["items"]] == [("folder", "2023"), ("media", "beach_12.jpg")]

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


def drive_media(client: TestClient, root: int, *path: str) -> dict[str, object]:
    folder = root
    for name in path[:-1]:
        page = client.get("/api/browse", params={"view": "folder", "folder_id": folder}).json()
        folder = next(i["id"] for i in page["items"] if i["name"] == name)
    page = client.get("/api/browse", params={"view": "folder", "folder_id": folder}).json()
    return next(i for i in page["items"] if i["name"] == path[-1])


def test_drive_files_stream_with_ranges(api: tuple[TestClient, AppState], library: Path) -> None:
    client, _ = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    content = (library / "Paris/eiffel.png").read_bytes()

    part = client.get(f"/api/media/{eiffel['id']}/file", headers={"Range": "bytes=10-99"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 10-99/{len(content)}"
    assert part.headers["cache-control"] == "no-store"
    assert part.content == content[10:100]
    whole = client.get(f"/api/media/{eiffel['id']}/file")
    assert whole.status_code == 200
    assert whole.content == content


def test_drive_images_get_display_copies_and_missing_thumbnails(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    eiffel = drive_media(client, root, "Paris", "eiffel.png")
    state.services().assets.ensure(int(str(eiffel["id"])), "display", Priority.INTERACTIVE)
    state.services().work.drain()
    display = client.get(f"/api/media/{eiffel['id']}/display")
    assert display.status_code == 200
    assert display.content[:3] == b"\xff\xd8\xff"

    night = drive_media(client, root, "Paris", "night.heic")
    client.post("/api/thumbs/request", json={"ids": [night["id"]]})
    state.services().work.drain()
    thumb = client.get(f"/api/media/{night['id']}/thumb")
    assert thumb.status_code == 200
    assert thumb.content[:3] == b"\xff\xd8\xff"


def test_drive_files_fail_cleanly_offline(api: tuple[TestClient, AppState], drive: FakeDrive) -> None:
    client, _ = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    square = drive_media(client, root, "square.png")
    drive.offline = True
    assert client.get(f"/api/media/{square['id']}/file").status_code == 503


def test_an_unreadable_drive_image_is_marked_like_a_local_one(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    broken = drive_media(client, root, "broken.jpg")
    future = state.services().assets.ensure(int(str(broken["id"])), "thumb", Priority.INTERACTIVE)
    state.services().work.drain()
    with pytest.raises(NotGeneratedError):
        future.result()
    errors = client.get("/api/errors").json()["errors"]
    assert any(e["path"].endswith("broken.jpg") for e in errors)


def test_drive_trash_list_restore_and_delete_forever(api: tuple[TestClient, AppState], drive: FakeDrive) -> None:
    client, state = api
    srv = state.services()
    assert srv.drive_outbox is not None
    status = client.post("/api/drive/sync").json()
    top = client.get("/api/browse", params={"view": "folder", "folder_id": status["root_folder_id"]}).json()
    square = next(i for i in top["items"] if i["name"] == "square.png")
    assert client.post("/api/actions/trash", json={"media_ids": [square["id"]], "folder_ids": []}).status_code == 200
    srv.drive_outbox.flush()

    listed = client.get("/api/trash/drive").json()
    assert any(i["name"] == "square.png" for i in listed["items"])
    drive_id = next(i["drive_id"] for i in listed["items"] if i["name"] == "square.png")

    bad = client.post("/api/trash/drive/delete", json={"drive_ids": [drive_id], "confirm": "nope"})
    assert bad.status_code == 400

    restored = client.post("/api/trash/drive/restore", json={"drive_ids": [drive_id]})
    assert restored.status_code == 200
    assert restored.json()["restored"] == 1
    assert client.get("/api/trash/drive").json()["items"] == []
    again = client.get("/api/browse", params={"view": "folder", "folder_id": status["root_folder_id"]}).json()
    assert any(i["name"] == "square.png" for i in again["items"])

    square2 = next(i for i in again["items"] if i["name"] == "square.png")
    assert client.post("/api/actions/trash", json={"media_ids": [square2["id"]], "folder_ids": []}).status_code == 200
    srv.drive_outbox.flush()
    drive_id = next(i["drive_id"] for i in client.get("/api/trash/drive").json()["items"] if i["name"] == "square.png")
    deleted = client.post("/api/trash/drive/delete", json={"drive_ids": [drive_id], "confirm": "DELETE"})
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == 1
    assert client.get("/api/trash/drive").json()["items"] == []
    assert drive_id not in {f.id for f in drive.list_all()}


def test_drive_trash_thumbnails_and_file_preview(api: tuple[TestClient, AppState], drive: FakeDrive) -> None:
    client, state = api
    srv = state.services()
    assert srv.drive_outbox is not None
    status = client.post("/api/drive/sync").json()
    top = client.get("/api/browse", params={"view": "folder", "folder_id": status["root_folder_id"]}).json()
    square = next(i for i in top["items"] if i["name"] == "square.png")
    live_id = next(f.id for f in drive.list_all() if f.name == "square.png")

    assert client.get(f"/api/trash/drive/{live_id}/file").status_code == 404

    assert client.post("/api/actions/trash", json={"media_ids": [square["id"]], "folder_ids": []}).status_code == 200
    srv.drive_outbox.flush()

    listed = client.get("/api/trash/drive").json()["items"]
    trashed = next(i for i in listed if i["name"] == "square.png")
    assert trashed["type"] == "image"
    assert trashed["ext"] == "png"
    assert trashed["has_thumb"] is True
    assert trashed["width"] and trashed["height"]

    thumb = client.get(f"/api/trash/drive/{trashed['drive_id']}/thumb")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/")
    assert len(thumb.content) > 0

    preview = client.get(f"/api/trash/drive/{trashed['drive_id']}/file")
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/png"
    assert preview.content.startswith(b"\x89PNG")

    assert client.get("/api/trash/drive/does-not-exist/thumb").status_code == 404
    assert client.get("/api/trash/drive/does-not-exist/file").status_code == 404


def test_archive_endpoint_moves_drive_items_and_reports_the_archive_folder(api: tuple[TestClient, AppState]) -> None:
    client, _ = api
    status = client.post("/api/drive/sync").json()
    assert status["archive_folder_id"] is None
    top = client.get("/api/browse", params={"view": "folder", "folder_id": status["root_folder_id"]}).json()
    square = next(i for i in top["items"] if i["name"] == "square.png")

    res = client.post("/api/actions/archive", json={"media_ids": [square["id"]]})
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 1
    archive = client.get("/api/drive").json()["archive_folder_id"]
    assert archive == body["archive_folder_id"]

    inside = client.get("/api/browse", params={"view": "folder", "folder_id": archive}).json()
    assert [(i["name"], i["defer_load"]) for i in inside["items"]] == [("square.png", True)]
    everything = client.get("/api/browse", params={"view": "all", "search": "square"}).json()
    assert square["id"] not in [i["id"] for i in everything["items"]]


def test_a_drive_pdf_shows_its_thumbnail_and_pages(api: tuple[TestClient, AppState], drive: FakeDrive) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    drive.add_file("guide.pdf", make_pdf([(600, 800), (800, 600)]), ROOT_ID)
    client.post("/api/drive/sync")
    top = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()
    guide = next(i for i in top["items"] if i["name"] == "guide.pdf")
    assert guide["type"] == "pdf"
    client.post("/api/thumbs/request", json={"ids": [guide["id"]]})
    state.services().work.drain()
    assert client.get(f"/api/media/{guide['id']}/thumb").status_code == 200
    info = client.get(f"/api/media/{guide['id']}").json()
    assert (info["view"], info["pages"]) == ("pdf", [{"w": 600, "h": 800}, {"w": 800, "h": 600}])
    page = client.get(f"/api/media/{guide['id']}/pages/2", params={"width": 960})
    assert page.status_code == 200
    assert Image.open(io.BytesIO(page.content)).size == (960, 720)
