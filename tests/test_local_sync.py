from __future__ import annotations

import io
import json
import os
import threading
import tracemalloc
import zipfile
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import FAST_KDF, PASSPHRASE, FakeClock
from triptych import blob_dir
from triptych.api.app import create_app
from triptych.catalog import migrations
from triptych.catalog.db import connect, transaction
from triptych.catalog.migrations import migrate
from triptych.config import Config
from triptych.drive import downloader as downloader_mod
from triptych.drive.client import DriveRateLimitedError
from triptych.drive.downloader import reconcile_missing_blobs
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.drive.scope import SyncScope, apply_scope, estimate, save_scope
from triptych.jobs import Priority
from triptych.library import actions, archives, archiving, exporter, tags
from triptych.library.assets import AssetKind
from triptych.session import AppState, Services
from triptych.vault import SecretKey


def _png(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 16), color=color).save(buf, format="PNG")
    return buf.getvalue()


class CountingDrive(FakeDrive):
    def __init__(self) -> None:
        super().__init__()
        self.limited: set[str] = set()
        self.gate: threading.Event | None = None
        self.entered = threading.Event()

    def downloads(self) -> int:
        return self.calls.count("download")

    def download(self, file_id: str, start: int, end: int) -> bytes:
        if file_id in self.limited:
            self.calls.append("download")
            raise DriveRateLimitedError("slow down")
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        return super().download(file_id, start, end)


@pytest.fixture
def drive(library: Path) -> CountingDrive:
    fake = CountingDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def state(config: Config, clock: FakeClock, drive: CountingDrive) -> Generator[AppState]:
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    srv = app_state.services()
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    yield app_state
    app_state.lock()


@pytest.fixture
def srv(state: AppState) -> Services:
    return state.services()


def media_id(srv: Services, rel: str) -> int:
    row = srv.catalog.conn().execute("SELECT id FROM media WHERE source = 'drive' AND rel_path = ?", (rel,)).fetchone()
    assert row is not None, rel
    return int(row["id"])


def set_scope(srv: Services, scope: SyncScope) -> None:
    conn = srv.catalog.conn()
    with transaction(conn):
        save_scope(conn, scope)
    apply_scope(conn)


def pinned(srv: Services) -> set[str]:
    rows = srv.catalog.conn().execute("SELECT rel_path FROM media WHERE source = 'drive' AND sync_state = 'pinned'")
    return {str(r[0]) for r in rows}


def drive_rel_paths(srv: Services) -> set[str]:
    rows = srv.catalog.conn().execute("SELECT rel_path FROM media WHERE source = 'drive' AND status != 'missing'")
    return {str(r[0]) for r in rows}


def download_all(srv: Services) -> int:
    assert srv.drive_downloader is not None
    return srv.drive_downloader.run_once()


def test_remote_only_is_the_default_and_keeps_nothing_local(srv: Services, drive: CountingDrive) -> None:
    assert pinned(srv) == set()
    assert download_all(srv) == 0
    assert drive.downloads() == 0


def test_favorites_and_tags_combine_and_archive_is_left_out_by_default(srv: Services) -> None:
    conn = srv.catalog.conn()
    favorite = media_id(srv, "square.png")
    tagged = media_id(srv, "Paris/eiffel.png")
    archived = media_id(srv, "Family/Alice/garden.jpg")
    actions.set_importance(srv, "media", [favorite, archived], True)
    keep = tags.create_tag(conn, "keep")
    tags.assign_tags(conn, [tagged], [keep])
    archiving.archive_items(srv, [archived], [])
    assert srv.drive_outbox is not None and srv.drive_sync is not None
    srv.drive_outbox.flush()
    srv.drive_sync.run_once()

    set_scope(srv, SyncScope(mode="selected", favorites=True))
    assert pinned(srv) == {"square.png"}
    set_scope(srv, SyncScope(mode="selected", favorites=True, tag_ids=(keep,)))
    assert pinned(srv) == {"square.png", "Paris/eiffel.png"}
    set_scope(srv, SyncScope(mode="selected", favorites=True, tag_ids=(keep,), include_archive=True))
    assert pinned(srv) == {"square.png", "Paris/eiffel.png", "Archive/garden.jpg"}

    set_scope(srv, SyncScope(mode="everything"))
    assert "Archive/garden.jpg" not in pinned(srv)
    assert pinned(srv) == drive_rel_paths(srv) - {"Archive/garden.jpg"}


