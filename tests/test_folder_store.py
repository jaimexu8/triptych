from __future__ import annotations

from pathlib import Path

from conftest import FAST_KDF, PASSPHRASE, index_all, open_library
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.drive.fake import FakeDrive
from triptych.library import actions, tags
from triptych.library.folder_store import STORE_DIR
from triptych.session import AppState


def _make_config(data_dir: Path) -> Config:
    return Config(data_dir=data_dir, token="tok", kdf=FAST_KDF, workers=1)


def _create_folder(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    fixtures.write_image(root / "beach.jpg", fixtures.ImageSpec("beach.jpg", (320, 240)), 0)
    fixtures.write_image(root / "mountain.jpg", fixtures.ImageSpec("mountain.jpg", (320, 240)), 1)
    return root


def test_folder_store_readback_with_drive_uids_across_computers(tmp_path: Path) -> None:
    folder = _create_folder(tmp_path / "photos")
    drive = FakeDrive()

    # Computer A: create grouped tags, tag beach.jpg, mark mountain.jpg important, push Drive definitions.
    state_a = AppState(_make_config(tmp_path / "data-a"), start_background=False, drive=drive)
    open_library(state_a, folder)
    index_all(state_a)
    svc_a = state_a.services()
    assert svc_a.drive_sync is not None and svc_a.drive_outbox is not None
    svc_a.drive_sync.run_once()

    conn_a = svc_a.catalog.conn()
    # Create dummy tag first so tag IDs differ from Computer B.
    tags.create_tag(conn_a, "Distractor")
    gid = tags.create_group(conn_a, "Trips", color="#22aa44")
    tid = tags.create_tag(conn_a, "Summer", group_id=gid, color="#ffaa00", pinned_slot=2)
    beach_a = conn_a.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    mountain_a = conn_a.execute("SELECT id FROM media WHERE name = 'mountain.jpg'").fetchone()["id"]
    actions.change_tags(svc_a, [beach_a], tid, "assign")
    actions.set_importance(svc_a, "media", [mountain_a], True)
    svc_a.drive_outbox.flush()

    # Rename the tag on Drive side (published via appdata) to confirm UID matching survives renames.
    tags.update_tag(conn_a, tid, name="Summer 2026")
    svc_a.drive_outbox.flush()
    state_a.lock()

    # Computer B: fresh catalog with Drive connected first, then attach the same local folder.
    state_b = AppState(_make_config(tmp_path / "data-b"), start_background=False, drive=drive)
    state_b.setup(PASSPHRASE)
    svc_b = state_b.services()
    assert svc_b.drive_sync is not None
    svc_b.drive_sync.run_once()
    state_b.add_source(str(folder), PASSPHRASE)
    index_all(state_b)

    conn_b = svc_b.catalog.conn()
    beach_b = conn_b.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    mountain_b = conn_b.execute(
        "SELECT id, important, important_effective FROM media WHERE name = 'mountain.jpg'"
    ).fetchone()
    beach_tags = tags.get_media_tags(conn_b, beach_b)
    assert [t["name"] for t in beach_tags] == ["Summer 2026"]
    assert beach_tags[0]["color"] == "#ffaa00"
    assert mountain_b["important"] == 1
    assert mountain_b["important_effective"] == 1
    state_b.lock()

    # Computer C: scan local folder BEFORE Drive sync runs; Drive sync reconciles tag definition by UID.
    state_c = AppState(_make_config(tmp_path / "data-c"), start_background=False, drive=drive)
    open_library(state_c, folder)
    index_all(state_c)
    svc_c = state_c.services()
    assert svc_c.drive_sync is not None
    svc_c.drive_sync.run_once()
    conn_c = svc_c.catalog.conn()
    beach_c = conn_c.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    assert [t["name"] for t in tags.get_media_tags(conn_c, beach_c)] == ["Summer 2026"]
    state_c.lock()


def test_folder_store_readback_local_only_and_content_hash_fallback(tmp_path: Path) -> None:
    folder = _create_folder(tmp_path / "local-photos")

    state_a = AppState(_make_config(tmp_path / "data-a"), start_background=False)
    open_library(state_a, folder)
    index_all(state_a)
    svc_a = state_a.services()
    conn_a = svc_a.catalog.conn()
    tid = tags.create_tag(conn_a, "PortfolioSentinel", color="#123456")
    beach_id = conn_a.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    actions.change_tags(svc_a, [beach_id], tid, "assign")
    actions.set_importance(svc_a, "media", [beach_id], True)
    state_a.lock()

    # Verify at-rest encryption of .triptych/tags.db (no plaintext tag names or SQLite header).
    for path in (folder / STORE_DIR).rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert b"PortfolioSentinel" not in raw
            assert b"beach.jpg" not in raw
            assert not raw.startswith(b"SQLite format 3")

    # Rename beach.jpg outside Triptych before rebuilding catalog on Computer B.
    (folder / "beach.jpg").rename(folder / "renamed_coast.jpg")

    state_b = AppState(_make_config(tmp_path / "data-b"), start_background=False)
    open_library(state_b, folder)
    index_all(state_b)

    conn_b = state_b.services().catalog.conn()
    renamed = conn_b.execute(
        "SELECT id, important, important_effective FROM media WHERE name = 'renamed_coast.jpg'"
    ).fetchone()
    assert renamed is not None
    restored_tags = tags.get_media_tags(conn_b, int(renamed["id"]))
    assert [t["name"] for t in restored_tags] == ["PortfolioSentinel"]
    assert restored_tags[0]["color"] == "#123456"
    assert renamed["important"] == 1
    assert renamed["important_effective"] == 1
    state_b.lock()


def test_removed_tag_is_not_resurrected_from_folder_store(tmp_path: Path) -> None:
    folder = _create_folder(tmp_path / "untag-photos")

    state_a = AppState(_make_config(tmp_path / "data-a"), start_background=False)
    open_library(state_a, folder)
    index_all(state_a)
    svc_a = state_a.services()
    conn_a = svc_a.catalog.conn()
    tid = tags.create_tag(conn_a, "Temporary")
    beach_id = conn_a.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    actions.change_tags(svc_a, [beach_id], tid, "assign")
    actions.change_tags(svc_a, [beach_id], tid, "remove")
    state_a.lock()

    state_b = AppState(_make_config(tmp_path / "data-b"), start_background=False)
    open_library(state_b, folder)
    index_all(state_b)
    conn_b = state_b.services().catalog.conn()
    beach_b = conn_b.execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()["id"]
    assert tags.get_media_tags(conn_b, beach_b) == []
    state_b.lock()
