from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.fake import FakeDrive
from triptych.library import actions
from triptych.session import AppState, Services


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


def test_warmer_queues_proxy_for_pinned_non_browser_video(
    api: tuple[TestClient, AppState], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state = api
    client.post("/api/drive/sync")
    services = state.services()
    assert services.warmer is not None
    conn = services.catalog.conn()
    conn.execute(
        "INSERT INTO media (source, rel_path, name, name_key, type, "
        "ext, size_bytes, mtime, status, sync_state, drive_file_id) "
        "VALUES ('drive', 'clip.mkv', 'clip.mkv', 'clip.mkv', 'video', "
        "'mkv', 1000, 1, 'ok', 'pinned', 'drive-mkv-1')"
    )
    mkv_id = int(conn.execute("SELECT id FROM media WHERE name = 'clip.mkv'").fetchone()["id"])
    queued: list[tuple[int, str]] = []

    def fake_ensure(media_id: int, kind: str, priority: object = None) -> object:
        queued.append((media_id, kind))

        class _Done:
            def result(self, timeout: float | None = None) -> bool:
                return True

        return _Done()

    def fake_has(media_id: int, kind: str) -> bool:
        return False

    monkeypatch.setattr(services.assets, "ensure", fake_ensure)
    monkeypatch.setattr(services.assets, "has", fake_has)
    assert services.warmer.warm_media(mkv_id) >= 1
    assert (mkv_id, "proxy") in queued
    row = conn.execute("SELECT protected FROM warm_state WHERE media_id = ?", (mkv_id,)).fetchone()
    assert row is not None
    assert row["protected"] == 1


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


def test_assets_evict_protects_pinned_media(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    pinned = drive_media(client, root, "Paris", "eiffel.png")
    other = drive_media(client, root, "square.png")
    pinned_id = int(str(pinned["id"]))
    other_id = int(str(other["id"]))
    services = state.services()
    conn = services.catalog.conn()
    conn.execute("UPDATE media SET sync_state = 'pinned' WHERE id = ?", (pinned_id,))

    client.post("/api/thumbs/request", json={"ids": [pinned_id, other_id]})
    services.work.drain()
    assert services.assets.has(pinned_id, "thumb") is True
    assert services.assets.has(other_id, "thumb") is True

    services.assets.evict(cap_bytes=0)
    assert services.assets.has(pinned_id, "thumb") is True
    assert services.assets.has(other_id, "thumb") is False


def test_every_local_file_gets_its_missing_previews_queued_without_being_important(
    state: AppState, services: Services
) -> None:
    index_all(state)
    conn = services.catalog.conn()
    images = [int(r["id"]) for r in conn.execute("SELECT id FROM media WHERE type = 'image' AND status = 'ok'")]
    assert images
    conn.execute("DELETE FROM asset")
    assert services.warmer is not None
    assert services.warmer.warm_all() >= len(images)
    services.work.drain()
    assert all(services.assets.has(mid, "thumb") for mid in images)


def test_previews_of_drive_files_with_a_local_copy_are_never_evicted(api: tuple[TestClient, AppState]) -> None:
    client, state = api
    root = client.post("/api/drive/sync").json()["root_folder_id"]
    kept = int(str(drive_media(client, root, "Paris", "eiffel.png")["id"]))
    cloud = int(str(drive_media(client, root, "square.png")["id"]))
    services = state.services()
    client.post("/api/thumbs/request", json={"ids": [kept, cloud]})
    services.work.drain()
    services.catalog.conn().execute("UPDATE media SET blob_id = 'local-copy' WHERE id = ?", (kept,))
    services.assets.evict(cap_bytes=0)
    assert services.assets.has(kept, "thumb")
    assert not services.assets.has(cloud, "thumb")


def test_emptying_the_trash_deletes_the_preview_files_right_away(state: AppState, services: Services) -> None:
    index_all(state)
    conn = services.catalog.conn()
    row = conn.execute("SELECT a.media_id, a.blob_id FROM asset a WHERE a.kind = 'thumb' LIMIT 1").fetchone()
    preview = services.thumbs.path_for(str(row["blob_id"]))
    assert preview.is_file()
    actions.trash_items(services, [int(row["media_id"])], [])
    services.indexer.run_until_idle()
    assert preview.is_file()
    state.empty_trash()
    services.indexer.run_until_idle()
    assert conn.execute("SELECT 1 FROM media WHERE id = ?", (row["media_id"],)).fetchone() is None
    assert not preview.is_file()
