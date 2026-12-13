from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, index_all, open_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.library import actions, batch_jobs, tags
from triptych.session import AppState


def _make_library(root: Path, count: int) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    sub = root / "dest"
    sub.mkdir(exist_ok=True)
    for i in range(count):
        fixtures.write_image(root / f"img_{i:03d}.jpg", fixtures.ImageSpec(f"img_{i:03d}.jpg", (32, 24)), i)
    return root


def test_background_bulk_tag_progress_and_single_step_undo(config: Config, tmp_path: Path) -> None:
    folder = _make_library(tmp_path / "lib", 6)
    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    srv = st.services()
    conn = srv.catalog.conn()
    mids = [int(r["id"]) for r in conn.execute("SELECT id FROM media ORDER BY id").fetchall()]
    tid = tags.create_tag(conn, "BatchTag")

    app = create_app(config, st)
    client = TestClient(app, cookies={"triptych_session": config.token})

    # Explicit background=True queues the job on services.work (which has 0 workers here, so it starts queued).
    resp = client.post("/api/tags/bulk", json={"media_ids": mids, "tag_id": tid, "background": True})
    assert resp.status_code == 202
    body = resp.json()
    assert body["queued"] is True
    assert body["action"] == "assigned"
    job = body["job"]
    assert job["status"] == "queued"
    assert job["total"] == len(mids)
    assert job["done"] == 0

    # Active job is visible in /api/status and /api/jobs while pending.
    status = client.get("/api/status").json()
    assert [j["id"] for j in status["active_jobs"]] == [job["id"]]
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"

    # Drain the work queue and verify completion + all items tagged.
    srv.work.drain()
    done_job = client.get(f"/api/jobs/{job['id']}").json()
    assert done_job["status"] == "completed"
    assert done_job["done"] == len(mids)
    assert client.get("/api/status").json()["active_jobs"] == []

    tagged_count = conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tid,)).fetchone()[0]
    assert tagged_count == len(mids)

    # One single undo reverts the entire chunked background batch.
    undo = client.post("/api/actions/undo", json={"batch_id": done_job["batch_id"]})
    assert undo.status_code == 200
    assert conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tid,)).fetchone()[0] == 0
    st.lock()


def test_background_job_auto_triggers_at_threshold_and_supports_cancel(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _make_library(tmp_path / "lib", 6)
    monkeypatch.setattr(batch_jobs, "BATCH_BACKGROUND_THRESHOLD", 5)
    monkeypatch.setattr(batch_jobs, "CHUNK_SIZE", 2)

    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    srv = st.services()
    conn = srv.catalog.conn()
    mids = [int(r["id"]) for r in conn.execute("SELECT id FROM media ORDER BY id").fetchall()]
    tid = tags.create_tag(conn, "AutoBg")

    app = create_app(config, st)
    client = TestClient(app, cookies={"triptych_session": config.token})

    # Cancelling a queued job prevents any work from running.
    queued = client.post("/api/tags/bulk", json={"media_ids": mids, "tag_id": tid})
    assert queued.status_code == 202
    job_id = str(queued.json()["job"]["id"])
    cancelled = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    srv.work.drain()
    assert conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tid,)).fetchone()[0] == 0

    # Cancelling mid-run stops between chunks and preserves single-step undo of processed chunks.
    orig_change = actions.change_tags
    chunks_done = 0
    cancel_now = threading.Event()

    def spy_change(
        services: Any, chunk: list[int], tag_id: int, mode: actions.TagMode, batch_id: str | None = None
    ) -> dict[str, Any]:
        nonlocal chunks_done
        res = orig_change(services, chunk, tag_id, mode, batch_id=batch_id)
        chunks_done += 1
        if chunks_done == 1:
            cancel_now.set()
            assert srv.batch_jobs is not None
            srv.batch_jobs.cancel(mid_job_id)
        return res

    monkeypatch.setattr(actions, "change_tags", spy_change)
    resp = client.post("/api/tags/bulk", json={"media_ids": mids, "tag_id": tid})
    assert resp.status_code == 202
    mid_job_id = str(resp.json()["job"]["id"])
    srv.work.drain()

    mid_job = client.get(f"/api/jobs/{mid_job_id}").json()
    assert mid_job["status"] == "cancelled"
    assert mid_job["done"] == 2
    assert mid_job["total"] == 6
    assert conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tid,)).fetchone()[0] == 2

    # Undoing the partial cancelled batch restores clean state.
    client.post("/api/actions/undo", json={"batch_id": mid_job["batch_id"]})
    assert conn.execute("SELECT count(*) FROM media_tag WHERE tag_id = ?", (tid,)).fetchone()[0] == 0
    st.lock()


