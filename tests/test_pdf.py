from __future__ import annotations

import io
from collections.abc import Generator
from pathlib import Path

import pillow_heif
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock, index_all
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
def drive(library: Path) -> FakeDrive:
    (library / "Paris" / "guide.pdf").write_bytes(make_pdf([(600, 800), (800, 600), (600, 800)]))
    fake = FakeDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def state(config: Config, clock: FakeClock, drive: FakeDrive) -> Generator[AppState]:
    st = AppState(config, clock=clock, start_background=False, drive=drive)
    yield st
    st.lock()


@pytest.fixture
def client(config: Config, state: AppState) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(state)
        yield c


def _folder(client: TestClient, name: str) -> int:
    root = client.get("/api/drive").json()["root_folder_id"]
    items = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == name)


def _media(client: TestClient, folder_id: int) -> dict[str, dict[str, object]]:
    items = client.get("/api/browse", params={"view": "folder", "folder_id": folder_id}).json()["items"]
    return {str(i["name"]): i for i in items if i["kind"] == "media"}


def test_a_pdf_is_indexed_with_a_thumbnail_and_every_page_can_be_viewed(client: TestClient, state: AppState) -> None:
    guide = _media(client, _folder(client, "Paris"))["guide.pdf"]
    assert client.post("/api/thumbs/request", json={"ids": [guide["id"]]}).status_code == 204
    state.services().work.drain()
    assert client.get(f"/api/media/{guide['id']}/thumb").status_code == 200
    guide = _media(client, _folder(client, "Paris"))["guide.pdf"]
    assert (guide["type"], guide["has_thumb"]) == ("pdf", True)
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


def test_pages_to_images_with_archive_requires_drive(config: Config, clock: FakeClock) -> None:
    st = AppState(config, clock=clock, start_background=False)
    try:
        with TestClient(create_app(config, st), base_url="http://127.0.0.1") as c:
            assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
            assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
            resp = c.post("/api/pdf/pages-to-images", json={"media_ids": [1], "archive": True})
            assert resp.status_code == 409
    finally:
        st.lock()


def test_pages_to_images_with_archive_moves_the_pdf_to_archive(
    client: TestClient, state: AppState, drive: FakeDrive
) -> None:
    paris = _folder(client, "Paris")
    guide = _media(client, paris)["guide.pdf"]
    resp = client.post("/api/pdf/pages-to-images", json={"media_ids": [guide["id"]], "archive": True})
    assert resp.status_code == 202
    job_id = resp.json()["job"]["id"]
    assert resp.json()["job"]["total"] == 4
    state.services().work.drain()
    index_all(state)
    done = client.get(f"/api/jobs/{job_id}").json()
    assert done["status"] == "completed"
    assert done["result"]["archive_failed"] == []
    assert len(done["result"]["converted"]) == 1
    assert "guide.pdf" not in _media(client, paris)
    items = client.get("/api/browse", params={"view": "folder", "folder_id": paris}).json()["items"]
    made = next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == "guide")
    assert "guide 1.png" in _media(client, made)
    archived = [f for f in drive.list_all() if f.name == "guide.pdf"]
    assert len(archived) == 1
    assert drive.peek(archived[0].parent or "").name == "Archive"


def test_page_names_are_padded_to_sort_in_order() -> None:
    assert pdf_pages.page_name("doc", 7, 120) == "doc 007.png"
    assert pdf.page_count(make_pdf([(10, 10)] * 3)) == 3


def test_an_uploaded_heic_is_stored_as_a_jpeg_and_the_original_is_not_kept(client: TestClient, state: AppState) -> None:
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
    assert "IMG_0001.HEIC" not in _media(client, paris)
    stored = Image.open(io.BytesIO(client.get(f"/api/media/{body['media_id']}/file").content))
    assert (stored.format, stored.size, stored.getexif().get(0x0112)) == ("JPEG", (200, 300), 1)
    index_all(state)
    assert client.get(f"/api/media/{body['media_id']}").json()["view"] == "image"


def test_uploading_the_same_heic_again_is_caught_after_conversion(client: TestClient) -> None:
    pillow_heif.register_heif_opener()
    heic = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 200, 10)).save(heic, "HEIF")
    paris = _folder(client, "Paris")
    url = f"/api/folders/{paris}/upload"
    first = client.post(url, params={"name": "IMG_0002.HEIC"}, content=heic.getvalue(), headers=OCTET)
    assert first.status_code == 200, first.text

    again = client.post(url, params={"name": "IMG_0002.HEIC"}, content=heic.getvalue(), headers=OCTET)

    assert again.status_code == 409, again.text
    assert [cp["name"] for cp in again.json()["copies"]] == ["IMG_0002.jpg"]


def test_an_upload_that_already_plays_is_stored_unchanged(client: TestClient, state: AppState) -> None:
    data = make_pdf([(100, 100)])
    paris = _folder(client, "Paris")
    body = client.post(f"/api/folders/{paris}/upload", params={"name": "a.pdf"}, content=data, headers=OCTET).json()
    assert body["name"] == "a.pdf"
    assert client.get(f"/api/media/{body['media_id']}/file").content == data
    assert actions.free_folder_name(state.services(), paris, "a") == "a"
