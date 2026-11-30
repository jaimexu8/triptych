from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import open_library
from triptych.api.app import create_app
from triptych.catalog.db import natural_key
from triptych.library import projects
from triptych.session import AppState, Services


@pytest.fixture
def services(state: AppState, library: Path) -> Services:
    open_library(state, library)
    return state.services()


@pytest.fixture
def rich_media(services: Services) -> dict[str, list[int]]:
    conn = services.catalog.conn()
    # Create tags: sunset, beach, party
    t_sunset = conn.execute("INSERT INTO tag (name, color) VALUES ('sunset', '#ff5500')").lastrowid
    t_beach = conn.execute("INSERT INTO tag (name, color) VALUES ('beach', '#00aaff')").lastrowid

    # Add images:
    # 1..3: portrait sunset photos (width=1000, height=1500)
    # 4..6: landscape beach photos (width=1600, height=900)
    # 7..8: videos (duration 10s, 20s)
    ids: dict[str, list[int]] = {"portrait_sunset": [], "landscape_beach": [], "videos": []}

    for i in range(1, 4):
        cur = conn.execute(
            """
            INSERT INTO media (
                source, local_folder_id, rel_path, name, name_key,
                ext, type, width, height, size_bytes, mtime, status
            ) VALUES ('local', 1, ?, ?, ?, '.jpg', 'image', 1000, 1500, 1000, ?, 'ok')
            """,
            (f"sunset_{i}.jpg", f"sunset_{i}.jpg", natural_key(f"sunset_{i}.jpg"), 100 + i),
        )
        assert cur.lastrowid is not None
        mid = int(cur.lastrowid)
        conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, t_sunset))
        ids["portrait_sunset"].append(mid)

    for i in range(1, 4):
        cur = conn.execute(
            """
            INSERT INTO media (
                source, local_folder_id, rel_path, name, name_key,
                ext, type, width, height, size_bytes, mtime, status
            ) VALUES ('local', 1, ?, ?, ?, '.jpg', 'image', 1600, 900, 2000, ?, 'ok')
            """,
            (f"beach_{i}.jpg", f"beach_{i}.jpg", natural_key(f"beach_{i}.jpg"), 200 + i),
        )
        assert cur.lastrowid is not None
        mid = int(cur.lastrowid)
        conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, t_beach))
        ids["landscape_beach"].append(mid)

    for i in range(1, 3):
        cur = conn.execute(
            """
            INSERT INTO media (
                source, local_folder_id, rel_path, name, name_key,
                ext, type, width, height, duration_ms, size_bytes, mtime, status
            ) VALUES ('local', 1, ?, ?, ?, '.mp4', 'video', 1920, 1080, ?, 5000, ?, 'ok')
            """,
            (f"clip_{i}.mp4", f"clip_{i}.mp4", natural_key(f"clip_{i}.mp4"), i * 10000, 300 + i),
        )
        assert cur.lastrowid is not None
        ids["videos"].append(int(cur.lastrowid))

    return ids


def test_preview_auto_place(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "AutoPlace Test")
    sid = p["slides"][0]["id"]

    # Preview with rules: left is:portrait, middle type:video, right tag:beach
    preview = projects.preview_auto_place(
        conn,
        p["id"],
        sid,
        panel_rules={
            0: {"rule": "is:portrait", "pick_order": "name"},
            1: {"rule": "type:video", "pick_order": "duration"},
            2: {"rule": "tag:beach", "pick_order": "date"},
        },
    )
    assert len(preview["panel_matches"]) == 3
    assert preview["panel_matches"][0]["match_count"] == 3
    assert preview["panel_matches"][1]["match_count"] == 2
    assert preview["panel_matches"][2]["match_count"] == 3
    assert preview["max_full_slides"] == 2  # Limited by videos (2)
    assert len(preview["warnings"]) == 0


