from __future__ import annotations

import os
import threading
from pathlib import Path

from watchdog.events import DirMovedEvent, FileCreatedEvent, FileMovedEvent, FileOpenedEvent

from conftest import index_all, open_library
from triptych.devtools import fixtures
from triptych.library.indexer import Indexer, PathEvent
from triptych.library.watcher import translate
from triptych.session import AppState


def _rows(state: AppState) -> dict[str, dict[str, object]]:
    conn = state.services().catalog.conn()
    return {r["rel_path"]: dict(r) for r in conn.execute("SELECT * FROM media")}


def test_index_fixture_library(state: AppState, library: Path) -> None:
    open_library(state, library)
    index_all(state)
    rows = _rows(state)
    expected_images = len(fixtures.image_specs())
    assert sum(1 for r in rows.values() if r["type"] == "image" and r["status"] == "ok") == expected_images
    assert "notes.txt" not in rows
    assert rows["Trips/2019.zip"]["type"] == "zip"
    broken = rows["broken.jpg"]
    assert broken["status"] == "error"
    assert "unreadable image" in str(broken["error"])
    beach = rows["Trips/2023/beach_1.jpg"]
    assert (beach["width"], beach["height"]) == (1067, 1600)
    assert beach["camera"] == "SONY ILCE-7M3"
    assert beach["taken_at"] is not None
    assert beach["content_hash"] is not None and len(str(beach["content_hash"])) == 32
    heic = rows["Paris/night.heic"]
    assert (heic["width"], heic["height"]) == (1512, 2016)
    conn = state.services().catalog.conn()
    thumbs = conn.execute("SELECT count(*) FROM asset WHERE kind = 'thumb'").fetchone()[0]
    assert thumbs == expected_images
    folders = {r["rel_path"] for r in conn.execute("SELECT rel_path FROM folder")}
    assert {"", "Trips", "Trips/2023", "Family/Alice", "Paris"} <= folders
    assert ".triptych" not in folders


def test_index_is_resumable(state: AppState, library: Path) -> None:
    open_library(state, library)
    services = state.services()
    indexer = services.indexer
    conn = services.catalog.conn()
    lf_id = next(iter(services.roots))
    indexer.scan(conn, lf_id)
    pending = conn.execute("SELECT count(*) FROM media WHERE status = 'pending'").fetchone()[0]
    assert pending > 0
    state.lock()
    state.unlock("correct horse battery")
    index_all(state)
    conn = state.services().catalog.conn()
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'pending'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'ok'").fetchone()[0] >= pending - 2


def test_unchanged_files_are_not_reprocessed(state: AppState, library: Path) -> None:
    open_library(state, library)
    index_all(state)
    services = state.services()
    conn = services.catalog.conn()
    lf_id = next(iter(services.roots))
    services.indexer.scan(conn, lf_id)
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'pending'").fetchone()[0] == 0
    target = library / "square.png"
    os.utime(target, (1_700_000_000, 1_700_000_000))
    services.indexer.scan(conn, lf_id)
    assert [r[0] for r in conn.execute("SELECT rel_path FROM media WHERE status = 'pending'")] == ["square.png"]


def test_moved_file_keeps_identity_across_rescan(state: AppState, library: Path) -> None:
    open_library(state, library)
    index_all(state)
    before = _rows(state)["Family/Bob/hike.jpg"]["id"]
    (library / "Elsewhere").mkdir()
    (library / "Family/Bob/hike.jpg").rename(library / "Elsewhere/renamed_hike.jpg")
    services = state.services()
    services.indexer.scan(services.catalog.conn(), next(iter(services.roots)))
    index_all(state)
    rows = _rows(state)
    assert "Family/Bob/hike.jpg" not in rows
    assert rows["Elsewhere/renamed_hike.jpg"]["id"] == before
    assert rows["Elsewhere/renamed_hike.jpg"]["status"] == "ok"


def test_watch_events_update_catalog(state: AppState, library: Path) -> None:
    open_library(state, library)
    index_all(state)
    services = state.services()
    indexer: Indexer = services.indexer
    lf_id = next(iter(services.roots))
    original = _rows(state)["Paris/eiffel.png"]["id"]

    (library / "Paris/eiffel.png").rename(library / "Paris/tower.png")
    indexer.post(PathEvent(lf_id, "moved", "Paris/eiffel.png", False, "Paris/tower.png"))
    (library / "Paris").rename(library / "France")
    indexer.post(PathEvent(lf_id, "moved", "Paris", True, "France"))
    fixtures.write_image(library / "France/new_one.jpg", fixtures.ImageSpec("new_one.jpg", (640, 480)), 1)
    indexer.post(PathEvent(lf_id, "created", "France/new_one.jpg", False))
    (library / "square.png").unlink()
    indexer.post(PathEvent(lf_id, "deleted", "square.png", False))
    index_all(state)

    rows = _rows(state)
    assert rows["France/tower.png"]["id"] == original
    assert rows["France/new_one.jpg"]["status"] == "ok"
    assert "square.png" not in rows
    assert not any(k.startswith("Paris/") for k in rows)
    conn = services.catalog.conn()
    france = conn.execute("SELECT id FROM folder WHERE rel_path = 'France'").fetchone()
    assert france is not None
    tower_folder = conn.execute("SELECT folder_id FROM media WHERE rel_path = 'France/tower.png'").fetchone()[0]
    assert tower_folder == france[0]


def test_pending_files_are_processed_while_watch_events_keep_arriving(state: AppState, library: Path) -> None:
    open_library(state, library)
    services = state.services()
    lf_id = next(iter(services.roots))
    services.indexer.scan(services.catalog.conn(), lf_id)
    processed = threading.Event()
    indexer: Indexer

    def keep_events_coming() -> None:
        if not processed.is_set():
            indexer.post(PathEvent(lf_id, "modified", "square.png", False))

    def mark_processed(_media_id: int, _media_type: str) -> None:
        processed.set()

    indexer = Indexer(services.catalog, dict(services.roots), keep_events_coming, mark_processed)
    indexer.post(PathEvent(lf_id, "modified", "square.png", False))
    indexer.start()
    try:
        assert processed.wait(timeout=10)
    finally:
        processed.set()
        indexer.stop()


def test_watcher_translates_and_filters_events(tmp_path: Path) -> None:
    root = tmp_path
    created = translate(1, root, FileCreatedEvent(str(root / "a/b.jpg")))
    assert created == PathEvent(1, "created", "a/b.jpg", False)
    assert translate(1, root, FileCreatedEvent(str(root / ".triptych/tags.db"))) is None
    assert translate(1, root, FileOpenedEvent(str(root / "a/b.jpg"))) is None
    moved = translate(1, root, FileMovedEvent(str(root / "a.jpg"), str(root / "b/a.jpg")))
    assert moved == PathEvent(1, "moved", "a.jpg", False, "b/a.jpg")
    hidden_out = translate(1, root, DirMovedEvent(str(root / "x"), str(root / ".hidden/x")))
    assert hidden_out == PathEvent(1, "deleted", "x", True)