def test_background_file_actions_move_copy_rename_importance_trash(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _make_library(tmp_path / "lib", 4)
    monkeypatch.setattr(batch_jobs, "CHUNK_SIZE", 2)

    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    srv = st.services()
    conn = srv.catalog.conn()
    mids = [int(r["id"]) for r in conn.execute("SELECT id FROM media ORDER BY id").fetchall()]
    dest_id = int(conn.execute("SELECT id FROM folder WHERE rel_path = 'dest'").fetchone()["id"])

    app = create_app(config, st)
    client = TestClient(app, cookies={"triptych_session": config.token})

    # Importance
    r_imp = client.post("/api/media/important/bulk", json={"media_ids": mids, "important": True, "background": True})
    assert r_imp.status_code == 202
    srv.work.drain()
    assert client.get(f"/api/jobs/{r_imp.json()['job']['id']}").json()["status"] == "completed"
    assert conn.execute("SELECT count(*) FROM media WHERE important = 1").fetchone()[0] == 4

    # Batch rename with sequential numbering across chunks
    r_ren = client.post(
        "/api/actions/batch-rename",
        json={"media_ids": mids, "pattern": "shot_{n:02}", "start_index": 1, "step": 1, "background": True},
    )
    assert r_ren.status_code == 202
    srv.work.drain()
    assert client.get(f"/api/jobs/{r_ren.json()['job']['id']}").json()["status"] == "completed"
    names = sorted(r["name"] for r in conn.execute("SELECT name FROM media").fetchall())
    assert names == ["shot_01.jpg", "shot_02.jpg", "shot_03.jpg", "shot_04.jpg"]

    # Copy to dest
    r_copy = client.post(
        "/api/actions/copy", json={"media_ids": mids[:2], "target_folder_id": dest_id, "background": True}
    )
    assert r_copy.status_code == 202
    srv.work.drain()
    assert client.get(f"/api/jobs/{r_copy.json()['job']['id']}").json()["status"] == "completed"
    assert conn.execute("SELECT count(*) FROM media WHERE folder_id = ?", (dest_id,)).fetchone()[0] == 2

    # Move remaining 2 to dest
    r_move = client.post(
        "/api/actions/move", json={"media_ids": mids[2:], "target_folder_id": dest_id, "background": True}
    )
    assert r_move.status_code == 202
    srv.work.drain()
    assert client.get(f"/api/jobs/{r_move.json()['job']['id']}").json()["status"] == "completed"
    assert conn.execute("SELECT count(*) FROM media WHERE folder_id = ?", (dest_id,)).fetchone()[0] == 4

    # Trash all moved items in background and undo
    r_trash = client.post("/api/actions/trash", json={"media_ids": mids[2:], "background": True})
    assert r_trash.status_code == 202
    srv.work.drain()
    trash_job = client.get(f"/api/jobs/{r_trash.json()['job']['id']}").json()
    assert trash_job["status"] == "completed"
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'missing'").fetchone()[0] == 2
    client.post("/api/actions/undo", json={"batch_id": trash_job["batch_id"]})
    assert conn.execute("SELECT count(*) FROM media WHERE status = 'missing'").fetchone()[0] == 0

    # Unknown job returns 404
    assert client.get("/api/jobs/no-such-job").status_code == 404
    assert client.post("/api/jobs/no-such-job/cancel").status_code == 404
    st.lock()
    st.unlock(PASSPHRASE)
    st.lock()


def test_an_extraction_runs_on_its_own_database_connection(config: Config, tmp_path: Path) -> None:
    folder = tmp_path / "lib"
    for name in ("one.zip", "two.zip"):
        fixtures.write_zip(folder / name)
    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    srv = st.services()
    conn = srv.catalog.conn()
    zips = [int(r["id"]) for r in conn.execute("SELECT id FROM media WHERE type = 'zip' ORDER BY id")]
    job = batch_jobs.enqueue_extract(srv, zips, media_only=True, archive=False, password=None)
    conn.execute("BEGIN")
    try:
        worker = threading.Thread(target=srv.work.drain)
        worker.start()
        worker.join(30)
    finally:
        conn.execute("ROLLBACK")
    assert srv.batch_jobs is not None
    done = srv.batch_jobs.get(job["id"])
    assert done is not None
    assert done["status"] == "completed", done["error"]
    assert conn.execute("SELECT count(*) FROM pending_extract").fetchone()[0] == 0