def test_auto_place_current_slide_and_shared_pools(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Shared Pool Test")
    sid = p["slides"][0]["id"]

    # Left and right panels both want is:portrait (shared pool), center wants type:video
    proj, warnings, added = projects.auto_place(
        conn,
        p["id"],
        sid,
        scope="current",
        shared_pools=True,
        no_repeats=True,
        panel_rules={
            0: {"rule": "is:portrait", "pick_order": "name"},
            1: {"rule": "type:video", "pick_order": "duration"},
            2: {"rule": "is:portrait", "pick_order": "name"},
        },
    )
    assert added == 0
    assert len(warnings) == 0

    slide = proj["slides"][0]
    p0 = slide["panels"][0]
    p1 = slide["panels"][1]
    p2 = slide["panels"][2]

    assert p0["media_id"] is not None
    assert p1["media_id"] is not None
    assert p2["media_id"] is not None

    # Shared pools should ensure panel 0 and panel 2 do not receive the same media
    assert p0["media_id"] != p2["media_id"]
    assert p0["media_id"] in rich_media["portrait_sunset"]
    assert p2["media_id"] in rich_media["portrait_sunset"]
    assert p1["media_id"] in rich_media["videos"]


def test_auto_place_append_n_and_no_repeats(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Append N Test")
    sid = p["slides"][0]["id"]

    # Set base panel rules
    projects.update_panel(conn, p["id"], p["slides"][0]["panels"][0]["id"], {"rule": "tag:beach"})
    projects.update_panel(conn, p["id"], p["slides"][0]["panels"][1]["id"], {"rule": "is:portrait"})
    projects.update_panel(conn, p["id"], p["slides"][0]["panels"][2]["id"], {"rule": "tag:beach"})

    # Append 2 slides with no_repeats
    proj, _warnings, added = projects.auto_place(
        conn,
        p["id"],
        sid,
        scope="append_n",
        count=2,
        no_repeats=True,
        shared_pools=True,
    )
    assert added == 2
    assert len(proj["slides"]) == 3  # 1 initial + 2 added

    # Check that no media is repeated across slides
    used: set[int] = set()
    for s in proj["slides"][1:]:
        for pa in s["panels"]:
            if pa["media_id"] is not None:
                assert pa["media_id"] not in used
                used.add(pa["media_id"])


def test_auto_place_keep_manual_picks_and_locks(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Locks Test")
    sid = p["slides"][0]["id"]
    manual_mid = rich_media["videos"][0]

    # Manually place media into panel 0 and lock panel 1
    panel0_id = p["slides"][0]["panels"][0]["id"]
    panel1_id = p["slides"][0]["panels"][1]["id"]
    projects.place_media_in_panel(conn, p["id"], panel0_id, manual_mid)
    projects.update_panel(conn, p["id"], panel1_id, {"locked": True, "media_id": rich_media["videos"][1]})

    # Run auto-place on current slide
    proj, _, _ = projects.auto_place(
        conn,
        p["id"],
        sid,
        scope="current",
        keep_manual_picks=True,
        panel_rules={
            0: {"rule": "is:portrait"},
            1: {"rule": "is:portrait"},
            2: {"rule": "tag:beach"},
        },
    )
    s = proj["slides"][0]
    # Panel 0 kept its manual pick
    assert s["panels"][0]["media_id"] == manual_mid
    assert s["panels"][0]["manual_pick"] is True
    # Panel 1 kept its locked media
    assert s["panels"][1]["media_id"] == rich_media["videos"][1]
    assert s["panels"][1]["locked"] is True
    # Panel 2 was auto-filled
    assert s["panels"][2]["media_id"] in rich_media["landscape_beach"]


def test_panel_swap(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Swap Test")
    p0_id = p["slides"][0]["panels"][0]["id"]

    # Set rule to tag:beach and order by name
    projects.update_panel(conn, p["id"], p0_id, {"rule": "tag:beach", "pick_order": "name"})
    projects.auto_fill_panel(conn, p["id"], p0_id)

    proj = projects.get_project(conn, p["id"])
    first_mid = proj["slides"][0]["panels"][0]["media_id"]
    assert first_mid is not None

    # Swap to next match
    proj2, swapped_id = projects.swap_panel_media(conn, p["id"], p0_id)
    assert swapped_id is not None
    assert swapped_id != first_mid
    assert proj2["slides"][0]["panels"][0]["media_id"] == swapped_id


def test_reshuffle(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Reshuffle Test")
    sid = p["slides"][0]["id"]

    # Fill current slide
    proj, _, _ = projects.auto_place(
        conn,
        p["id"],
        sid,
        scope="current",
        panel_rules={
            0: {"rule": "is:portrait", "pick_order": "random"},
            1: {"rule": "tag:beach", "pick_order": "random"},
            2: {"rule": "type:video", "pick_order": "random"},
        },
    )
    # Lock panel 2
    p2_id = proj["slides"][0]["panels"][2]["id"]
    locked_mid = proj["slides"][0]["panels"][2]["media_id"]
    projects.update_panel(conn, p["id"], p2_id, {"locked": True})

    # Reshuffle
    proj_shuffled = projects.reshuffle_project(conn, p["id"])
    assert proj_shuffled["slides"][0]["panels"][2]["media_id"] == locked_mid


def test_auto_fill_empty_panels(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Empty Fill Test")

    # Set rules on panels
    for i in range(3):
        pid = p["slides"][0]["panels"][i]["id"]
        projects.update_panel(conn, p["id"], pid, {"rule": "tag:beach"})

    proj, filled = projects.auto_fill_empty_panels(conn, p["id"])
    assert filled == 3
    for pa in proj["slides"][0]["panels"]:
        assert pa["media_id"] in rich_media["landscape_beach"]


def test_auto_placement_api_routes(state: AppState, library: Path, rich_media: dict[str, list[int]]) -> None:
    app = create_app(state.config, state)
    client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token})

    # 1. Create project
    res = client.post("/api/projects", json={"name": "API AutoPlace Test"})
    assert res.status_code == 200
    p = res.json()
    pid = p["id"]
    sid = p["slides"][0]["id"]
    pa0_id = p["slides"][0]["panels"][0]["id"]

    # 2. Preview
    res = client.post(
        f"/api/projects/{pid}/auto-place/preview",
        json={
            "slide_id": sid,
            "panel_rules": {
                0: {"rule": "is:portrait", "pick_order": "name"},
                1: {"rule": "tag:beach", "pick_order": "name"},
                2: {"rule": "type:video", "pick_order": "name"},
            },
        },
    )
    assert res.status_code == 200
    preview = res.json()
    assert preview["max_full_slides"] >= 2

    # 3. Auto-place
    res = client.post(
        f"/api/projects/{pid}/auto-place",
        json={
            "slide_id": sid,
            "scope": "current",
            "panel_rules": {
                0: {"rule": "is:portrait", "pick_order": "name"},
                1: {"rule": "tag:beach", "pick_order": "name"},
                2: {"rule": "type:video", "pick_order": "name"},
            },
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["project"]["slides"][0]["panels"][0]["media_id"] is not None

    # 4. Swap panel
    res = client.post(f"/api/projects/{pid}/panels/{pa0_id}/swap", json={})
    assert res.status_code == 200

    # 5. Reshuffle
    res = client.post(f"/api/projects/{pid}/reshuffle", json={})
    assert res.status_code == 200

    # 6. Auto-fill panel
    res = client.post(f"/api/projects/{pid}/panels/{pa0_id}/auto-fill", json={"rule": "is:portrait"})
    assert res.status_code == 200

    # 7. Auto-fill empty
    res = client.post(f"/api/projects/{pid}/auto-fill-empty", json={})
    assert res.status_code == 200