def test_estimate_previews_a_scope_without_applying_it(srv: Services) -> None:
    conn = srv.catalog.conn()
    everything = estimate(conn, SyncScope(mode="everything", include_archive=True))
    total = conn.execute("SELECT sum(size_bytes) FROM media WHERE source = 'drive' AND status != 'missing'").fetchone()
    assert everything["total_bytes"] == everything["drive_bytes"] == int(total[0])
    assert everything["remaining_bytes"] == everything["total_bytes"]
    assert everything["local_bytes"] == 0
    assert pinned(srv) == set()
    assert estimate(conn, SyncScope(mode="selected"))["files"] == 0


def test_downloader_fills_blobs_and_reopening_never_fetches_again(
    state: AppState, srv: Services, drive: CountingDrive
) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    wanted = len(pinned(srv))
    assert download_all(srv) == wanted
    first = drive.downloads()
    assert first >= wanted
    conn = srv.catalog.conn()
    assert conn.execute("SELECT count(*) FROM media WHERE sync_state = 'pinned' AND blob_id IS NULL").fetchone()[0] == 0

    state.lock()
    state.unlock(PASSPHRASE)
    srv = state.services()
    assert download_all(srv) == 0
    assert drive.downloads() == first

    mid = media_id(srv, "Paris/eiffel.png")
    client = TestClient(create_app(state.config, state), base_url="http://127.0.0.1")
    client.cookies.set("triptych_session", "test-token")
    body = client.get(f"/api/media/{mid}/file").content
    assert body == drive.download(str(conn_drive_id(srv, mid)), 0, len(body) * 2)
    assert drive.downloads() == first + 1


def conn_drive_id(srv: Services, mid: int) -> str:
    return str(srv.catalog.conn().execute("SELECT drive_file_id FROM media WHERE id = ?", (mid,)).fetchone()[0])


def test_a_file_still_uploading_opens_with_no_drive_traffic(
    state: AppState, srv: Services, drive: CountingDrive
) -> None:
    data = _png((10, 20, 30))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("pack/new.png", data)
    drive.add_file("pack.zip", buf.getvalue(), ROOT_ID)
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    archives.extract_archive(srv, media_id(srv, "pack.zip"))
    staged = media_id(srv, "pack/new.png")
    drive.calls.clear()

    client = TestClient(create_app(state.config, state), base_url="http://127.0.0.1")
    client.cookies.set("triptych_session", "test-token")
    assert client.get(f"/api/media/{staged}/file").content == data
    srv.assets.ensure(staged, "thumb", Priority.INTERACTIVE)
    srv.work.drain()
    assert client.get(f"/api/media/{staged}/thumb").status_code == 200
    assert [c for c in drive.calls if c in ("download", "thumbnail", "get")] == []


def test_a_drive_image_with_a_local_blob_gets_its_thumbnail_locally(srv: Services, drive: CountingDrive) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    drive.calls.clear()
    mid = media_id(srv, "Paris/eiffel.png")
    assert srv.assets.ensure(mid, "thumb", Priority.INTERACTIVE).done() is False
    srv.work.drain()
    assert srv.assets.has(mid, "thumb")
    assert "thumbnail" not in drive.calls
    assert "download" not in drive.calls


