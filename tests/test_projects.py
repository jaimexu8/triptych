from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import make_media
from triptych.api.app import create_app
from triptych.catalog.db import Connection, connect
from triptych.catalog.migrations import latest_version, load_migrations, migrate
from triptych.drive.projects_shared import export_project, import_project
from triptych.library import actions, projects
from triptych.library.search_compiler import compile_query
from triptych.session import AppState, Services
from triptych.vault import SecretKey


@pytest.fixture
def conn(services: Services) -> Connection:
    return services.catalog.conn()


@pytest.fixture
def sample_media(conn: Connection) -> list[int]:
    return [make_media(conn, name=f"photo_{i}.jpg") for i in range(1, 6)]


@pytest.fixture
def client(state: AppState, services: Services) -> TestClient:
    return TestClient(
        create_app(state.config, state),
        base_url="http://127.0.0.1",
        cookies={"triptych_session": state.config.token},
    )


def _media_of(project: dict[str, Any], slide: int) -> list[int | None]:
    slides: list[dict[str, Any]] = project["slides"]
    return [pa["media_id"] for pa in slides[slide]["panels"]]


def test_create_and_get_project(conn: Connection) -> None:
    p = projects.create_project(conn, "Summer Vacation", width=1920, height=1080, kind="slides")
    assert p["name"] == "Summer Vacation"
    assert (p["width"], p["height"]) == (1920, 1080)
    assert len(p["slides"]) == 1
    assert p["slides"][0]["layout_preset"] == "row-3"
    assert [pa["panel_index"] for pa in p["slides"][0]["panels"]] == [0, 1, 2]
    assert projects.get_project(conn, p["id"]) == p


def test_timestamps_are_milliseconds(conn: Connection) -> None:
    before = int(time.time() * 1000)
    p = projects.create_project(conn, "Clock", kind="slides")
    layout = projects.save_custom_layout(conn, "Half", [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}])
    after = int(time.time() * 1000)
    assert before <= p["created_at"] <= after
    assert before <= p["updated_at"] <= after
    assert before <= layout["created_at"] <= after
    assert before <= projects.list_custom_layouts(conn)[0]["created_at"] <= after


def test_list_projects(conn: Connection, sample_media: list[int]) -> None:
    p1 = projects.create_project(conn, "Project Alpha", kind="slides")
    projects.create_project(conn, "Project Beta", kind="slides")
    projects.place_media_in_panel(conn, p1["id"], p1["slides"][0]["panels"][1]["id"], sample_media[0])

    listing = {p["name"]: p for p in projects.list_projects(conn)}
    assert set(listing) == {"Project Alpha", "Project Beta"}
    assert listing["Project Alpha"]["slides_count"] == 1
    assert listing["Project Alpha"]["first_thumb_media_id"] == sample_media[0]
    assert listing["Project Beta"]["first_thumb_media_id"] is None


def _count_selects(conn: Connection, run: Callable[[], object]) -> int:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    try:
        run()
    finally:
        conn.set_trace_callback(None)
    return sum(1 for s in seen if s.lstrip().upper().startswith("SELECT"))


def test_reads_use_constant_queries(conn: Connection, sample_media: list[int]) -> None:
    small = projects.create_project(conn, "Small", kind="slides")
    big = projects.create_project(conn, "Big", kind="slides")
    for _ in range(5):
        projects.add_slide(conn, big["id"])
    projects.fill_slide(conn, big["id"], big["slides"][0]["id"], sample_media)

    assert _count_selects(conn, lambda: projects.get_project(conn, small["id"])) == _count_selects(
        conn, lambda: projects.get_project(conn, big["id"])
    )
    one = _count_selects(conn, lambda: projects.list_projects(conn))
    for i in range(4):
        projects.create_project(conn, f"Extra {i}", kind="slides")
    assert _count_selects(conn, lambda: projects.list_projects(conn)) == one


def test_update_project_settings(conn: Connection) -> None:
    p = projects.create_project(conn, "Test Settings", kind="slides")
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
            "id": 999,
        },
    )
    assert updated["id"] == p["id"]
    assert updated["name"] == "Updated Name"
    assert updated["bg_color"] == "#112233"
    assert (updated["gap"], updated["margin"]) == (12, 24)
    assert updated["default_fit"] == "contain"
    assert updated["default_image_duration"] == 6.5
    assert updated["crossfade"] == 0.5


