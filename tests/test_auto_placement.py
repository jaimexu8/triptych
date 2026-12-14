from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, make_media
from triptych.api.app import create_app
from triptych.catalog.db import Connection, seeded_rank
from triptych.library import actions, auto_place, projects
from triptych.library.auto_place import PanelRule
from triptych.library.projects import PickOrder
from triptych.session import AppState, Services

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
ALL_ORDERS: tuple[PickOrder, ...] = ("random", "name", "date", "duration")


@pytest.fixture
def services(state: AppState) -> Services:
    state.setup(PASSPHRASE)
    return state.services()


@pytest.fixture
def conn(services: Services) -> Connection:
    return services.catalog.conn()


@pytest.fixture
def rich_media(conn: Connection) -> dict[str, list[int]]:
    t_sunset = conn.execute("INSERT INTO tag (name, color) VALUES ('sunset', '#ff5500')").lastrowid
    t_beach = conn.execute("INSERT INTO tag (name, color) VALUES ('beach', '#00aaff')").lastrowid
    t_city = conn.execute("INSERT INTO tag (name, color) VALUES ('city', '#888888')").lastrowid
    ids: dict[str, list[int]] = {"portrait_sunset": [], "landscape_beach": [], "city": []}
    for i in range(1, 4):
        mid = make_media(conn, name=f"sunset_{i}.jpg", width=1000, height=1500, mtime=100 + i)
        conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, t_sunset))
        ids["portrait_sunset"].append(mid)
    for i in range(1, 4):
        mid = make_media(conn, name=f"beach_{i}.jpg", width=1600, height=900, mtime=200 + i)
        conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, t_beach))
        ids["landscape_beach"].append(mid)
    for i in range(1, 3):
        mid = make_media(conn, name=f"city_{i}.jpg", width=1920, height=1080, duration_ms=i * 10000, mtime=300 + i)
        conn.execute("INSERT INTO media_tag (media_id, tag_id) VALUES (?, ?)", (mid, t_city))
        ids["city"].append(mid)
    return ids


def _rules(*rules: tuple[str, PickOrder]) -> dict[int, PanelRule]:
    return {i: PanelRule(rule, order) for i, (rule, order) in enumerate(rules)}


def _slides(project: dict[str, Any]) -> list[list[int | None]]:
    slides: list[dict[str, Any]] = project["slides"]
    return [[pa["media_id"] for pa in s["panels"]] for s in slides]


def _assert_no_duplicates_per_slide(project: dict[str, Any]) -> None:
    for media in _slides(project):
        placed = [m for m in media if m is not None]
        assert len(placed) == len(set(placed)), media


