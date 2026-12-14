from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api.app import create_app
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.drive.fake import FakeDrive
from triptych.session import AppState


@pytest.fixture
def state(config: Config, clock: FakeClock, library: Path) -> Generator[AppState]:
    fake = FakeDrive()
    fake.seed(library)
    app_state = AppState(config, clock=clock, start_background=False, drive=fake)
    yield app_state
    app_state.lock()


@pytest.fixture
def api(config: Config, state: AppState) -> Generator[TestClient]:
    with TestClient(create_app(config, state), base_url="http://127.0.0.1") as c:
        assert c.get("/api/enter", params={"t": "test-token"}, follow_redirects=False).status_code == 303
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(state)
        yield c


def media_id(state: AppState, rel: str) -> int:
    row = state.services().catalog.conn().execute("SELECT id FROM media WHERE rel_path = ?", (rel,)).fetchone()
    assert row is not None, rel
    return int(row["id"])


def folder_id(state: AppState, rel: str) -> int:
    row = state.services().catalog.conn().execute("SELECT id FROM folder WHERE rel_path = ?", (rel,)).fetchone()
    assert row is not None, rel
    return int(row["id"])


def important(state: AppState, rel: str) -> tuple[bool, str | None]:
    row = (
        state.services()
        .catalog.conn()
        .execute("SELECT important_effective, important_reason FROM media WHERE rel_path = ?", (rel,))
        .fetchone()
    )
    return bool(row[0]), row[1]