def test_duplicate_and_delete_project(conn: Connection, sample_media: list[int]) -> None:
    p = projects.create_project(conn, "To Duplicate", kind="slides")
    projects.fill_slide(conn, p["id"], p["slides"][0]["id"], sample_media[:4])
    projects.add_slide(conn, p["id"], layout_preset="row-2")

    dup = projects.duplicate_project(conn, p["id"], "Duplicated Project")
    assert dup["name"] == "Duplicated Project"
    assert [s["layout_preset"] for s in dup["slides"]] == ["row-3", "row-2"]
    assert _media_of(dup, 0) == sample_media[:3]
    assert [t["media_id"] for t in dup["slides"][0]["tray"]] == [sample_media[3]]
    assert all(pa["manual_pick"] for pa in dup["slides"][0]["panels"])

    projects.delete_project(conn, p["id"])
    with pytest.raises(FileNotFoundError):
        projects.get_project(conn, p["id"])
    assert projects.get_project(conn, dup["id"])["name"] == "Duplicated Project"


def test_slide_lifecycle_and_reordering(conn: Connection, sample_media: list[int]) -> None:
    p = projects.create_project(conn, "Multi Slide", kind="slides")
    p = projects.add_slide(conn, p["id"], layout_preset="row-2")
    p = projects.add_slide(conn, p["id"], layout_preset="grid-2x2")
    assert [s["layout_preset"] for s in p["slides"]] == ["row-3", "row-2", "grid-2x2"]
    s1, s2, s3 = (s["id"] for s in p["slides"])

    p = projects.reorder_slides(conn, p["id"], [s3, s1, s2])
    assert [s["id"] for s in p["slides"]] == [s3, s1, s2]
    assert [s["position"] for s in p["slides"]] == [0, 1, 2]

    p = projects.add_slide(conn, p["id"], layout_preset="col-3", position=0)
    assert [s["layout_preset"] for s in p["slides"]] == ["col-3", "grid-2x2", "row-3", "row-2"]

    projects.fill_slide(conn, p["id"], s1, sample_media)
    p = projects.duplicate_slide(conn, p["id"], s1)
    assert p["slides"][2]["id"] == s1
    assert _media_of(p, 3) == sample_media[:3]
    assert [t["media_id"] for t in p["slides"][3]["tray"]] == sample_media[3:]

    p = projects.delete_slide(conn, p["id"], s2)
    assert s2 not in [s["id"] for s in p["slides"]]
    assert [s["position"] for s in p["slides"]] == [0, 1, 2, 3]


def test_reorder_requires_exact_slide_set(conn: Connection) -> None:
    p = projects.add_slide(conn, projects.create_project(conn, "Exact", kind="slides")["id"])
    s1, s2 = (s["id"] for s in p["slides"])
    for bad in ([s1], [s1, s1], [s1, s2, s2], [s2, s1, 999_999]):
        with pytest.raises(ValueError, match="exactly once"):
            projects.reorder_slides(conn, p["id"], bad)
    assert [s["id"] for s in projects.get_project(conn, p["id"])["slides"]] == [s1, s2]


def test_layout_change_moves_overflow_to_tray(conn: Connection, sample_media: list[int]) -> None:
    p = projects.create_project(conn, "Layout Change Project", kind="slides")
    slide_id = p["slides"][0]["id"]
    p = projects.fill_slide(conn, p["id"], slide_id, sample_media[:3])
    assert _media_of(p, 0) == sample_media[:3]

    p = projects.change_slide_layout(conn, p["id"], slide_id, "row-2")
    assert _media_of(p, 0) == sample_media[:2]
    assert [t["media_id"] for t in p["slides"][0]["tray"]] == [sample_media[2]]

    p = projects.change_slide_layout(conn, p["id"], slide_id, "grid-2x2")
    assert _media_of(p, 0) == [*sample_media[:2], None, None]


