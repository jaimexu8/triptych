from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.catalog.db import natural_key
from triptych.config import Config
from triptych.library import actions
from triptych.library.duplicates import bulk_resolve, list_duplicate_groups, resolve_duplicate_group
from triptych.session import AppState


@pytest.fixture
def api(config: Config, clock: FakeClock, library: Path) -> Generator[tuple[TestClient, AppState]]:
    state = AppState(config, clock=clock, start_background=False)
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        assert c.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE}).status_code == 201
        # Index library folder
        state.services().indexer.run_until_idle()
        yield c, state
    state.lock()


def test_list_duplicates_and_resolve_with_undo(api: tuple[TestClient, AppState], library: Path) -> None:
    client, state = api
    services = state.services()
    conn = services.catalog.conn()

    # Find two files to create duplicates
    rows = conn.execute(
        "SELECT id, name, folder_id, content_hash, size_bytes FROM media WHERE status = 'ok'"
    ).fetchall()
    assert len(rows) >= 2
    original = rows[0]

    # Create duplicate copy in catalog with identical content_hash and size_bytes
    dup_name = f"copy_{original['name']}"
    (library / dup_name).write_bytes(b"duplicate data")
    conn.execute(
        """
        INSERT INTO media (
            local_folder_id, folder_id, rel_path, name, name_key,
            type, ext, size_bytes, mtime, status, content_hash, source
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, 'local')
        """,
        (
            1,
            original["folder_id"],
            dup_name,
            dup_name,
            natural_key(dup_name),
            "image",
            "png",
            original["size_bytes"],
            1000,
            original["content_hash"],
        ),
    )
    dup_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Tag duplicate copy
    tag_id = conn.execute("INSERT INTO tag (name) VALUES ('dup_tag') RETURNING id").fetchone()[0]
    conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (dup_id, tag_id))

    # Test list_duplicate_groups
    groups = list_duplicate_groups(conn)
    assert len(groups) >= 1
    match_group = next(g for g in groups if g.content_hash == original["content_hash"])
    assert len(match_group.copies) == 2
    assert match_group.wasted_bytes == original["size_bytes"]

    # Test API GET /api/duplicates
    res = client.get("/api/duplicates").json()
    assert res["total_groups"] >= 1
    assert res["total_wasted_bytes"] >= original["size_bytes"]

    # Test resolve_duplicate_group keeping original and trashing dup_id
    bid = resolve_duplicate_group(services, original["id"], [dup_id])
    assert bid is not None

    # dup_id should be missing (trashed)
    dup_row = conn.execute("SELECT status FROM media WHERE id = ?", (dup_id,)).fetchone()
    assert dup_row["status"] == "missing"

    # original should have adopted 'dup_tag'
    has_tag = conn.execute(
        "SELECT 1 FROM media_tag WHERE media_id = ? AND tag_id = ?", (original["id"], tag_id)
    ).fetchone()
    assert has_tag is not None

    # Test undo
    actions.undo_batch(services, bid)
    dup_restored = conn.execute("SELECT status FROM media WHERE id = ?", (dup_id,)).fetchone()
    assert dup_restored["status"] == "ok"


def test_bulk_resolve_duplicates(api: tuple[TestClient, AppState], library: Path) -> None:
    client, state = api
    services = state.services()
    conn = services.catalog.conn()

    # Create dummy duplicates group with 3 copies
    chash = "bulk_dup_hash_123"
    size = 5000
    ids: list[int] = []
    for i, mtime in enumerate([100, 200, 300]):
        bname = f"bulk_{i}.png"
        (library / bname).write_bytes(b"x" * size)
        conn.execute(
            """
            INSERT INTO media (
                local_folder_id, folder_id, rel_path, name, name_key,
                type, ext, size_bytes, mtime, status, content_hash, source
            )
            VALUES (?, NULL, ?, ?, ?, 'image', 'png', ?, ?, 'ok', ?, 'local')
            """,
            (1, bname, bname, natural_key(bname), size, mtime, chash),
        )
        ids.append(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    # Test dry_run
    preview = bulk_resolve(services, "oldest", group_hashes=[chash], dry_run=True)
    assert preview["dry_run"] is True
    assert preview["groups_count"] == 1
    assert preview["trashed_count"] == 2
    assert preview["plan"][0]["keep"] == ids[0]  # oldest mtime=100

    # Test API bulk resolve
    res = client.post(
        "/api/duplicates/resolve-bulk",
        json={"rule": "newest", "group_hashes": [chash], "dry_run": False},
    ).json()
    assert res["groups_count"] == 1
    assert res["trashed_count"] == 2
    assert res["freed_bytes"] == size * 2

    # Verify newest (ids[2], mtime=300) was kept, ids[0] and ids[1] trashed
    assert conn.execute("SELECT status FROM media WHERE id = ?", (ids[2],)).fetchone()["status"] == "ok"
    assert conn.execute("SELECT status FROM media WHERE id = ?", (ids[0],)).fetchone()["status"] == "missing"
    assert conn.execute("SELECT status FROM media WHERE id = ?", (ids[1],)).fetchone()["status"] == "missing"