@pytest.mark.slow
def test_a_drive_video_with_a_local_blob_gets_its_thumbnail_locally(
    srv: Services, drive: CountingDrive, tmp_path: Path
) -> None:
    from triptych.devtools import fixtures

    path = tmp_path / "clip.mp4"
    fixtures.write_video(path, 1, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"], 0)
    drive.add_file("clip.mp4", path.read_bytes(), ROOT_ID)
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    drive.calls.clear()
    mid = media_id(srv, "clip.mp4")
    row = srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()
    assert row is not None and row["blob_id"] is not None
    assert srv.assets.ensure(mid, "thumb", Priority.INTERACTIVE).done() is False
    srv.work.drain()
    assert srv.assets.has(mid, "thumb")
    assert "thumbnail" not in drive.calls
    assert "download" not in drive.calls


FAKE_FFMPEG = """#!/usr/bin/env python3
import sys, urllib.request
args = sys.argv[1:]
source = args[len(args) - 1 - args[::-1].index("-i") + 1]
stream = urllib.request.urlopen(source) if source.startswith("http") else open(source.removeprefix("file:"), "rb")
with stream:
    while stream.read(1 << 20):
        pass
out = b"\\xff\\xd8\\xff fake frame"
if args[-1] == "pipe:1":
    sys.stdout.buffer.write(out)
else:
    open(args[-1], "wb").write(out)
"""


@pytest.mark.parametrize("kind", ["thumb", "proxy"])
def test_a_large_drive_video_is_rendered_without_holding_it_in_memory(
    srv: Services, drive: CountingDrive, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: AssetKind
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg = bin_dir / "ffmpeg"
    ffmpeg.write_text(FAKE_FFMPEG)
    ffmpeg.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    size = 48 * 1024 * 1024
    drive.add_file("big.mkv", os.urandom(size), ROOT_ID)
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    mid = media_id(srv, "big.mkv")
    tracemalloc.start()
    try:
        srv.assets.ensure(mid, kind, Priority.INTERACTIVE)
        srv.work.drain()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert srv.assets.has(mid, kind)
    assert peak < size // 4


def test_falling_out_of_scope_keeps_the_blob_as_cache_and_drive_untouched(srv: Services, drive: CountingDrive) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    remote_before = {f.id for f in drive.list_all() if not f.trashed}
    set_scope(srv, SyncScope())
    conn = srv.catalog.conn()
    states = {r[0] for r in conn.execute("SELECT DISTINCT sync_state FROM media WHERE source = 'drive'")}
    assert states == {"cached"}
    assert conn.execute("SELECT count(*) FROM media WHERE source = 'drive' AND blob_id IS NULL").fetchone()[0] == 0
    assert {f.id for f in drive.list_all() if not f.trashed} == remote_before


def test_pause_persists_and_resume_continues(state: AppState, srv: Services, drive: CountingDrive) -> None:
    assert srv.drive_downloader is not None
    srv.drive_downloader.set_paused(True)
    set_scope(srv, SyncScope(mode="everything"))
    assert download_all(srv) == 0
    state.lock()
    state.unlock(PASSPHRASE)
    srv = state.services()
    assert srv.drive_downloader is not None
    assert srv.drive_downloader.progress()["paused"] is True
    assert download_all(srv) == 0
    srv.drive_downloader.set_paused(False)
    assert download_all(srv) == len(pinned(srv))


def test_rate_limits_back_off_the_network_lane_and_other_files_still_land(srv: Services, drive: CountingDrive) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    slow = media_id(srv, "square.png")
    drive.limited.add(conn_drive_id(srv, slow))
    before = srv.lanes.network.limit
    done = download_all(srv)
    assert done == len(pinned(srv)) - 1
    assert srv.lanes.network.limit <= max(1, before // 2)
    assert srv.lanes.network.cooling()
    assert srv.drive_downloader is not None
    assert srv.drive_downloader.progress()["remaining_files"] == 1


def test_stopping_mid_download_leaves_no_partial_blob_and_resumes(
    state: AppState, drive: CountingDrive, monkeypatch: pytest.MonkeyPatch
) -> None:
    full_chunk = downloader_mod.DOWNLOAD_CHUNK
    monkeypatch.setattr(downloader_mod, "DOWNLOAD_CHUNK", 8)
    srv = state.services()
    set_scope(srv, SyncScope(mode="everything"))
    downloader = srv.drive_downloader
    assert downloader is not None and srv.blobs is not None
    drive.gate = threading.Event()
    worker = threading.Thread(target=downloader.run_once)
    worker.start()
    assert drive.entered.wait(5)
    downloader.stop()
    drive.gate.set()
    worker.join(10)
    assert not worker.is_alive()
    assert not list(srv.blobs.root.rglob("*.part"))
    conn = srv.catalog.conn()
    assert conn.execute("SELECT count(*) FROM media WHERE blob_id IS NOT NULL").fetchone()[0] == 0
    assert srv.blobs.all_ids() == set()

    drive.gate = None
    monkeypatch.setattr(downloader_mod, "DOWNLOAD_CHUNK", full_chunk)
    state.lock()
    state.unlock(PASSPHRASE)
    srv = state.services()
    assert download_all(srv) == len(pinned(srv))
    conn = srv.catalog.conn()
    assert conn.execute("SELECT count(*) FROM media WHERE sync_state = 'pinned' AND blob_id IS NULL").fetchone()[0] == 0


def test_a_blob_goes_stale_when_drive_content_changes(srv: Services, drive: CountingDrive) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    mid = media_id(srv, "square.png")
    file_id = conn_drive_id(srv, mid)
    old_blob = srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0]
    drive.update(file_id, content=_png((1, 2, 3)))
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    row = srv.catalog.conn().execute("SELECT blob_id, sync_state FROM media WHERE id = ?", (mid,)).fetchone()
    assert row["blob_id"] is None and row["sync_state"] == "pinned"
    assert srv.blobs is not None and not srv.blobs.exists(str(old_blob))
    download_all(srv)
    assert srv.blobs.get(
        str(srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0])
    ) == _png((1, 2, 3))


def test_missing_blob_files_are_forgotten_so_they_download_again(srv: Services) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    mid = media_id(srv, "square.png")
    blob = str(srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0])
    assert srv.blobs is not None
    srv.blobs.delete(blob)
    assert reconcile_missing_blobs(srv.catalog, srv.blobs) == 1
    assert srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0] is None
    assert download_all(srv) == 1


