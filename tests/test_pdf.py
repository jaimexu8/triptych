from __future__ import annotations

import io
from collections.abc import Generator
from pathlib import Path

import pillow_heif
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import FakeClock, index_all
from test_api import setup_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.library import actions, pdf_pages
from triptych.media import pdf
from triptych.session import AppState

OCTET = {"Content-Type": "application/octet-stream"}


def make_pdf(sizes: list[tuple[int, int]]) -> bytes:
    pages = [Image.new("RGB", size, (40 * i, 90, 160)) for i, size in enumerate(sizes)]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    return out.getvalue()


@pytest.fixture
def client(config: Config, state: AppState, library: Path) -> Generator[TestClient]:
    (library / "Paris" / "guide.pdf").write_bytes(make_pdf([(600, 800), (800, 600), (600, 800)]))
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        setup_library(c, library)
        index_all(state)
        yield c


def _folder(client: TestClient, name: str) -> int:
    root = client.get("/api/browse", params={"view": "sources"}).json()["items"][0]["id"]
    items = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == name)


def _media(client: TestClient, folder_id: int) -> dict[str, dict[str, object]]:
    items = client.get("/api/browse", params={"view": "folder", "folder_id": folder_id}).json()["items"]
    return {str(i["name"]): i for i in items if i["kind"] == "media"}


def test_a_pdf_is_indexed_with_a_thumbnail_and_every_page_can_be_viewed(client: TestClient) -> None:
    guide = _media(client, _folder(client, "Paris"))["guide.pdf"]
    assert (guide["type"], guide["width"], guide["height"], guide["has_thumb"]) == ("pdf", 600, 800, True)
    info = client.get(f"/api/media/{guide['id']}").json()
    assert info["view"] == "pdf"
    assert info["pages"] == [{"w": 600, "h": 800}, {"w": 800, "h": 600}, {"w": 600, "h": 800}]
    page = client.get(f"/api/media/{guide['id']}/pages/2", params={"width": 900})
    assert page.status_code == 200
    rendered = Image.open(io.BytesIO(page.content))
    assert (rendered.format, rendered.size) == ("JPEG", (960, 720))
    assert client.get(f"/api/media/{guide['id']}/pages/4").status_code == 404


def test_pages_become_a_folder_of_sequentially_named_images(client: TestClient, state: AppState) -> None:
    paris = _folder(client, "Paris")
    guide = _media(client, paris)["guide.pdf"]
    services = state.services()
    first = pdf_pages.pages_to_images(services, int(str(guide["id"])), batch_id="b1")
    second = pdf_pages.pages_to_images(services, int(str(guide["id"])), batch_id="b2")
    index_all(state)
    assert (first["folder_name"], first["pages"]) == ("guide", 3)
    assert second["folder_name"] == "guide copy"
    items = client.get("/api/browse", params={"view": "folder", "folder_id": paris}).json()["items"]
    made = next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == "guide")
    pages = _media(client, made)
    assert sorted(pages) == ["guide 1.png", "guide 2.png", "guide 3.png"]
    assert (pages["guide 2.png"]["width"], pages["guide 2.png"]["height"]) == (1668, 1251)


def test_the_page_job_reports_its_folder(client: TestClient, state: AppState) -> None:
    guide = _media(client, _folder(client, "Paris"))["guide.pdf"]
    job = client.post("/api/pdf/pages-to-images", json={"media_ids": [guide["id"]]})
    assert job.status_code == 202
    assert job.json()["job"]["total"] == 3
    state.services().work.drain()
    status = client.get("/api/status").json()
    assert all(j["kind"] != "pdf_pages" for j in status["active_jobs"])


def test_pages_to_images_with_archive_requires_drive(client: TestClient) -> None:
    guide = _media(client, _folder(client, "Paris"))["guide.pdf"]
    resp = client.post("/api/pdf/pages-to-images", json={"media_ids": [guide["id"]], "archive": True})
    assert resp.status_code == 409


def test_pages_to_images_with_archive_moves_the_pdf_to_archive(config: Config, clock: FakeClock, library: Path) -> None:
    (library / "Paris" / "guide.pdf").write_bytes(make_pdf([(600, 800), (800, 600), (600, 800)]))
    drive = FakeDrive()
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(create_app(config, app_state), base_url="http://127.0.0.1") as c:
        setup_library(c, library)
        index_all(app_state)
        drive_sync = app_state.services().drive_sync
        assert drive_sync is not None
        drive_sync.run_once()
        paris = _folder(c, "Paris")
        guide = _media(c, paris)["guide.pdf"]
        resp = c.post("/api/pdf/pages-to-images", json={"media_ids": [guide["id"]], "archive": True})
        assert resp.status_code == 202
        job_id = resp.json()["job"]["id"]
        assert resp.json()["job"]["total"] == 4
        app_state.services().work.drain()
        index_all(app_state)
        done = c.get(f"/api/jobs/{job_id}").json()
        assert done["status"] == "completed"
        assert done["result"]["archive_failed"] == []
        assert len(done["result"]["converted"]) == 1
        assert not (library / "Paris" / "guide.pdf").exists()
        assert (library / "Paris" / "guide" / "guide 1.png").exists()
        archived = [f for f in drive.list_all() if f.name == "guide.pdf"]
        assert len(archived) == 1
        assert drive.peek(archived[0].parent or "").name == "Archive"


def test_page_names_are_padded_to_sort_in_order() -> None:
    assert pdf_pages.page_name("doc", 7, 120) == "doc 007.png"
    assert pdf.page_count(make_pdf([(10, 10)] * 3)) == 3


def test_an_uploaded_heic_is_stored_as_a_jpeg_and_the_original_is_not_kept(
    client: TestClient, state: AppState, library: Path
) -> None:
    pillow_heif.register_heif_opener()
    exif = Image.Exif()
    exif[0x0112] = 6
    heic = io.BytesIO()
    Image.new("RGB", (300, 200), (200, 10, 10)).save(heic, "HEIF", exif=exif.tobytes())
    paris = _folder(client, "Paris")
    body = client.post(
        f"/api/folders/{paris}/upload", params={"name": "IMG_0001.HEIC"}, content=heic.getvalue(), headers=OCTET
    ).json()
    assert body["name"] == "IMG_0001.jpg"
    assert not (library / "Paris" / "IMG_0001.HEIC").exists()
    stored = Image.open(library / "Paris" / "IMG_0001.jpg")
    assert (stored.format, stored.size, stored.getexif().get(0x0112)) == ("JPEG", (200, 300), 1)
    index_all(state)
    assert client.get(f"/api/media/{body['media_id']}").json()["view"] == "image"


def test_an_upload_that_already_plays_is_stored_unchanged(client: TestClient, state: AppState, library: Path) -> None:
    data = make_pdf([(100, 100)])
    paris = _folder(client, "Paris")
    body = client.post(f"/api/folders/{paris}/upload", params={"name": "a.pdf"}, content=data, headers=OCTET).json()
    assert body["name"] == "a.pdf"
    assert (library / "Paris" / "a.pdf").read_bytes() == data
    assert actions.free_folder_name(state.services(), paris, "a") == "a"