def test_failed_edit_rolls_back(conn: Connection, sample_media: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    p = projects.create_project(conn, "Rollback", kind="slides")
    slide_id = p["slides"][0]["id"]
    p = projects.fill_slide(conn, p["id"], slide_id, sample_media[:3])

    def boom(*_: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(projects, "_append_tray", boom)
    with pytest.raises(RuntimeError):
        projects.change_slide_layout(conn, p["id"], slide_id, "row-2")
    assert projects.get_project(conn, p["id"]) == p
    assert not conn.in_transaction

    with pytest.raises(FileNotFoundError):
        projects.add_to_open_project(conn, p["id"], [sample_media[4], 999_999])
    assert projects.get_project(conn, p["id"]) == p


def test_ids_are_scoped_to_their_project(conn: Connection, sample_media: list[int]) -> None:
    mine = projects.create_project(conn, "Mine", kind="slides")
    other = projects.create_project(conn, "Other", kind="slides")
    other = projects.fill_slide(conn, other["id"], other["slides"][0]["id"], sample_media[:4])
    slide = other["slides"][0]
    panel_id = slide["panels"][0]["id"]
    tray_id = slide["tray"][0]["id"]
    pid = mine["id"]

    calls: list[Callable[[], object]] = [
        lambda: projects.change_slide_layout(conn, pid, slide["id"], "row-2"),
        lambda: projects.update_slide_duration(conn, pid, slide["id"], 3.0),
        lambda: projects.update_panel(conn, pid, panel_id, {"fit": "contain"}),
        lambda: projects.place_media_in_panel(conn, pid, panel_id, None),
        lambda: projects.fill_slide(conn, pid, slide["id"], sample_media[:1]),
        lambda: projects.remove_from_tray(conn, pid, tray_id),
        lambda: projects.duplicate_slide(conn, pid, slide["id"]),
        lambda: projects.delete_slide(conn, pid, slide["id"]),
    ]
    for call in calls:
        with pytest.raises(FileNotFoundError):
            call()
    assert projects.get_project(conn, other["id"]) == other


def test_add_to_open_project(conn: Connection, sample_media: list[int]) -> None:
    p = projects.create_project(conn, "Open Project", kind="slides")
    p = projects.add_to_open_project(conn, p["id"], sample_media)
    assert len(p["slides"]) == 2
    assert _media_of(p, 0) == sample_media[:3]
    assert _media_of(p, 1) == [*sample_media[3:], None]


def test_source_deleted_indicator(conn: Connection, sample_media: list[int]) -> None:
    p = projects.create_project(conn, "Source Deleted Test", kind="slides")
    panel_id = p["slides"][0]["panels"][0]["id"]
    p = projects.place_media_in_panel(conn, p["id"], panel_id, sample_media[0])
    assert p["slides"][0]["panels"][0]["source_deleted"] is False

    conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (sample_media[0],))
    p = projects.get_project(conn, p["id"])
    assert p["slides"][0]["panels"][0]["source_deleted"] is True


def test_custom_layout_storage(conn: Connection) -> None:
    panels: list[projects.Rect] = [
        {"x": 0.0, "y": 0.0, "w": 0.7, "h": 1.0},
        {"x": 0.7, "y": 0.0, "w": 0.3, "h": 1.0},
    ]
    saved = projects.save_custom_layout(conn, "Custom Split 70/30", panels)
    assert saved["name"] == "Custom Split 70/30"
    assert projects.list_custom_layouts(conn)[0]["panels"] == panels

    p = projects.create_project(conn, "Custom", kind="slides")
    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "custom", panels)
    assert p["slides"][0]["custom_layout"] == panels
    assert [pa["geometry"] for pa in p["slides"][0]["panels"]] == panels


def _content(project: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in project.items() if k not in ("updated_at", "history")}


