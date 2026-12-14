from __future__ import annotations

import io
import zipfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from test_drive_api import drive_media
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.library.downloads import TICKET_TTL_S, ZIP_NAME
from triptych.session import AppState


@pytest.fixture
def client(config: Config, clock: FakeClock, library: Path) -> Generator[TestClient]:
    fake = FakeDrive()
    fake.seed(library)
    st = AppState(config, clock=clock, start_background=False, drive=fake)
    with TestClient(create_app(config, st), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(st)
        yield c
    st.lock()


def _folder(client: TestClient, name: str) -> int:
    root = client.get("/api/drive").json()["root_folder_id"]
    items = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == name)


def _media(client: TestClient, folder_id: int, name: str) -> int:
    items = client.get("/api/browse", params={"view": "folder", "folder_id": folder_id}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "media" and i["name"] == name)


def _download(client: TestClient, media_ids: list[int], folder_ids: list[int]) -> tuple[dict[str, object], bytes, str]:
    started = client.post("/api/downloads", json={"media_ids": media_ids, "folder_ids": folder_ids})
    assert started.status_code == 200, started.text
    body = started.json()
    fetched = client.get(str(body["url"]))
    assert fetched.status_code == 200, fetched.text
    return body, fetched.content, fetched.headers["content-disposition"]


def test_one_file_downloads_as_itself(client: TestClient, library: Path) -> None:
    eiffel = _media(client, _folder(client, "Paris"), "eiffel.png")

    body, content, disposition = _download(client, [eiffel], [])

    assert (body["name"], body["count"]) == ("eiffel.png", 1)
    assert content == (library / "Paris" / "eiffel.png").read_bytes()
    assert disposition.startswith('attachment; filename="eiffel.png"')


def test_several_files_and_folders_download_as_one_zip(client: TestClient, library: Path) -> None:
    paris = _folder(client, "Paris")
    family = _folder(client, "Family")
    eiffel = _media(client, paris, "eiffel.png")
    louvre = _media(client, paris, "louvre.webp")

    body, content, disposition = _download(client, [eiffel, louvre], [family])

    assert body["name"] == ZIP_NAME
    assert "attachment" in disposition
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        assert zf.testzip() is None
        assert sorted(zf.namelist()) == [
            "Family/Alice/birthday.jpg",
            "Family/Alice/garden.jpg",
            "Family/Bob/graduation.png",
            "Family/Bob/hike.jpg",
            "eiffel.png",
            "louvre.webp",
        ]
        assert zf.read("Family/Bob/hike.jpg") == (library / "Family" / "Bob" / "hike.jpg").read_bytes()
        assert zf.read("eiffel.png") == (library / "Paris" / "eiffel.png").read_bytes()
    assert body["count"] == 6


def test_one_folder_is_named_after_itself_and_files_inside_it_are_not_repeated(client: TestClient) -> None:
    paris = _folder(client, "Paris")
    eiffel = _media(client, paris, "eiffel.png")

    body, content, _ = _download(client, [eiffel], [paris])

    assert body["name"] == "Paris.zip"
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        assert sorted(zf.namelist()) == ["Paris/cafe.gif", "Paris/eiffel.png", "Paris/louvre.webp", "Paris/night.heic"]


def test_download_links_work_once_and_expire(client: TestClient, clock: FakeClock) -> None:
    eiffel = _media(client, _folder(client, "Paris"), "eiffel.png")
    first = client.post("/api/downloads", json={"media_ids": [eiffel]}).json()
    assert client.get(str(first["url"])).status_code == 200
    assert client.get(str(first["url"])).status_code == 404

    second = client.post("/api/downloads", json={"media_ids": [eiffel]}).json()
    clock.advance(TICKET_TTL_S + 1)
    assert client.get(str(second["url"])).status_code == 404


def test_empty_or_unknown_selections_are_refused(client: TestClient) -> None:
    assert client.post("/api/downloads", json={"media_ids": [999_999]}).status_code == 400
    assert client.post("/api/downloads", json={"folder_ids": [999_999]}).status_code == 404


def test_drive_files_download_through_the_reader(config: Config, clock: FakeClock, library: Path) -> None:
    drive = FakeDrive(page_size=7)
    drive.seed(library)
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": "correct horse battery"}).status_code == 204
        root = int(c.post("/api/drive/sync").json()["root_folder_id"])
        eiffel = drive_media(c, root, "Paris", "eiffel.png")
        square = drive_media(c, root, "square.png")

        _, content, _ = _download(c, [int(str(eiffel["id"])), int(str(square["id"]))], [])

        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            assert zf.read("eiffel.png") == (library / "Paris" / "eiffel.png").read_bytes()
            assert zf.read("square.png") == (library / "square.png").read_bytes()
    state.lock()