def test_folder_importance_covers_subfolders_and_files_added_later(
    api: TestClient, state: AppState, library: Path
) -> None:
    api.post("/api/folders/important", json={"folder_ids": [folder_id(state, "Trips")], "important": True})
    assert important(state, "Trips/2024/img1.jpg") == (True, "Favorite via folder Trips")

    late_path = library / "Trips/2024/late.jpg"
    fixtures.write_image(late_path, fixtures.ImageSpec("late.jpg", (640, 480)), 3)
    res = api.post(
        f"/api/folders/{folder_id(state, 'Trips/2024')}/upload",
        params={"name": "late.jpg"},
        content=late_path.read_bytes(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert res.status_code == 200
    index_all(state)
    assert important(state, "Trips/2024/late.jpg")[0]


def test_saved_view_marked_important_marks_its_files(api: TestClient, state: AppState) -> None:
    view = api.post("/api/saved-views", json={"name": "Paris", "query": "ext:png", "important": True}).json()
    assert important(state, "Paris/eiffel.png") == (True, "Favorite via saved view Paris")
    assert not important(state, "Paris/louvre.webp")[0]
    listed = api.get("/api/saved-views").json()["views"]
    assert listed[0]["important"] is True

    api.put(f"/api/saved-views/{view['id']}", json={"important": False})
    assert not important(state, "Paris/eiffel.png")[0]


def test_select_all_resolves_to_ids_minus_exceptions(api: TestClient, state: AppState) -> None:
    paris = folder_id(state, "Paris")
    view = {"view": "folder", "folder_id": paris}
    eiffel = media_id(state, "Paris/eiffel.png")
    body = api.post("/api/selection/resolve", json={"view": view, "all": True, "keys": [f"m:{eiffel}"]}).json()
    names = {
        r[0]
        for r in state.services()
        .catalog.conn()
        .execute(f"SELECT name FROM media WHERE id IN ({','.join(str(i) for i in body['media_ids'])})")
    }
    assert names == {"louvre.webp", "cafe.gif", "night.heic"}
    assert body["folder_ids"] == []

    explicit = api.post("/api/selection/resolve", json={"view": view, "keys": [f"m:{eiffel}", "f:99999"]}).json()
    assert explicit == {"media_ids": [eiffel], "folder_ids": []}


def test_tag_state_of_a_selection(api: TestClient, state: AppState) -> None:
    a, b = media_id(state, "Paris/eiffel.png"), media_id(state, "Paris/cafe.gif")
    keep = api.post("/api/tags", json={"name": "Keep"}).json()["id"]
    maybe = api.post("/api/tags", json={"name": "Maybe"}).json()["id"]
    api.post("/api/tags/bulk", json={"media_ids": [a, b], "tag_id": keep, "action": "assign"})
    api.post("/api/tags/bulk", json={"media_ids": [a], "tag_id": maybe, "action": "assign"})

    body = api.post("/api/tags/state", json={"media_ids": [a, b]}).json()
    assert body == {"all": [keep], "some": [maybe]}


def test_copy_and_undo_copy(api: TestClient, state: AppState, library: Path) -> None:
    src = media_id(state, "Paris/eiffel.png")
    paris = folder_id(state, "Paris")
    body = {"media_ids": [src], "folder_ids": [folder_id(state, "Family/Bob")], "target_folder_id": paris}
    copied = api.post("/api/actions/copy", json=body).json()
    assert copied["copied_count"] == 2
    assert media_id(state, "Paris/eiffel.png")
    hike_copy = media_id(state, "Paris/Bob/hike.jpg")
    index_all(state)
    assert api.get(f"/api/media/{hike_copy}/file").content == (library / "Family/Bob/hike.jpg").read_bytes()

    again = api.post("/api/actions/copy", json={"media_ids": [src], "target_folder_id": paris}).json()
    assert again["copied_count"] == 1
    assert media_id(state, "Paris/eiffel copy.png")

    api.post("/api/actions/undo")
    api.post("/api/actions/undo")
    visible = api.get("/api/browse", params={"view": "folder", "folder_id": paris}).json()
    assert sorted(i["name"] for i in visible["items"]) == ["cafe.gif", "eiffel.png", "louvre.webp", "night.heic"]

    index_all(state)
    api.post("/api/actions/redo")
    restored = api.get("/api/browse", params={"view": "folder", "folder_id": paris}).json()
    assert "Bob" in [i["name"] for i in restored["items"]]


def test_quit_clears_undo_history(api: TestClient, state: AppState) -> None:
    api.post("/api/actions/rename", json={"media_id": media_id(state, "square.png"), "new_name": "sq"})
    assert api.get("/api/actions/history").json()["batches"]
    assert api.post("/api/quit").status_code == 204
    assert api.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    assert api.get("/api/actions/history").json()["batches"] == []


def test_a_folder_cannot_go_inside_itself(api: TestClient, state: AppState) -> None:
    trips = folder_id(state, "Trips")
    body = {"folder_ids": [trips], "target_folder_id": folder_id(state, "Trips/2024")}
    assert api.post("/api/actions/copy", json=body).status_code == 400
    assert api.post("/api/actions/move", json=body).status_code == 400
    assert api.post("/api/actions/copy", json={**body, "target_folder_id": trips}).status_code == 400


def test_batch_rename_preview_flags_collisions_and_apply_refuses_them(api: TestClient, state: AppState) -> None:
    ids = [media_id(state, f"Trips/2023/beach_{n}.jpg") for n in (1, 2, 3)]
    body = {"media_ids": ids, "pattern": "shot_{n:02}", "start_index": 10, "step": 5}
    preview = api.post("/api/actions/batch-rename/preview", json=body).json()["previews"]
    assert [(p["old_name"], p["new_name"], p["valid"]) for p in preview] == [
        ("beach_1.jpg", "shot_10.jpg", True),
        ("beach_2.jpg", "shot_15.jpg", True),
        ("beach_3.jpg", "shot_20.jpg", True),
    ]

    clash = api.post("/api/actions/batch-rename/preview", json={"media_ids": ids, "pattern": "same"}).json()["previews"]
    assert [p["valid"] for p in clash] == [True, False, False]
    assert clash[1]["error"]
    taken = api.post("/api/actions/batch-rename/preview", json={"media_ids": ids[:1], "pattern": "beach_4"}).json()[
        "previews"
    ]
    assert taken[0]["valid"] is False

    refused = api.post("/api/actions/batch-rename", json={"media_ids": ids, "pattern": "same"})
    assert refused.status_code == 400
    assert media_id(state, "Trips/2023/beach_1.jpg")

    applied = api.post("/api/actions/batch-rename", json=body).json()
    assert applied["renamed_count"] == 3
    assert media_id(state, "Trips/2023/shot_20.jpg")


def test_errors_carry_the_server_reason(api: TestClient, state: AppState) -> None:
    res = api.post(
        "/api/actions/rename", json={"media_id": media_id(state, "Trips/2023/beach_1.jpg"), "new_name": "beach_2"}
    )
    assert res.status_code == 400
    assert "already exists" in res.json()["detail"]


def test_nested_tags_are_listed(api: TestClient) -> None:
    people = api.post("/api/tags", json={"name": "People"}).json()["id"]
    api.post("/api/tags", json={"name": "Family", "parent_id": people, "exclusive": True})
    api.post("/api/tags", json={"name": "Alice", "parent_id": people})
    listed = api.get("/api/tags").json()["tags"]
    by_name = {t["name"]: t for t in listed}
    assert by_name["People"]["parent_id"] is None
    assert by_name["Family"]["parent_id"] == people
    assert by_name["Family"]["exclusive"] is True
    assert by_name["Alice"]["parent_id"] == people
    assert by_name["Alice"]["path"] == "People/Alice"


def test_creating_a_tag_returns_the_tag(api: TestClient) -> None:
    created = api.post("/api/tags", json={"name": "Portfolio", "implies_important": True}).json()
    assert created["name"] == "Portfolio"
    assert created["path"] == "Portfolio"
    assert created["implies_important"] is True
    assert created["direct_count"] == 0
    assert created["total_count"] == 0


def test_tag_names_are_globally_unique(api: TestClient) -> None:
    assert api.post("/api/tags", json={"name": "Keep"}).status_code == 201
    assert api.post("/api/tags", json={"name": "keep "}).status_code == 409
    people = api.post("/api/tags", json={"name": "People"}).json()["id"]
    assert api.post("/api/tags", json={"name": "People"}).status_code == 409
    alice = api.post("/api/tags", json={"name": "Alice", "parent_id": people}).json()["id"]
    assert api.post("/api/tags", json={"name": "Alice"}).status_code == 409
    assert api.patch(f"/api/tags/{alice}", json={"parent_id": 0}).status_code == 200
    assert api.patch(f"/api/tags/{alice}", json={"name": "Keep"}).status_code == 409


def test_a_tag_cannot_become_its_own_ancestor(api: TestClient) -> None:
    a = api.post("/api/tags", json={"name": "A"}).json()["id"]
    b = api.post("/api/tags", json={"name": "B", "parent_id": a}).json()["id"]
    assert api.patch(f"/api/tags/{a}", json={"parent_id": b}).status_code == 400
    assert api.patch(f"/api/tags/{a}", json={"parent_id": a}).status_code == 400
    assert api.patch(f"/api/tags/{b}", json={"parent_id": 0}).status_code == 200