def test_project_delete_and_structural_edits_are_undoable(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Undo Me", kind="slides")
    p = projects.fill_slide(conn, p["id"], p["slides"][0]["id"], sample_media[:4])
    p = projects.add_slide(conn, p["id"], layout_preset="row-2")
    snapshot = projects.get_project(conn, p["id"])

    batch_id = projects.delete_project(conn, p["id"])
    assert actions.get_history(conn)[0]["description"] == "Edit project"
    assert actions.undo_batch(services, batch_id)["restored"] == 1
    assert _content(projects.get_project(conn, p["id"])) == _content(snapshot)

    actions.redo_batch(services, batch_id)
    with pytest.raises(FileNotFoundError):
        projects.get_project(conn, p["id"])
    actions.undo_batch(services, batch_id)

    s1, s2 = (s["id"] for s in snapshot["slides"])
    projects.reorder_slides(conn, p["id"], [s2, s1])
    projects.delete_slide(conn, p["id"], s1)
    actions.undo_last(services)
    actions.undo_last(services)
    assert _content(projects.get_project(conn, p["id"])) == _content(snapshot)


def test_undo_restore_drops_media_deleted_since(services: Services, sample_media: list[int]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Gone", kind="slides")
    p = projects.fill_slide(conn, p["id"], p["slides"][0]["id"], sample_media[:4])
    batch_id = projects.delete_project(conn, p["id"])
    conn.execute("DELETE FROM media WHERE id IN (?, ?)", (sample_media[0], sample_media[3]))

    actions.undo_batch(services, batch_id)
    restored = projects.get_project(conn, p["id"])
    assert _media_of(restored, 0) == [None, *sample_media[1:3]]
    assert restored["slides"][0]["tray"] == []


def test_project_search_field(conn: Connection, sample_media: list[int]) -> None:
    summer = projects.create_project(conn, "Summer reel", kind="slides")
    projects.fill_slide(conn, summer["id"], summer["slides"][0]["id"], sample_media[:2])
    other = projects.create_project(conn, "Summer_reel2", kind="slides")
    projects.fill_slide(conn, other["id"], other["slides"][0]["id"], sample_media[2:3])

    def search(query: str) -> set[int]:
        where, params = compile_query(query, conn)
        rows = conn.execute(f"SELECT m.id FROM media m WHERE {where}", params)
        return {int(r["id"]) for r in rows} & set(sample_media)

    assert search('project:"summer reel"') == set(sample_media[:2])
    assert search("project:summer*") == set(sample_media[:3])
    assert search("project:summer_reel") == set()
    assert search('project != "Summer reel"') == set(sample_media[2:])
    assert search("project:nothing") == set()


def test_projects_api_endpoints(client: TestClient, sample_media: list[int]) -> None:
    res = client.post("/api/projects", json={"name": "API Project", "width": 1920, "height": 1080})
    assert res.status_code == 200
    pid = res.json()["id"]

    res = client.post(f"/api/projects/{pid}/slides", json={"layout_preset": "row-2"})
    assert res.status_code == 200
    assert len(res.json()["slides"]) == 2

    assert client.post(f"/api/projects/{pid}/add-media", json={"media_ids": sample_media[:2]}).status_code == 200

    res = client.get("/api/projects")
    assert res.status_code == 200
    assert any(proj["id"] == pid for proj in res.json())

    res = client.delete(f"/api/projects/{pid}")
    assert res.status_code == 200
    assert client.get(f"/api/projects/{pid}").status_code == 404

    assert client.post("/api/actions/undo", json={"batch_id": res.json()["batch_id"]}).status_code == 200
    assert client.get(f"/api/projects/{pid}").json()["name"] == "API Project"


def test_api_cross_project_ids_are_404(client: TestClient, conn: Connection, sample_media: list[int]) -> None:
    mine = projects.create_project(conn, "Mine", kind="slides")["id"]
    other = projects.create_project(conn, "Other", kind="slides")
    other = projects.fill_slide(conn, other["id"], other["slides"][0]["id"], sample_media[:4])
    sid = other["slides"][0]["id"]
    panel = other["slides"][0]["panels"][0]["id"]
    tray = other["slides"][0]["tray"][0]["id"]

    requests: list[tuple[str, str, dict[str, object] | None]] = [
        ("GET", "/api/projects/999999", None),
        ("PATCH", f"/api/projects/{mine}/slides/{sid}", {}),
        ("PATCH", f"/api/projects/{mine}/slides/999999", {}),
        ("PATCH", f"/api/projects/{mine}/slides/{sid}", {"layout_preset": "row-2"}),
        ("PATCH", f"/api/projects/{mine}/slides/{sid}", {"duration_override": 2.0}),
        ("PATCH", f"/api/projects/{mine}/panels/{panel}", {"fit": "contain"}),
        ("POST", f"/api/projects/{mine}/slides/{sid}/fill", {"media_ids": sample_media[:1]}),
        ("DELETE", f"/api/projects/{mine}/tray/{tray}", None),
        ("POST", f"/api/projects/{mine}/panels/{panel}/swap", {}),
        ("POST", f"/api/projects/{mine}/panels/{panel}/auto-fill", {}),
        ("POST", f"/api/projects/{mine}/auto-place", {"slide_id": sid}),
        ("POST", f"/api/projects/{mine}/auto-place/preview", {"slide_id": sid}),
        ("POST", f"/api/projects/{mine}/reshuffle", {"slide_id": sid}),
        ("PATCH", f"/api/projects/{mine}/panels/{panel}", {"media_id": 999_999}),
        ("DELETE", "/api/projects/999999", None),
    ]
    for method, url, body in requests:
        res = client.request(method, url, json=body)
        assert res.status_code == 404, (method, url, res.text)
    assert projects.get_project(conn, other["id"]) == other


def test_api_rejects_partial_reorder(client: TestClient, conn: Connection) -> None:
    p = projects.add_slide(conn, projects.create_project(conn, "Reorder", kind="slides")["id"])
    first = p["slides"][0]["id"]
    res = client.post(f"/api/projects/{p['id']}/slides/reorder", json={"slide_ids": [first]})
    assert res.status_code == 422


def test_api_validates_enums_and_bounds(client: TestClient, conn: Connection) -> None:
    p = projects.create_project(conn, "Validate", kind="slides")
    pid = p["id"]
    sid = p["slides"][0]["id"]
    panel = p["slides"][0]["panels"][0]["id"]
    bad: list[tuple[str, str, dict[str, object]]] = [
        ("POST", "/api/projects", {"name": ""}),
        ("POST", "/api/projects", {"name": "x", "width": 0}),
        ("POST", "/api/projects", {"name": "x", "default_fit": "stretch"}),
        ("POST", "/api/projects", {"name": "x", "bg_color": "red"}),
        ("PATCH", f"/api/projects/{pid}", {"crossfade": 1.5}),
        ("PATCH", f"/api/projects/{pid}", {"default_image_duration": 0}),
        ("POST", f"/api/projects/{pid}/slides", {"layout_preset": "row-9"}),
        ("POST", f"/api/projects/{pid}/slides", {"layout_preset": "custom"}),
        ("POST", f"/api/projects/{pid}/slides", {"position": -1}),
        ("PATCH", f"/api/projects/{pid}/slides/{sid}", {"duration_override": -2}),
        (
            "PATCH",
            f"/api/projects/{pid}/slides/{sid}",
            {"layout_preset": "custom", "custom_layout": [{"x": 0.6, "y": 0, "w": 0.6, "h": 1}]},
        ),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"fit": "fill"}),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"pick_order": "size"}),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"focal_x": 1.2}),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"rotation": 45}),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"zoom": 0.5}),
        ("PATCH", f"/api/projects/{pid}/panels/{panel}", {"zoom": 6}),
        ("POST", f"/api/projects/{pid}/auto-place", {"slide_id": sid, "scope": "everything"}),
        ("POST", f"/api/projects/{pid}/auto-place", {"slide_id": sid, "scope": "append_n", "count": 0}),
        ("POST", f"/api/projects/{pid}/auto-place", {"slide_id": sid, "scope": "append_n", "count": 10_000}),
        ("POST", f"/api/projects/{pid}/auto-place", {"slide_id": sid, "panel_rules": {"0": {"pick_order": "x"}}}),
        ("POST", "/api/projects/layouts/custom", {"name": "bad", "panels": [{"x": 0, "y": 0, "w": 0, "h": 1}]}),
    ]
    for method, url, body in bad:
        res = client.request(method, url, json=body)
        assert res.status_code == 422, (method, url, body, res.text)
    assert projects.get_project(conn, pid)["slides"][0]["layout_preset"] == "row-3"


