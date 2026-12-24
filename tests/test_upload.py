from __future__ import annotations

import io
import tracemalloc
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api import routes_actions
from triptych.api.app import create_app
from triptych.catalog.db import Connection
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
def drive(library: Path) -> FakeDrive:
    fake = FakeDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def client(config: Config, clock: FakeClock, drive: FakeDrive) -> Generator[tuple[TestClient, AppState]]:
    st = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(create_app(config, st), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(st)
        yield c, st
    st.lock()


def _folder(client: TestClient, name: str) -> int:
    root = client.get("/api/drive").json()["root_folder_id"]
    items = client.get("/api/browse", params={"view": "folder", "folder_id": root}).json()["items"]
    return next(i["id"] for i in items if i["kind"] == "folder" and i["name"] == name)


def _names(client: TestClient, folder_id: int) -> list[str]:
    items = client.get("/api/browse", params={"view": "folder", "folder_id": folder_id}).json()["items"]
    return [i["name"] for i in items if i["kind"] == "media"]


def test_upload_writes_into_drive_folder_and_indexes_it(client: tuple[TestClient, AppState]) -> None:
    c, state = client
    paris = _folder(c, "Paris")
    data = _png()

    response = c.post(f"/api/folders/{paris}/upload", params={"name": "new.png"}, content=data, headers=OCTET)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "new.png"
    assert "new.png" in _names(c, paris)
    assert c.get(f"/api/media/{body['media_id']}/file").content == data
    index_all(state)
    info = c.get(f"/api/media/{body['media_id']}").json()
    assert (info["width"], info["height"]) == (30, 20)


def test_upload_never_overwrites_and_can_be_undone(client: tuple[TestClient, AppState], library: Path) -> None:
    c, _ = client
    paris = _folder(c, "Paris")
    original = (library / "Paris" / "eiffel.png").read_bytes()
    first = c.post(f"/api/folders/{paris}/upload", params={"name": "eiffel.png"}, content=_png(), headers=OCTET).json()
    second = c.post(
        f"/api/folders/{paris}/upload",
        params={"name": "eiffel.png", "batch_id": first["batch_id"]},
        content=_png(31),
        headers=OCTET,
    ).json()

    assert [first["name"], second["name"]] == ["eiffel copy.png", "eiffel copy 2.png"]
    eiffel_id = next(
        i["id"]
        for i in c.get("/api/browse", params={"view": "folder", "folder_id": paris}).json()["items"]
        if i["name"] == "eiffel.png"
    )
    assert c.get(f"/api/media/{eiffel_id}/file").content == original

    undone = c.post("/api/actions/undo", json={"batch_id": first["batch_id"]})
    assert undone.status_code == 200, undone.text
    assert "eiffel copy.png" not in _names(c, paris)
    assert "eiffel copy 2.png" not in _names(c, paris)


def test_upload_refuses_non_media_and_unsafe_names(client: tuple[TestClient, AppState]) -> None:
    c, _ = client
    paris = _folder(c, "Paris")
    url = f"/api/folders/{paris}/upload"
    assert c.post(url, params={"name": "notes.txt"}, content=b"hi", headers=OCTET).status_code == 400
    assert c.post(url, params={"name": "../escape.png"}, content=_png(), headers=OCTET).status_code == 400
    assert c.post(url, params={"name": "form.png"}, content=_png()).status_code == 415


def test_upload_of_a_file_already_in_the_library_is_refused_with_its_copies(
    client: tuple[TestClient, AppState], library: Path
) -> None:
    c, _ = client
    paris = _folder(c, "Paris")
    url = f"/api/folders/{paris}/upload"
    eiffel = (library / "Paris" / "eiffel.png").read_bytes()

    refused = c.post(url, params={"name": "again.png"}, content=eiffel, headers=OCTET)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "again.png is already in the library"
    assert [(cp["name"], cp["rel_path"]) for cp in refused.json()["copies"]] == [("eiffel.png", "Paris/eiffel.png")]
    assert "again.png" not in _names(c, paris)

    allowed = c.post(url, params={"name": "again.png", "allow_duplicate": True}, content=eiffel, headers=OCTET)
    assert allowed.status_code == 200, allowed.text
    assert "again.png" in _names(c, paris)


def test_a_file_uploaded_earlier_counts_as_a_duplicate_before_drive_reports_its_checksum(
    client: tuple[TestClient, AppState],
) -> None:
    c, _ = client
    paris = _folder(c, "Paris")
    url = f"/api/folders/{paris}/upload"
    data = _png(44, 9)
    first = c.post(url, params={"name": "fresh.png"}, content=data, headers=OCTET)
    assert first.status_code == 200, first.text

    again = c.post(url, params={"name": "fresh.png"}, content=data, headers=OCTET)

    assert again.status_code == 409, again.text
    assert [cp["id"] for cp in again.json()["copies"]] == [first.json()["media_id"]]


@pytest.fixture
def srv(config: Config, clock: FakeClock, drive: FakeDrive) -> Generator[Services]:
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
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


def _paris(srv: Services) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM folder WHERE source = 'drive' AND rel_path = 'Paris'").fetchone()
    return int(row["id"])


def test_a_large_upload_is_stored_without_holding_it_in_memory(srv: Services) -> None:
    piece = bytes(range(256)) * 4096
    tracemalloc.start()
    try:
        result = actions.upload_stream(srv, _paris(srv), "big.zip", (piece for _ in range(96)))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 16 * len(piece)
    row = srv.catalog.conn().execute("SELECT * FROM media WHERE id = ?", (result["media_id"],)).fetchone()
    assert (row["type"], row["size_bytes"]) == ("zip", 96 * len(piece))
    assert row["content_hash"] == actions.drive_md5(piece * 96)
    assert srv.blobs is not None
    assert srv.blobs.read_range(row["blob_id"], 95 * len(piece), len(piece)) == piece


def test_interrupted_and_refused_uploads_leave_nothing_behind(srv: Services) -> None:
    assert srv.blobs is not None
    paris = _paris(srv)
    actions.upload_stream(srv, paris, "kept.zip", (b"same",))
    before = {p for p in srv.blobs.root.rglob("*") if p.is_file()}

    def cut_off() -> Iterator[bytes]:
        yield b"x" * 3_000_000
        raise ConnectionError

    with pytest.raises(ConnectionError):
        actions.upload_stream(srv, paris, "cut.zip", cut_off())
    with pytest.raises(actions.DuplicateUploadError):
        actions.upload_stream(srv, paris, "again.zip", (b"same",), refuse_duplicates=True)
    with pytest.raises(ValueError, match="target folder"):
        actions.upload_stream(srv, 999_999, "lost.zip", (b"other",))

    assert {p for p in srv.blobs.root.rglob("*") if p.is_file()} == before


def test_the_idle_lock_waits_for_an_upload_in_progress(
    client: tuple[TestClient, AppState], clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, state = client
    paris = _folder(c, "Paris")
    original = actions.library_copies
    locked: list[bool] = []

    def after_a_day(conn: Connection, keys: set[tuple[str, int]]) -> list[dict[str, Any]]:
        clock.advance(24 * 3600)
        locked.append(state.check_idle())
        return original(conn, keys)

    monkeypatch.setattr(actions, "library_copies", after_a_day)
    sent = c.post(f"/api/folders/{paris}/upload", params={"name": "slow.png"}, content=_png(), headers=OCTET)

    assert sent.status_code == 200, sent.text
    assert locked == [False]
    assert state.check_idle()


def test_an_upload_is_refused_without_room_and_stops_when_locked(
    client: tuple[TestClient, AppState], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, state = client
    url = f"/api/folders/{_folder(c, 'Paris')}/upload"

    def full(_config: Config) -> tuple[int, int]:
        return 10, 100

    with monkeypatch.context() as patched:
        patched.setattr(routes_actions, "blob_volume", full)
        refused = c.post(url, params={"name": "big.png"}, content=_png(), headers=OCTET)
    assert (refused.status_code, refused.json()["detail"]) == (507, "there isn't enough free space on the server")

    state.services().stopping.set()
    assert c.post(url, params={"name": "late.png"}, content=_png(), headers=OCTET).status_code == 423
    assert not state.services().uploads
