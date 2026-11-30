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
def sample_media(services: Services) -> list[int]:
    conn = services.catalog.conn()
    media_ids: list[int] = []
    for i in range(1, 6):
        cur = conn.execute(
            """
            INSERT INTO media (
                source, local_folder_id, rel_path, name, name_key,
                ext, type, size_bytes, mtime, status
            ) VALUES ('local', 1, ?, ?, ?, '.jpg', 'image', 1000, 100, 'ok')
            """,
            (f"photo_{i}.jpg", f"photo_{i}.jpg", natural_key(f"photo_{i}.jpg")),
        )
        assert cur.lastrowid is not None
        media_ids.append(int(cur.lastrowid))
    return media_ids


def test_create_and_get_project(services: Services) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Summer Vacation", width=1920, height=1080)
    assert p["name"] == "Summer Vacation"
    assert p["width"] == 1920
    assert p["height"] == 1080
    assert len(p["slides"]) == 1
    assert p["slides"][0]["layout_preset"] == "row-3"
    assert len(p["slides"][0]["panels"]) == 3

    fetched = projects.get_project(conn, p["id"])
    assert fetched["id"] == p["id"]
    assert fetched["name"] == "Summer Vacation"


def test_list_projects(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p1 = projects.create_project(conn, "Project Alpha")
    projects.create_project(conn, "Project Beta")

    # Place media in Project Alpha to test thumbnail
    panel_id = p1["slides"][0]["panels"][0]["id"]
    projects.place_media_in_panel(conn, p1["id"], panel_id, sample_media[0])

    listing = projects.list_projects(conn)
    assert len(listing) >= 2
    alpha = next(p for p in listing if p["id"] == p1["id"])
    assert alpha["slides_count"] == 1
    assert alpha["first_thumb_media_id"] == sample_media[0]


def test_update_project_settings(services: Services) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Test Settings")
    updated = projects.update_project_settings(
        conn,
        p["id"],
        {
            "name": "Updated Name",
            "bg_color": "#112233",
            "gap": 12,
            "margin": 24,
            "default_fit": "contain",
            "default_image_duration": 6.5,
            "crossfade": 0.5,
        },
    )
    assert updated["name"] == "Updated Name"
    assert updated["bg_color"] == "#112233"
    assert updated["gap"] == 12
    assert updated["margin"] == 24
    assert updated["default_fit"] == "contain"
    assert updated["default_image_duration"] == 6.5
    assert updated["crossfade"] == 0.5


def test_duplicate_and_delete_project(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "To Duplicate")
    projects.place_media_in_panel(conn, p["id"], p["slides"][0]["panels"][0]["id"], sample_media[0])

    dup = projects.duplicate_project(conn, p["id"], "Duplicated Project")
    assert dup["name"] == "Duplicated Project"
    assert len(dup["slides"]) == 1
    assert dup["slides"][0]["panels"][0]["media_id"] == sample_media[0]

    projects.delete_project(conn, p["id"])
    with pytest.raises(FileNotFoundError):
        projects.get_project(conn, p["id"])

    # Duplicated copy remains intact
    assert projects.get_project(conn, dup["id"])["name"] == "Duplicated Project"


def test_slide_lifecycle_and_reordering(services: Services) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Multi Slide")

    # Add second and third slides
    p = projects.add_slide(conn, p["id"], layout_preset="row-2")
    p = projects.add_slide(conn, p["id"], layout_preset="grid-2x2")
    assert len(p["slides"]) == 3
    assert [s["layout_preset"] for s in p["slides"]] == ["row-3", "row-2", "grid-2x2"]

    s1_id = p["slides"][0]["id"]
    s2_id = p["slides"][1]["id"]
    s3_id = p["slides"][2]["id"]

    # Reorder slides: 3, 1, 2
    p = projects.reorder_slides(conn, p["id"], [s3_id, s1_id, s2_id])
    assert [s["id"] for s in p["slides"]] == [s3_id, s1_id, s2_id]

    # Duplicate slide
    p = projects.duplicate_slide(conn, p["id"], s1_id)
    assert len(p["slides"]) == 4

    # Delete slide
    p = projects.delete_slide(conn, p["id"], s2_id)
    assert len(p["slides"]) == 3
    assert not any(s["id"] == s2_id for s in p["slides"])


def test_layout_change_moves_overflow_to_tray(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Layout Change Project")
    slide_id = p["slides"][0]["id"]

    # Fill all 3 panels of row-3
    p = projects.fill_slide(conn, p["id"], slide_id, sample_media[:3])
    assert [pa["media_id"] for pa in p["slides"][0]["panels"]] == sample_media[:3]
    assert len(p["slides"][0]["tray"]) == 0

    # Change to row-2 (only 2 panels). The 3rd media must move to the tray!
    p = projects.change_slide_layout(conn, p["id"], slide_id, "row-2")
    assert len(p["slides"][0]["panels"]) == 2
    assert [pa["media_id"] for pa in p["slides"][0]["panels"]] == sample_media[:2]
    assert len(p["slides"][0]["tray"]) == 1
    assert p["slides"][0]["tray"][0]["media_id"] == sample_media[2]


def test_add_to_open_project(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Open Project")
    # Initial slide has 3 empty panels. Adding 4 items fills 3 panels and creates a new slide for the 4th!
    p = projects.add_to_open_project(conn, p["id"], sample_media[:4])
    assert len(p["slides"]) == 2
    assert [pa["media_id"] for pa in p["slides"][0]["panels"]] == sample_media[:3]
    assert p["slides"][1]["panels"][0]["media_id"] == sample_media[3]
    assert p["slides"][1]["panels"][1]["media_id"] is None


def test_source_deleted_indicator(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Source Deleted Test")
    panel_id = p["slides"][0]["panels"][0]["id"]

    projects.place_media_in_panel(conn, p["id"], panel_id, sample_media[0])
    p = projects.get_project(conn, p["id"])
    assert p["slides"][0]["panels"][0]["source_deleted"] is False

    # Trash the media item (status becomes missing)
    conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (sample_media[0],))
    p = projects.get_project(conn, p["id"])
    assert p["slides"][0]["panels"][0]["source_deleted"] is True


def test_custom_layout_storage(services: Services) -> None:
    conn = services.catalog.conn()
    panels = [
        {"x": 0.0, "y": 0.0, "w": 0.7, "h": 1.0},
        {"x": 0.7, "y": 0.0, "w": 0.3, "h": 1.0},
    ]
    saved = projects.save_custom_layout(conn, "Custom Split 70/30", panels)
    assert saved["name"] == "Custom Split 70/30"

    layouts = projects.list_custom_layouts(conn)
    assert any(cl["name"] == "Custom Split 70/30" for cl in layouts)


def test_projects_api_endpoints(state: AppState, sample_media: list[int]) -> None:
    app = create_app(state.config, state)
    client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token})

    # Create project
    res = client.post("/api/projects", json={"name": "API Project", "width": 1920, "height": 1080})
    assert res.status_code == 200
    p = res.json()
    assert p["name"] == "API Project"
    pid = p["id"]

    # Add slide
    res = client.post(f"/api/projects/{pid}/slides", json={"layout_preset": "row-2"})
    assert res.status_code == 200
    assert len(res.json()["slides"]) == 2

    # Add media
    res = client.post(f"/api/projects/{pid}/add-media", json={"media_ids": sample_media[:2]})
    assert res.status_code == 200

    # List projects
    res = client.get("/api/projects")
    assert res.status_code == 200
    assert any(proj["id"] == pid for proj in res.json())

    # Delete project
    res = client.delete(f"/api/projects/{pid}")
    assert res.status_code == 200