def test_project_routes_do_not_bump_library_generation(
    client: TestClient, state: AppState, conn: Connection, sample_media: list[int]
) -> None:
    p = projects.create_project(conn, "Quiet", kind="slides")
    generation = state.generation
    panel = p["slides"][0]["panels"][0]["id"]
    assert client.patch(f"/api/projects/{p['id']}/panels/{panel}", json={"media_id": sample_media[0]}).is_success
    assert client.post("/api/projects", json={"name": "Another"}).is_success
    assert state.generation == generation


def test_migration_0011_normalizes_existing_project_rows(tmp_path: Path) -> None:
    key = SecretKey.generate()
    db = connect(tmp_path / "catalog.db", key)
    for m in load_migrations()[:10]:
        db.executescript(f"BEGIN IMMEDIATE;\n{m.sql}\nPRAGMA user_version = {m.version};\nCOMMIT;")
    db.executescript(
        """
        INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime)
            VALUES (1, 'local', 'a.jpg', 'a.jpg', 'a.jpg', 'image', 'jpg', 0);
        INSERT INTO project (id, name, created_at, updated_at, crossfade)
            VALUES (5, 'old', 1700000000, 1700000001, 3.0), (6, 'new', 1700000000000, 1700000000000, 0.5);
        INSERT INTO slide (id, project_id, position) VALUES (10, 5, 0), (11, 5, 0), (12, 5, 7), (13, 6, 4);
        INSERT INTO panel (slide_id, panel_index, media_id, pick_order, focal_x)
            VALUES (10, 0, 1, 'bogus', 2.0), (10, 0, NULL, 'name', 0.2), (11, 0, NULL, 'random', 0.5);
        INSERT INTO slide_tray (slide_id, media_id, position) VALUES (12, 1, 0);
        INSERT INTO export_job (project_id, format, created_at, updated_at) VALUES (5, 'png', 1, 1);
        INSERT INTO custom_layout (name, panels_json, created_at) VALUES ('c', '[]', 1700000000);
        """
    )
    assert migrate(db, key, tmp_path / "backups") == list(range(11, latest_version() + 1))

    assert [tuple(r) for r in db.execute("SELECT id, crossfade, created_at, updated_at FROM project")] == [
        (5, 1.0, 1700000000000, 1700000001000),
        (6, 0.5, 1700000000000, 1700000000000),
    ]
    assert all(r["uid"] and int(r["published"]) == 0 for r in db.execute("SELECT uid, published FROM project"))
    assert [tuple(r) for r in db.execute("SELECT id, position FROM slide ORDER BY id")] == [
        (10, 0),
        (11, 1),
        (12, 2),
        (13, 0),
    ]
    assert [tuple(r) for r in db.execute("SELECT slide_id, panel_index, pick_order, focal_x FROM panel")] == [
        (10, 0, "random", 1.0),
        (10, 1, "name", 0.2),
        (11, 0, "random", 0.5),
    ]
    assert db.execute("SELECT count(*) FROM slide_tray").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM export_job").fetchone()[0] == 1
    assert db.execute("SELECT created_at FROM custom_layout").fetchone()[0] == 1700000000000
    assert db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'slide'").fetchone()[0] == 13
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(Exception, match="CHECK"):
        db.execute("UPDATE panel SET pick_order = 'size'")

    db.execute("DELETE FROM project WHERE id = 5")
    assert db.execute("SELECT count(*) FROM slide WHERE project_id = 5").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM export_job").fetchone()[0] == 0
    with pytest.raises(Exception, match="UNIQUE"):
        db.execute("INSERT INTO slide (project_id, position) VALUES (6, 0)")
    db.close()


