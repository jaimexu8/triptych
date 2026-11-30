from __future__ import annotations

import os
import shutil
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import FAST_KDF, PASSPHRASE, FakeClock, index_all
from triptych import contained
from triptych.api.app import COOKIE, create_app
from triptych.catalog.db import transaction
from triptych.config import Config
from triptych.jobs import Priority
from triptych.library.assets import NotGeneratedError
from triptych.session import AppState


@pytest.fixture
def client(config: Config, state: AppState) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        yield c


def setup_library(client: TestClient, library: Path) -> None:
    enter(client)
    assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
    added = client.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE})
    assert added.status_code == 201, added.text


def enter(client: TestClient) -> None:
    response = client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False)
    assert response.status_code == 303
    assert COOKIE in response.cookies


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
    for path in ("/api/browse", "/api/settings", "/api/status", "/api/sources"):
        assert client.get(path).status_code == 423, path
    assert client.post("/api/unlock", json={"passphrase": "wrong one"}).status_code == 401
    assert client.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    assert client.get("/api/session").json()["state"] == "unlocked"


def test_browse_media_and_thumbs(client: TestClient, state: AppState, library: Path) -> None:
    setup_library(client, library)
    index_all(state)
    sources = client.get("/api/browse", params={"view": "sources"}).json()
    assert sources["total"] == 1
    root_id = sources["items"][0]["id"]
    folder = client.get("/api/browse", params={"view": "folder", "folder_id": root_id, "sort": "name"}).json()
    kinds = [i["kind"] for i in folder["items"]]
    assert kinds.index("media") == folder["folders"]
    media = next(i for i in folder["items"] if i["kind"] == "media" and i["has_thumb"])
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
    errors = client.get("/api/errors").json()["errors"]
    assert [e["path"].rsplit("/", 1)[-1] for e in errors] == ["broken.jpg"]
    preview = client.get(f"/api/folders/{root_id}/preview").json()
    assert len(preview["samples"]) == 9
    assert preview["more"] > 0


def test_opened_media_appear_in_recent(client: TestClient, state: AppState, library: Path) -> None:
    setup_library(client, library)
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