def test_extract_downloads_the_zip_once_then_works_offline(srv: Services, drive: CountingDrive) -> None:
    entries = {f"pack/{i}.png": _png((i, i, i)) for i in range(5)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    drive.add_file("pack.zip", buf.getvalue(), ROOT_ID)
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    zip_id = media_id(srv, "pack.zip")
    drive.calls.clear()

    result = archives.extract_archive(srv, zip_id)

    assert result["extracted_files"] == 5
    assert drive.downloads() == 1
    assert srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (zip_id,)).fetchone()[0]

    drive.offline = True
    again = archives.extract_archive(srv, zip_id)
    assert again["extracted_files"] == 5
    pending = srv.catalog.conn().execute("SELECT count(*) FROM sync_queue WHERE op = 'upload'").fetchone()[0]
    assert pending == 10


def test_export_prepares_missing_drive_media_before_encoding(srv: Services, drive: CountingDrive) -> None:
    ids = [media_id(srv, "square.png"), media_id(srv, "Paris/eiffel.png")]
    project = {"slides": [{"panels": [{"media_id": ids[0]}, {"media_id": ids[1]}, {"media_id": None}]}]}
    seen: list[float] = []
    assert exporter.prepare_media(srv, exporter.project_media_ids(project), on_progress=seen.append) == 2
    assert seen[0] == 0.0 and seen[-1] == 1.0
    rows = (
        srv.catalog.conn()
        .execute(f"SELECT blob_id FROM media WHERE id IN ({','.join('?' for _ in ids)})", ids)
        .fetchall()
    )
    assert all(r[0] for r in rows)
    drive.calls.clear()
    assert exporter.prepare_media(srv, ids) == 0
    assert drive.calls == []


def test_local_sync_api_round_trip(config: Config, clock: FakeClock, drive: CountingDrive) -> None:
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(create_app(config, app_state), base_url="http://127.0.0.1") as client:
        assert client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        client.post("/api/drive/sync")
        current = client.get("/api/drive/local-sync").json()
        assert current["scope"] == {"mode": "remote", "favorites": False, "tag_ids": [], "include_archive": False}
        preview = client.post("/api/drive/local-sync/estimate", json={"mode": "everything"}).json()
        assert preview["files"] > 0
        assert client.get("/api/drive/local-sync").json()["estimate"]["files"] == 0
        updated = client.put("/api/drive/local-sync", json={"mode": "everything", "tag_ids": [999]}).json()
        assert updated["scope"]["tag_ids"] == []
        assert updated["progress"]["remaining_files"] == preview["files"]
        paused = client.post("/api/drive/local-sync/pause", json={"paused": True}).json()
        assert paused["progress"]["paused"] is True
        assert client.get("/api/status").json()["local_sync"]["paused"] is True
        assert client.put("/api/settings", json={"performance": "throughput"}).status_code == 200
        assert app_state.services().lanes.policy == "throughput"
        assert client.put("/api/settings", json={"performance": "fast"}).status_code == 400
    app_state.lock()