@pytest.fixture
def videos(conn: Connection) -> list[int]:
    return [
        make_media(conn, name=f"clip_{i}.mp4", type="video", duration_ms=10_000 * i, width=1920, height=1080)
        for i in (1, 2)
    ]


def _track(project: dict[str, Any], slide: int = 0, panel: int = 0) -> list[dict[str, Any]]:
    return project["slides"][slide]["panels"][panel]["clips"]


def test_new_projects_default_to_a_single_full_frame_video_track(conn: Connection, client: TestClient) -> None:
    p = projects.create_project(conn, "Movie")
    assert p["kind"] == "video"
    assert p["slides"][0]["layout_preset"] == "full"
    assert [pa["clips"] for pa in p["slides"][0]["panels"]] == [[]]
    assert client.post("/api/projects", json={"name": "Via API"}).json()["kind"] == "video"
    assert client.post("/api/projects", json={"name": "Deck", "kind": "slides"}).json()["kind"] == "slides"


def test_clips_play_back_to_back_and_set_the_scene_length(
    conn: Connection, videos: list[int], sample_media: list[int]
) -> None:
    p = projects.create_project(conn, "Movie", default_image_duration=4.0)
    track = p["slides"][0]["panels"][0]["id"]
    p = projects.add_clips(conn, p["id"], track, [videos[0], sample_media[0], videos[1]])
    assert [(c["start"], c["duration"]) for c in _track(p)] == [(0.0, 10.0), (10.0, 4.0), (14.0, 20.0)]
    assert p["slides"][0]["effective_duration"] == 34.0
    assert p["total_duration"] == 34.0

    first, image, last = (c["id"] for c in _track(p))
    p = projects.update_clip(conn, p["id"], first, {"in_point": 2.5, "out_point": 7.5})
    p = projects.update_clip(conn, p["id"], image, {"duration": 90.0})
    assert [c["duration"] for c in _track(p)] == [5.0, 90.0, 20.0]
    assert p["total_duration"] == 115.0

    p = projects.update_clip(conn, p["id"], last, {"out_point": 999.0})
    assert _track(p)[2]["out_point"] is None
    with pytest.raises(projects.ProjectEditError):
        projects.update_clip(conn, p["id"], first, {"in_point": 7.5})