def test_candidates_are_ok_images_only(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    make_media(conn, name="clip.mp4", type="video", width=1920, height=1080, duration_ms=5000)
    make_media(conn, name="archive.zip", type="zip")
    make_media(conn, name="notes.txt", type="other")
    make_media(conn, name="pending.jpg", status="pending")
    make_media(conn, name="gone.jpg", status="missing")
    make_media(conn, name="broken.jpg", status="error")
    expected = {m for group in rich_media.values() for m in group}
    for order in ALL_ORDERS:
        assert set(auto_place.candidate_ids(conn, "", "", order, 7)) == expected


def test_pick_orders_are_sql_ordered(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    beach = rich_media["landscape_beach"]
    assert auto_place.candidate_ids(conn, "tag:beach", "", "name") == beach
    assert auto_place.candidate_ids(conn, "tag:beach", "", "date") == beach[::-1]
    assert auto_place.candidate_ids(conn, "tag:city", "", "duration") == rich_media["city"][::-1]
    seeded = auto_place.candidate_ids(conn, "", "", "random", 42)
    assert seeded == sorted(seeded, key=lambda m: (seeded_rank(m, 42), m))
    assert seeded == auto_place.candidate_ids(conn, "", "", "random", 42)
    assert seeded != auto_place.candidate_ids(conn, "", "", "random", 43)


def test_preview_auto_place(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "AutoPlace Test", kind="slides")
    preview = auto_place.preview_auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        panel_rules=_rules(("is:portrait", "name"), ("tag:city", "duration"), ("tag:beach", "date")),
    )
    assert [m["match_count"] for m in preview["panel_matches"]] == [3, 2, 3]
    assert preview["max_full_slides"] == 2
    assert preview["warnings"] == []


def test_preview_counts_placed_media_and_honors_no_repeats(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Preview Counts", kind="slides")
    p = projects.add_slide(conn, p["id"], layout_preset="row-2")
    sid = p["slides"][0]["id"]
    projects.place_media_in_panel(conn, p["id"], p["slides"][1]["panels"][0]["id"], rich_media["portrait_sunset"][0])
    rules = _rules(("is:portrait", "name"), ("is:portrait", "name"), ("tag:nothing", "name"))

    shared = auto_place.preview_auto_place(conn, p["id"], sid, panel_rules=rules)
    assert [m["available_count"] for m in shared["panel_matches"]] == [2, 2, 0]
    assert shared["max_full_slides"] == 0
    assert shared["warnings"] == ["Panel 3 rule 'tag:nothing' has 0 matching files"]

    two = {0: rules[0], 1: rules[1]}
    projects.change_slide_layout(conn, p["id"], sid, "row-2")
    assert auto_place.preview_auto_place(conn, p["id"], sid, panel_rules=two)["max_full_slides"] == 1
    per_panel = auto_place.preview_auto_place(conn, p["id"], sid, panel_rules=two, shared_pools=False, no_repeats=False)
    assert per_panel["max_full_slides"] == 2


def test_auto_place_current_slide_and_shared_pools(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Shared Pool Test", kind="slides")
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        panel_rules=_rules(("is:portrait", "name"), ("tag:city", "duration"), ("is:portrait", "name")),
    )
    assert result.slides_added == 0
    assert result.warnings == []
    p0, p1, p2 = _slides(result.project)[0]
    assert [p0, p2] == rich_media["portrait_sunset"][:2]
    assert p1 == rich_media["city"][1]


def test_auto_place_append_n_and_no_repeats(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Append N Test", kind="slides")
    for panel, rule in zip(p["slides"][0]["panels"], ("tag:beach", "is:portrait", "tag:beach"), strict=True):
        projects.update_panel(conn, p["id"], panel["id"], {"rule": rule})

    result = auto_place.auto_place(conn, p["id"], p["slides"][0]["id"], scope="append_n", count=2)
    assert result.slides_added == 2
    slides = _slides(result.project)
    assert len(slides) == 3
    placed = [m for s in slides[1:] for m in s if m is not None]
    assert len(placed) == len(set(placed))
    assert result.warnings == ["Panel 3 rule 'tag:beach' matched no available media"]
    assert slides[2][2] is None


def test_append_until_exhausted_stops_when_a_pool_runs_out(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Until Exhausted", kind="slides")
    before = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'slide'").fetchone()[0]
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        scope="append_until_exhausted",
        panel_rules=_rules(("is:portrait", "random"), ("tag:city", "random"), ("tag:beach", "random")),
    )
    assert result.slides_added == 2
    assert result.warnings == []
    assert all(m is not None for s in _slides(result.project)[1:] for m in s)
    after = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'slide'").fetchone()[0]
    assert after - before == 2


def test_append_until_exhausted_stops_before_a_pool_wraps(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Until Wrap", kind="slides")
    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "row-2")
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        scope="append_until_exhausted",
        no_repeats=False,
        panel_rules=_rules(("is:portrait", "name"), ("is:portrait", "name")),
    )
    assert result.slides_added == 1
    assert _slides(result.project)[1] == rich_media["portrait_sunset"][:2]


def test_no_repeats_off_cycles_through_every_match(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Cycle", kind="slides")
    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "row-2")
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        scope="append_n",
        count=3,
        no_repeats=False,
        seed=11,
        panel_rules=_rules(("is:portrait", "random"), ("is:portrait", "random")),
    )
    picks = [m for s in _slides(result.project)[1:] for m in s]
    portraits = set(rich_media["portrait_sunset"])
    assert set(picks[:3]) == portraits
    assert sorted(m for m in picks if m is not None) == sorted([*portraits, *portraits])
    _assert_no_duplicates_per_slide(result.project)


def test_unshared_pools_cycle_per_panel(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Per Panel", kind="slides")
    p = projects.change_slide_layout(conn, p["id"], p["slides"][0]["id"], "row-2")
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        scope="append_n",
        count=3,
        no_repeats=False,
        shared_pools=False,
        panel_rules=_rules(("is:portrait", "name"), ("is:portrait", "name")),
    )
    slides = _slides(result.project)[1:]
    portraits = set(rich_media["portrait_sunset"])
    for column in range(2):
        assert {s[column] for s in slides} == portraits


def test_same_seed_same_result(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    results: list[list[list[int | None]]] = []
    for name in ("A", "B"):
        p = projects.create_project(conn, name, kind="slides")
        result = auto_place.auto_place(
            conn, p["id"], p["slides"][0]["id"], scope="append_n", count=2, seed=1234, no_repeats=False
        )
        assert result.seed == 1234
        results.append(_slides(result.project)[1:])
    assert results[0] == results[1]


_DETERMINISM_SCRIPT = textwrap.dedent(
    """
    import sys, tempfile
    from pathlib import Path
    from triptych.catalog.db import connect
    from triptych.catalog.migrations import migrate
    from triptych.library import auto_place, projects
    from triptych.vault import SecretKey

    tmp = Path(tempfile.mkdtemp())
    key = SecretKey.generate()
    conn = connect(tmp / "c.db", key)
    migrate(conn, key, tmp / "b")
    for i in range(1, 30):
        conn.execute(
            "INSERT INTO media (id, source, rel_path, name, name_key, type, ext, mtime, status) "
            "VALUES (?, 'drive', ?, ?, ?, 'image', 'jpg', 0, 'ok')",
            (i, f"m{i}.jpg", f"m{i}.jpg", f"m{i}.jpg"),
        )
    p = projects.create_project(conn, "D", kind="slides")
    r = auto_place.auto_place(conn, p["id"], p["slides"][0]["id"], scope="append_n", count=4, seed=int(sys.argv[1]))
    print([[pa["media_id"] for pa in s["panels"]] for s in r.project["slides"][1:]])
    """
)


def test_seed_is_deterministic_across_processes(tmp_path: Path) -> None:
    outputs: list[str] = []
    for hash_seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONPATH": str(SERVER_DIR)}
        done = subprocess.run(
            [sys.executable, "-c", _DETERMINISM_SCRIPT, "987"],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        outputs.append(done.stdout)
    assert outputs[0] == outputs[1]
    assert "None" not in outputs[0]


def test_auto_place_keep_manual_picks_and_locks(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Locks Test", kind="slides")
    panel0, panel1, _ = (pa["id"] for pa in p["slides"][0]["panels"])
    manual = rich_media["city"][0]
    projects.place_media_in_panel(conn, p["id"], panel0, manual)
    projects.update_panel(conn, p["id"], panel1, {"locked": True, "media_id": rich_media["city"][1]})

    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        panel_rules=_rules(("is:portrait", "name"), ("is:portrait", "name"), ("tag:beach", "name")),
    )
    s = result.project["slides"][0]
    assert s["panels"][0]["media_id"] == manual
    assert s["panels"][0]["manual_pick"] is True
    assert s["panels"][1]["media_id"] == rich_media["city"][1]
    assert s["panels"][1]["locked"] is True
    assert s["panels"][2]["media_id"] == rich_media["landscape_beach"][0]


def test_rule_matching_nothing_leaves_panel_empty_with_warning(
    conn: Connection, rich_media: dict[str, list[int]]
) -> None:
    p = projects.create_project(conn, "Nothing", kind="slides")
    result = auto_place.auto_place(
        conn,
        p["id"],
        p["slides"][0]["id"],
        panel_rules=_rules(("tag:beach", "name"), ("tag:nope", "name"), ("tag:beach", "name")),
    )
    assert _slides(result.project)[0] == [rich_media["landscape_beach"][0], None, rich_media["landscape_beach"][1]]
    assert result.warnings == ["Panel 2 rule 'tag:nope' matched no available media"]


def test_panel_swap_steps_through_order_skipping_slide_media(
    conn: Connection, rich_media: dict[str, list[int]]
) -> None:
    beach = rich_media["landscape_beach"]
    p = projects.create_project(conn, "Swap Test", kind="slides")
    p0, p1, p2 = (pa["id"] for pa in p["slides"][0]["panels"])
    projects.update_panel(conn, p["id"], p0, {"rule": "tag:beach", "pick_order": "name", "media_id": beach[0]})

    seen = [auto_place.swap_panel_media(conn, p["id"], p0)[1] for _ in range(3)]
    assert seen == [beach[1], beach[2], beach[0]]

    projects.place_media_in_panel(conn, p["id"], p1, beach[1])
    proj, swapped = auto_place.swap_panel_media(conn, p["id"], p0)
    assert swapped == beach[2]
    assert _slides(proj)[0][:2] == [beach[2], beach[1]]

    projects.place_media_in_panel(conn, p["id"], p2, beach[0])
    proj, swapped = auto_place.swap_panel_media(conn, p["id"], p0)
    assert swapped is None
    assert _slides(proj)[0] == [beach[2], beach[1], beach[0]]


def test_reshuffle_keeps_locks_and_never_duplicates(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Reshuffle Test", kind="slides")
    result = auto_place.auto_place(conn, p["id"], p["slides"][0]["id"], scope="append_n", count=2)
    projects.delete_slide(conn, p["id"], p["slides"][0]["id"])
    locked_panel = result.project["slides"][2]["panels"][2]
    projects.update_panel(conn, p["id"], locked_panel["id"], {"locked": True})

    for _ in range(5):
        proj, warnings = auto_place.reshuffle(conn, p["id"])
        assert warnings == []
        assert proj["slides"][1]["panels"][2]["media_id"] == locked_panel["media_id"]
        _assert_no_duplicates_per_slide(proj)
        placed = [m for s in _slides(proj) for m in s if m is not None]
        assert len(placed) == len(set(placed)) == 6


def test_reshuffle_resets_manual_pick_even_when_unfilled(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Manual Reset Test", kind="slides")
    panel0 = p["slides"][0]["panels"][0]["id"]
    projects.place_media_in_panel(conn, p["id"], panel0, rich_media["city"][0])
    projects.update_panel(conn, p["id"], panel0, {"rule": "tag:no_such_tag"})

    proj, warnings = auto_place.reshuffle(conn, p["id"], keep_manual_picks=False)
    refreshed = proj["slides"][0]["panels"][0]
    assert refreshed["media_id"] is None
    assert refreshed["manual_pick"] is False
    assert any("no_such_tag" in w for w in warnings)


def test_auto_fill_empty_panels(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Empty Fill Test", kind="slides")
    p = projects.add_slide(conn, p["id"])
    for slide in p["slides"]:
        for panel in slide["panels"]:
            projects.update_panel(conn, p["id"], panel["id"], {"rule": "tag:beach"})
    projects.place_media_in_panel(conn, p["id"], p["slides"][1]["panels"][0]["id"], rich_media["landscape_beach"][0])

    proj, filled = auto_place.auto_fill_empty_panels(conn, p["id"])
    assert filled == 2
    placed = [m for s in _slides(proj) for m in s if m is not None]
    assert sorted(placed) == sorted(rich_media["landscape_beach"])


def test_auto_fill_panel_replaces_missing_source(conn: Connection, rich_media: dict[str, list[int]]) -> None:
    p = projects.create_project(conn, "Fill One", kind="slides")
    panel = p["slides"][0]["panels"][0]["id"]
    projects.place_media_in_panel(conn, p["id"], panel, rich_media["city"][0])
    conn.execute("UPDATE media SET status = 'missing' WHERE id = ?", (rich_media["city"][0],))
    filled = auto_place.auto_fill_panel(conn, p["id"], panel, rule="tag:city")["slides"][0]["panels"][0]
    assert filled["media_id"] == rich_media["city"][1]
    assert filled["rule"] == "tag:city"


def test_auto_place_run_is_undoable(services: Services, rich_media: dict[str, list[int]]) -> None:
    conn = services.catalog.conn()
    p = projects.create_project(conn, "Undo Run", kind="slides")
    start = projects.get_project(conn, p["id"])
    auto_place.auto_place(conn, p["id"], p["slides"][0]["id"], scope="append_n", count=2)
    actions.undo_last(services)
    restored = projects.get_project(conn, p["id"])
    assert restored["slides"] == start["slides"]


def test_auto_placement_api_routes(state: AppState, services: Services, rich_media: dict[str, list[int]]) -> None:
    client = TestClient(
        create_app(state.config, state), base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token}
    )
    res = client.post("/api/projects", json={"name": "API AutoPlace Test", "kind": "slides"})
    assert res.status_code == 200
    p = res.json()
    pid = p["id"]
    sid = p["slides"][0]["id"]
    pa0_id = p["slides"][0]["panels"][0]["id"]
    rules = {
        "0": {"rule": "is:portrait", "pick_order": "name"},
        "1": {"rule": "tag:beach", "pick_order": "name"},
        "2": {"rule": "tag:city", "pick_order": "name"},
    }

    res = client.post(f"/api/projects/{pid}/auto-place/preview", json={"slide_id": sid, "panel_rules": rules})
    assert res.status_code == 200
    assert res.json()["max_full_slides"] == 2

    res = client.post(f"/api/projects/{pid}/auto-place", json={"slide_id": sid, "panel_rules": rules})
    assert res.status_code == 200
    assert isinstance(res.json()["seed"], int)
    assert res.json()["project"]["slides"][0]["panels"][0]["media_id"] is not None

    res = client.post(f"/api/projects/{pid}/auto-place", json={"slide_id": sid, "panel_rules": rules, "seed": 5})
    assert res.json()["seed"] == 5

    assert client.post(f"/api/projects/{pid}/panels/{pa0_id}/swap", json={}).status_code == 200
    assert client.post(f"/api/projects/{pid}/reshuffle", json={}).status_code == 200
    res = client.post(f"/api/projects/{pid}/panels/{pa0_id}/auto-fill", json={"rule": "is:portrait"})
    assert res.status_code == 200
    assert client.post(f"/api/projects/{pid}/auto-fill-empty", json={}).status_code == 200