def test_migration_turns_a_whole_drive_pin_into_the_everything_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    every = migrations.load_migrations()
    monkeypatch.setattr(migrations, "load_migrations", lambda: every[:18])
    migrate(conn, key, tmp_path / "backups")
    conn.execute("UPDATE drive_state SET pinned_folders = ? WHERE id = 1", (json.dumps(["*", "7"]),))
    monkeypatch.setattr(migrations, "load_migrations", lambda: every)
    migrate(conn, key, tmp_path / "backups")
    row = conn.execute("SELECT sync_mode, sync_include_archive, pinned_folders FROM drive_state").fetchone()
    assert (row[0], row[1], json.loads(row[2])) == ("everything", 1, ["7"])
    conn.close()


@pytest.fixture
def launcher_config(tmp_path: Path) -> Config:
    data = tmp_path / "data"
    data.mkdir()
    (data / "launcher.conf").write_text("mount_root=/home/me/Downloads\nmount_root=/mnt/d\n")
    return Config(
        data_dir=data,
        token="test-token",
        kdf=FAST_KDF,
        launcher=True,
        mounts=(("/home/me/Downloads", "/host/0"), ("/mnt/d", "/host/1")),
        blob_dir_suggestion="/mnt/d/Triptych/vault",
    )


@pytest.fixture
def blob_client(launcher_config: Config, clock: FakeClock) -> Generator[tuple[TestClient, AppState, list[str]]]:
    app_state = AppState(launcher_config, clock=clock, start_background=False)
    exits: list[str] = []
    app = create_app(launcher_config, app_state)
    app.state.request_exit = lambda: exits.append("exit")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert client.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        yield client, app_state, exits
    app_state.lock()


def test_blob_dir_must_sit_under_a_mount_root(blob_client: tuple[TestClient, AppState, list[str]]) -> None:
    client, _, exits = blob_client
    info = client.get("/api/storage/blob-dir").json()
    assert info["default"] is True and info["suggestion"] == "/mnt/d/Triptych/vault" and info["can_change"] is True
    refused = client.put("/api/storage/blob-dir", json={"path": "/mnt/e/vault"})
    assert refused.status_code == 400
    assert "outside the folders" in refused.json()["detail"]
    assert exits == []


def test_choosing_a_blob_dir_rewrites_launcher_conf_and_restarts(
    blob_client: tuple[TestClient, AppState, list[str]], launcher_config: Config
) -> None:
    client, app_state, exits = blob_client
    res = client.put("/api/storage/blob-dir", json={"path": "/mnt/d/Triptych/vault/"})
    assert res.json() == {"path": "/mnt/d/Triptych/vault", "restarting": True}
    assert launcher_config.launcher_conf.read_text().splitlines() == [
        "mount_root=/home/me/Downloads",
        "mount_root=/mnt/d",
        "blob_dir=/mnt/d/Triptych/vault",
    ]
    assert launcher_config.launcher_conf.stat().st_mode & 0o777 == 0o600
    assert launcher_config.restart_flag.exists()
    assert exits == ["exit"]
    assert app_state.state == "locked"


def test_changing_a_blob_dir_that_holds_files_asks_the_launcher_to_move_them(
    blob_client: tuple[TestClient, AppState, list[str]], launcher_config: Config
) -> None:
    client, app_state, exits = blob_client
    conn = app_state.services().catalog.conn()
    conn.execute(
        "INSERT INTO media (source, drive_file_id, rel_path, name, name_key, ext, type, size_bytes, mtime, status, "
        "blob_id) VALUES ('drive', 'x', 'x.png', 'x.png', 'x.png', 'png', 'image', 5, 0, 'ok', ?)",
        ("ab" * 16,),
    )
    assert client.get("/api/storage/blob-dir").json()["can_change"] is True

    res = client.put("/api/storage/blob-dir", json={"path": "/mnt/d/vault"})

    assert res.status_code == 200, res.text
    lines = launcher_config.launcher_conf.read_text().splitlines()
    assert lines[-2:] == ["blob_dir=/mnt/d/vault", "blob_move_from=default"]
    assert exits == ["exit"]