def test_clips_move_between_tracks_split_and_delete(conn: Connection, videos: list[int]) -> None:
    p = projects.create_project(conn, "Movie")
    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "row-2")
    left, right = (pa["id"] for pa in p["slides"][0]["panels"])
    p = projects.add_clips(conn, p["id"], left, videos)
    a, b = (c["id"] for c in _track(p))
    p = projects.move_clip(conn, p["id"], b, left, 0)
    assert [c["id"] for c in _track(p)] == [b, a]
    p = projects.move_clip(conn, p["id"], b, right, 0)
    assert [c["id"] for c in _track(p, panel=0)] == [a]
    assert [c["id"] for c in _track(p, panel=1)] == [b]
    assert p["slides"][0]["effective_duration"] == 20.0

    p = projects.split_clip(conn, p["id"], b, 5.0)
    halves = _track(p, panel=1)
    assert [(c["in_point"], c["out_point"], c["duration"]) for c in halves] == [(0.0, 5.0, 5.0), (5.0, None, 15.0)]
    p = projects.delete_clip(conn, p["id"], halves[0]["id"])
    assert [c["position"] for c in _track(p, panel=1)] == [0]

    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "full")
    assert [c["media_id"] for c in _track(p)] == [videos[0], videos[1]]


def test_slides_take_images_only(
    conn: Connection, client: TestClient, videos: list[int], sample_media: list[int]
) -> None:
    p = projects.create_project(conn, "Deck", kind="slides")
    panel = p["slides"][0]["panels"][0]["id"]
    with pytest.raises(projects.ProjectEditError):
        projects.update_panel(conn, p["id"], panel, {"media_id": videos[0]})
    with pytest.raises(projects.ProjectEditError):
        projects.fill_slide(conn, p["id"], p["slides"][0]["id"], [sample_media[0], videos[0]])
    res = client.patch(f"/api/projects/{p['id']}/panels/{panel}", json={"media_id": videos[0]})
    assert res.status_code == 422
    assert "images only" in res.json()["detail"]
    assert (
        client.post(
            f"/api/projects/{p['id']}/clips", json={"panel_id": panel, "media_ids": [sample_media[0]]}
        ).status_code
        == 422
    )
    assert projects.get_project(conn, p["id"])["history"] == {"can_undo": False, "can_redo": False}


def test_every_project_edit_is_undoable_from_the_editor(
    conn: Connection, client: TestClient, videos: list[int]
) -> None:
    p = projects.create_project(conn, "Movie")
    pid, track = p["id"], p["slides"][0]["panels"][0]["id"]
    p = client.post(f"/api/projects/{pid}/clips", json={"panel_id": track, "media_ids": videos}).json()
    clip = _track(p)[0]["id"]
    p = client.patch(f"/api/projects/{pid}/clips/{clip}", json={"in_point": 1.0, "out_point": 4.0}).json()
    p = client.patch(f"/api/projects/{pid}", json={"name": "Renamed"}).json()
    assert p["history"] == {"can_undo": True, "can_redo": False}

    p = client.post(f"/api/projects/{pid}/undo").json()["project"]
    assert p["name"] == "Movie"
    p = client.post(f"/api/projects/{pid}/undo").json()["project"]
    assert _track(p)[0]["duration"] == 10.0
    p = client.post(f"/api/projects/{pid}/undo").json()["project"]
    assert _track(p) == []
    assert p["history"] == {"can_undo": False, "can_redo": True}

    p = client.post(f"/api/projects/{pid}/redo").json()["project"]
    p = client.post(f"/api/projects/{pid}/redo").json()["project"]
    assert _track(p)[0]["duration"] == 3.0
    assert p["name"] == "Movie"

    unchanged = client.patch(f"/api/projects/{pid}", json={"name": "Movie"}).json()
    assert unchanged["history"] == {"can_undo": True, "can_redo": True}


def test_project_undo_ignores_other_projects(conn: Connection, client: TestClient) -> None:
    a = projects.create_project(conn, "A")
    b = projects.create_project(conn, "B")
    projects.update_project_settings(conn, a["id"], {"name": "A2"})
    projects.update_project_settings(conn, b["id"], {"name": "B2"})
    assert client.post(f"/api/projects/{a['id']}/undo").json()["project"]["name"] == "A"
    assert projects.get_project(conn, b["id"])["name"] == "B2"