def test_sources_are_added_and_removed_live(
    client: TestClient, state: AppState, library: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    setup_library(client, library)
    extra = tmp_path_factory.mktemp("extra")
    bad = client.post("/api/sources", json={"path": "relative/path", "passphrase": PASSPHRASE})
    assert bad.status_code == 400
    wrong = client.post("/api/sources", json={"path": str(extra), "passphrase": "nope nope"})
    assert wrong.status_code == 403
    overlap = client.post("/api/sources", json={"path": str(library / "Paris"), "passphrase": PASSPHRASE})
    assert overlap.status_code == 409
    added = client.post("/api/sources", json={"path": str(extra), "passphrase": PASSPHRASE})
    assert added.status_code == 201
    assert state.state == "unlocked"
    state.lock()
    state.unlock(PASSPHRASE)
    sources = client.get("/api/sources").json()["sources"]
    assert sorted(s["path"] for s in sources) == sorted([str(library), str(extra)])
    assert client.delete(f"/api/sources/{added.json()['id']}").status_code == 204
    assert len(client.get("/api/sources").json()["sources"]) == 1


def test_folder_outside_mount_root_is_rejected_with_a_clear_error(tmp_path: Path, library: Path) -> None:
    config = Config(
        data_dir=tmp_path / "mounted-data",
        token="test-token",
        kdf=FAST_KDF,
        mounts=((str(library), str(library)),),
    )
    st = AppState(config, start_background=False)
    with TestClient(create_app(config, st), base_url="http://127.0.0.1") as c:
        enter(c)
        c.post("/api/setup", json={"passphrase": PASSPHRASE})
        response = c.post("/api/sources", json={"path": "/elsewhere/photos", "passphrase": PASSPHRASE})
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert str(library) in detail
        assert "./triptych add" in detail
        inside = c.post("/api/sources", json={"path": str(library / "Paris"), "passphrase": PASSPHRASE})
        assert inside.status_code == 201
    st.lock()


def test_symlinked_media_is_refused(client: TestClient, state: AppState, library: Path, tmp_path: Path) -> None:
    setup_library(client, library)
    index_all(state)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.png"
    secret.write_bytes((library / "square.png").read_bytes())
    items = client.get("/api/browse", params={"view": "all", "limit": 100}).json()["items"]
    by_name = {i["name"]: i["id"] for i in items}
    square, eiffel = by_name["square.png"], by_name["eiffel.png"]
    assert client.get(f"/api/media/{square}/file").status_code == 200

    (library / "square.png").unlink()
    (library / "square.png").symlink_to(secret)
    assert client.get(f"/api/media/{square}/file").status_code == 403

    shutil.copytree(library / "Paris", outside / "Paris")
    shutil.rmtree(library / "Paris")
    (library / "Paris").symlink_to(outside / "Paris", target_is_directory=True)
    assert client.get(f"/api/media/{eiffel}/file").status_code == 403

    services = state.services()
    with transaction(services.catalog.conn()) as conn:
        conn.execute("DELETE FROM asset WHERE media_id IN (?, ?)", (square, eiffel))
    futures = [services.assets.ensure(m, "thumb", Priority.INTERACTIVE) for m in (square, eiffel)]
    services.work.drain()
    for future in futures:
        assert isinstance(future.exception(), NotGeneratedError)

    services.indexer.scan(services.catalog.conn(), next(iter(services.roots)))
    index_all(state)
    remaining = {r[0] for r in services.catalog.conn().execute("SELECT rel_path FROM media")}
    assert "square.png" not in remaining
    assert not any(r.startswith("Paris/") for r in remaining)


def test_symlink_swapped_in_during_open_is_never_read(
    client: TestClient, state: AppState, library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_library(client, library)
    index_all(state)
    outside = tmp_path / "outside-secret.png"
    outside.write_bytes(b"OUTSIDE-SECRET-BYTES")
    square = next(
        i["id"]
        for i in client.get("/api/browse", params={"view": "all", "limit": 100}).json()["items"]
        if i["name"] == "square.png"
    )
    real_open = os.open
    swapped: list[str] = []

    def racing_open(path: str | os.PathLike[str], flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if dir_fd is not None and os.fspath(path) == "square.png" and not swapped:
            (library / "square.png").unlink()
            (library / "square.png").symlink_to(outside)
            swapped.append("square.png")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(contained.os, "open", racing_open)
    response = client.get(f"/api/media/{square}/file")
    assert swapped == ["square.png"]
    assert response.status_code == 403
    assert b"OUTSIDE-SECRET" not in response.content


def test_source_passphrase_checks_share_the_unlock_throttle(
    client: TestClient, state: AppState, library: Path, tmp_path_factory: pytest.TempPathFactory, clock: FakeClock
) -> None:
    setup_library(client, library)
    extra = tmp_path_factory.mktemp("throttled")
    for _ in range(5):
        wrong = client.post("/api/sources", json={"path": str(extra), "passphrase": "nope nope"})
        assert wrong.status_code == 403
    blocked = client.post("/api/sources", json={"path": str(extra), "passphrase": PASSPHRASE})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After-Ms"]) > 0
    state.lock()
    assert client.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 429
    clock.advance(10)
    assert client.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    assert client.post("/api/sources", json={"path": str(extra), "passphrase": PASSPHRASE}).status_code == 201


def test_sources_can_be_removed_by_path(client: TestClient, state: AppState, library: Path) -> None:
    setup_library(client, library)
    assert client.post("/api/sources/remove", json={"path": "/not/a/source"}).status_code == 404
    assert client.post("/api/sources/remove", json={"path": str(library) + "/"}).status_code == 204
    assert client.get("/api/sources").json()["sources"] == []


def test_source_root_swapped_for_a_symlink_is_refused(
    client: TestClient, state: AppState, library: Path, tmp_path: Path
) -> None:
    setup_library(client, library)
    index_all(state)
    square = next(
        i["id"]
        for i in client.get("/api/browse", params={"view": "all", "limit": 100}).json()["items"]
        if i["name"] == "square.png"
    )
    twin = tmp_path / "twin"
    twin.mkdir()
    (twin / "square.png").write_bytes(b"TWIN-SECRET-BYTES")
    (twin / "planted.jpg").write_bytes((library / "Family" / "Alice" / "garden.jpg").read_bytes())
    library.rename(tmp_path / "library-real")
    library.symlink_to(twin, target_is_directory=True)

    response = client.get(f"/api/media/{square}/file")
    assert response.status_code == 403
    assert b"TWIN-SECRET" not in response.content

    services = state.services()
    with transaction(services.catalog.conn()) as conn:
        conn.execute("DELETE FROM asset WHERE media_id = ?", (square,))
    future = services.assets.ensure(square, "thumb", Priority.INTERACTIVE)
    services.work.drain()
    assert isinstance(future.exception(), NotGeneratedError)

    lf_id = next(iter(services.roots))
    services.indexer.scan(services.catalog.conn(), lf_id)
    index_all(state)
    conn = services.catalog.conn()
    assert conn.execute("SELECT state FROM local_folder WHERE id = ?", (lf_id,)).fetchone()[0] == "unavailable"
    assert conn.execute("SELECT count(*) FROM media WHERE name = 'planted.jpg'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'missing'").fetchone()[0] == 0


def test_symlinked_folders_are_rejected_when_added(client: TestClient, state: AppState, tmp_path: Path) -> None:
    enter(client)
    client.post("/api/setup", json={"passphrase": PASSPHRASE})
    real = tmp_path / "real-photos"
    real.mkdir()
    (tmp_path / "link-photos").symlink_to(real, target_is_directory=True)
    (tmp_path / "linked-parent").symlink_to(tmp_path, target_is_directory=True)
    for path in (tmp_path / "link-photos", tmp_path / "linked-parent" / "real-photos"):
        response = client.post("/api/sources", json={"path": str(path), "passphrase": PASSPHRASE})
        assert response.status_code == 400
        assert "symbolic link" in response.json()["detail"]
    assert client.post("/api/sources", json={"path": str(real), "passphrase": PASSPHRASE}).status_code == 201