def test_a_second_blob_dir_change_waits_for_the_pending_move(
    blob_client: tuple[TestClient, AppState, list[str]], launcher_config: Config
) -> None:
    client, _, _ = blob_client
    with launcher_config.launcher_conf.open("a") as fh:
        fh.write("blob_dir=/mnt/d/vault\nblob_move_from=default\n")
    info = client.get("/api/storage/blob-dir").json()
    assert info["can_change"] is False and info["pending_move"] == "default"
    assert client.put("/api/storage/blob-dir", json={"path": "/mnt/d/other"}).status_code == 409


def test_blob_dir_needs_the_launcher(config: Config, clock: FakeClock) -> None:
    app_state = AppState(replace(config, mounts=(("/mnt/d", "/host/0"),)), clock=clock, start_background=False)
    with TestClient(create_app(app_state.config, app_state), base_url="http://127.0.0.1") as client:
        client.get("/api/enter", params={"t": "test-token"}, follow_redirects=False)
        client.post("/api/setup", json={"passphrase": PASSPHRASE})
        assert client.get("/api/storage/blob-dir").json()["can_change"] is False
        assert client.put("/api/storage/blob-dir", json={"path": "/mnt/d/vault"}).status_code == 400
    app_state.lock()


def test_a_configured_blob_dir_holds_the_drive_copies(tmp_path: Path, clock: FakeClock, drive: CountingDrive) -> None:
    blobs = tmp_path / "d" / "vault"
    config = Config(data_dir=tmp_path / "data", token="t", kdf=FAST_KDF, blob_dir=blobs)
    app_state = AppState(config, clock=clock, start_background=False, drive=drive)
    app_state.setup(PASSPHRASE)
    srv = app_state.services()
    assert srv.drive_sync is not None
    srv.drive_sync.run_once()
    set_scope(srv, SyncScope(mode="everything"))
    download_all(srv)
    stored = [p for p in blobs.rglob("*") if p.is_file()]
    assert len(stored) == len(pinned(srv))
    assert not (tmp_path / "data" / "vault").exists()
    assert all(b"PNG" not in p.read_bytes()[:64] for p in stored)
    app_state.lock()


def test_downloads_stop_short_of_filling_the_drive(srv: Services, drive: CountingDrive) -> None:
    set_scope(srv, SyncScope(mode="everything"))
    conn = srv.catalog.conn()
    sizes = sorted(int(r[0]) for r in conn.execute("SELECT size_bytes FROM media WHERE sync_state = 'pinned'"))
    assert srv.blobs is not None and srv.drive is not None
    room = sizes[0] + sizes[1]
    guarded = downloader_mod.SyncDownloader(
        srv.catalog,
        srv.drive,
        srv.blobs,
        srv.lanes,
        lambda: None,
        free_space=lambda: downloader_mod.RESERVE_BYTES + room,
    )

    fetched = guarded.run_once()

    assert fetched == 2
    progress = guarded.progress()
    assert progress["remaining_files"] == len(sizes) - 2
    guarded.run_once()
    assert guarded.progress()["low_space"] is True


def test_the_blob_volume_reports_the_drive_behind_the_wsl_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = tmp_path / "probe"
    volumes = {tmp_path / "vault": (775 << 30, 1007 << 30), probe: (16 << 30, 700 << 30)}
    monkeypatch.setattr(blob_dir, "_volume_usage", volumes.get)
    plain = Config(data_dir=tmp_path, token="t", kdf=FAST_KDF)

    assert blob_dir.blob_volume(plain) == (775 << 30, 1007 << 30)
    assert blob_dir.blob_volume(replace(plain, blob_backing=probe)) == (16 << 30, 700 << 30)
    assert blob_dir.blob_volume(replace(plain, blob_backing=tmp_path / "gone")) == (775 << 30, 1007 << 30)