def test_duplicate_project_and_scene_copy_clips(conn: Connection, videos: list[int]) -> None:
    p = projects.create_project(conn, "Movie")
    p = projects.add_clips(conn, p["id"], p["slides"][0]["panels"][0]["id"], videos)
    p = projects.update_clip(conn, p["id"], _track(p)[0]["id"], {"in_point": 3.0})
    p = projects.duplicate_slide(conn, p["id"], p["slides"][0]["id"])
    assert [c["in_point"] for c in _track(p, slide=1)] == [3.0, 0.0]
    copy = projects.duplicate_project(conn, p["id"])
    assert copy["kind"] == "video"
    assert copy["total_duration"] == p["total_duration"] == 54.0


def test_video_project_round_trips_through_drive(conn: Connection, videos: list[int], sample_media: list[int]) -> None:
    p = projects.create_project(conn, "Movie")
    p = projects.add_clips(conn, p["id"], p["slides"][0]["panels"][0]["id"], [videos[0], sample_media[0]])
    p = projects.update_clip(conn, p["id"], _track(p)[0]["id"], {"in_point": 1.0, "muted": True})
    doc = json.loads(export_project(conn, p["id"]))
    conn.execute("DELETE FROM project WHERE id = ?", (p["id"],))
    import_project(conn, json.dumps(doc).encode())
    (summary,) = projects.list_projects(conn)
    restored = projects.get_project(conn, summary["id"])
    assert restored["kind"] == "video"
    assert [(c["media_id"], c["in_point"], c["muted"]) for c in _track(restored)] == [
        (videos[0], 1.0, True),
        (sample_media[0], 0.0, False),
    ]


def test_panel_orientation_persists_undoes_and_round_trips_through_drive(client: TestClient, conn: Connection) -> None:
    p = projects.create_project(conn, "Turned")
    track = p["slides"][0]["panels"][0]
    assert (track["rotation"], track["mirror"], track["zoom"]) == (0, False, 1.0)
    res = client.patch(
        f"/api/projects/{p['id']}/panels/{track['id']}", json={"rotation": 270, "mirror": True, "zoom": 2.5}
    )
    turned = res.json()["slides"][0]["panels"][0]
    assert (turned["rotation"], turned["mirror"], turned["zoom"]) == (270, True, 2.5)

    copy = projects.duplicate_slide(conn, p["id"], p["slides"][0]["id"])["slides"][1]["panels"][0]
    assert (copy["rotation"], copy["mirror"], copy["zoom"]) == (270, True, 2.5)
    client.post(f"/api/projects/{p['id']}/undo")

    doc = json.loads(export_project(conn, p["id"]))
    doc["slides"][0]["panels"][0].update(rotation=33, zoom=40)
    conn.execute("DELETE FROM project WHERE id = ?", (p["id"],))
    import_project(conn, json.dumps(doc).encode())
    (summary,) = projects.list_projects(conn)
    restored = projects.get_project(conn, summary["id"])["slides"][0]["panels"][0]
    assert (restored["rotation"], restored["mirror"], restored["zoom"]) == (0, True, 5.0)


def test_project_search_finds_clip_media(conn: Connection, videos: list[int]) -> None:
    p = projects.create_project(conn, "Road Trip")
    projects.add_clips(conn, p["id"], p["slides"][0]["panels"][0]["id"], [videos[1]])
    where, params = compile_query("project:Road*", conn)
    found = [r["id"] for r in conn.execute(f"SELECT m.id FROM media m WHERE {where}", params)]
    assert found == [videos[1]]


def test_clip_and_panel_media_report_thumbs_only_when_one_exists(
    conn: Connection, videos: list[int], sample_media: list[int]
) -> None:
    conn.execute(
        "INSERT INTO asset (media_id, kind, blob_id, bytes, source_mtime, source_size, created_at) "
        "VALUES (?, 'thumb', 'thumb-blob', 1, 0, 0, 0)",
        (videos[0],),
    )
    movie = projects.create_project(conn, "Movie")
    clips = _track(projects.add_clips(conn, movie["id"], movie["slides"][0]["panels"][0]["id"], videos, None))
    assert [c["media"]["has_thumb"] for c in clips] == [True, False]

    deck = projects.create_project(conn, "Deck", kind="slides")
    filled = projects.fill_slide(conn, deck["id"], deck["slides"][0]["id"], sample_media[:1])
    assert filled["slides"][0]["panels"][0]["media"]["has_thumb"] is False
