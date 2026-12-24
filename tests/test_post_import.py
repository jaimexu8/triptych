from __future__ import annotations

import logging
import re
import socket
import time
from collections.abc import Callable, Generator
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api.app import create_app
from triptych.config import Config
from triptych.devtools.post_site import POST_ID, FakePostServer, running
from triptych.drive.fake import FakeDrive
from triptych.library import archiving, post_client, post_import
from triptych.library import pace as pace_module
from triptych.library.import_sources import url_hash
from triptych.library.pace import Pace, Paces
from triptych.library.post_client import PostClient
from triptych.library.post_import import file_name, read_link
from triptych.library.post_page import PostError, read_post
from triptych.library.post_site import GallerySite, ImportSites, PostLink, PostSite
from triptych.session import AppState

FOLDER = f"Harbour day night [{POST_ID}]"
FILES = ["001_dawn.png", "002_clip_hd.png", "003_dusk.png"]
LINK = f"http://127.0.0.1/post/{POST_ID}"
SITE = PostSite("https://www.example.com", "/post/", "post-", "post-title", "post-item", "post-photo")
ENV = {
    "TRIPTYCH_IMPORT_SITE": "https://www.example.com/",
    "TRIPTYCH_IMPORT_POST_PATH": "post",
    "TRIPTYCH_IMPORT_POST_ID_PREFIX": "post-",
    "TRIPTYCH_IMPORT_TITLE_CLASS": "post-title",
    "TRIPTYCH_IMPORT_GROUP_CLASS": "post-item",
    "TRIPTYCH_IMPORT_PHOTO_CLASS": "post-photo",
}
GALLERY = GallerySite(
    "https://www.gallery.test",
    "player",
    "profile-name",
    "/api/{name}/{page}",
    "items",
    "path",
    delay_s=15.0,
    file_delay_s=1.0,
)
GALLERY_ENV = {
    "TRIPTYCH_IMPORT_GALLERY_SITE": "https://www.gallery.test",
    "TRIPTYCH_IMPORT_GALLERY_PLAYER_CLASS": "player",
    "TRIPTYCH_IMPORT_GALLERY_PROFILE_CLASS": "profile-name",
    "TRIPTYCH_IMPORT_GALLERY_LISTING": "api/{name}/{page}",
    "TRIPTYCH_IMPORT_GALLERY_LIST_KEY": "items",
    "TRIPTYCH_IMPORT_GALLERY_FILE_KEY": "path",
}
PROFILE_FOLDER = "Walks 2026 [Harbour-Walks]"


@pytest.fixture
def web() -> Generator[FakePostServer]:
    with running() as server:
        yield server


@pytest.fixture
def app(config: Config, clock: FakeClock, library: Path, web: FakePostServer) -> Generator[tuple[TestClient, AppState]]:
    drive = FakeDrive()
    drive.seed(library)
    config = replace(config, import_sites=web.sites)
    st = AppState(config, clock=clock, start_background=False, drive=drive)
    with TestClient(
        create_app(config, st), base_url="http://127.0.0.1", cookies={"triptych_session": "test-token"}
    ) as c:
        assert c.post("/api/setup", json={"passphrase": PASSPHRASE}).status_code == 204
        index_all(st)
        yield c, st
    st.lock()


def _import(app: tuple[TestClient, AppState], *links: str) -> dict[str, Any]:
    client, state = app
    response = client.post("/api/imports", json={"links": list(links or [LINK])})
    assert response.status_code == 202, response.text
    state.services().work.drain()
    return client.get(f"/api/jobs/{response.json()['job']['id']}").json()


def _tree(state: AppState) -> list[str]:
    rows = (
        state.services()
        .catalog.conn()
        .execute("SELECT rel_path FROM media WHERE status = 'ok' AND rel_path LIKE 'Imports/%' ORDER BY rel_path")
    )
    return [str(r["rel_path"]) for r in rows]


def test_env_is_optional_but_must_be_complete() -> None:
    assert PostSite.from_env({}) is None
    assert PostSite.from_env(dict.fromkeys(ENV, "")) is None
    assert PostSite.from_env(ENV) == SITE
    with pytest.raises(SystemExit, match="TRIPTYCH_IMPORT_GROUP_CLASS"):
        PostSite.from_env({**ENV, "TRIPTYCH_IMPORT_GROUP_CLASS": ""})


def test_each_site_is_off_until_it_has_an_address() -> None:
    assert ImportSites.from_env({**ENV, **GALLERY_ENV}) == ImportSites(SITE, GALLERY)
    without_address = {**GALLERY_ENV, "TRIPTYCH_IMPORT_GALLERY_SITE": ""}
    assert ImportSites.from_env({**ENV, **without_address}) == ImportSites(SITE)
    assert not ImportSites.from_env(without_address).enabled
    with pytest.raises(SystemExit, match="GALLERY_LISTING must contain"):
        GallerySite.from_env({**GALLERY_ENV, "TRIPTYCH_IMPORT_GALLERY_LISTING": "/api"})


@pytest.mark.parametrize(
    "link",
    [
        "https://www.example.com/post/aB3",
        "http://example.com/post/aB3/",
        "de.example.com/post/aB3?x=1#top",
        "  https://example.com/post/aB3 ",
    ],
)
def test_post_links_are_recognised(link: str) -> None:
    expected = PostLink(SITE, "aB3", "https://www.example.com/post/aB3")
    assert ImportSites(SITE, GALLERY).links([link, ""]) == [expected]


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/user/aB3",
        "https://example.com/post/",
        "https://example.com/post/aB3/../../x",
        "https://notexample.com/post/aB3",
        "https://example.com.evil.test/post/aB3",
        "file://example.com/post/aB3",
    ],
)
def test_other_links_are_refused(link: str) -> None:
    with pytest.raises(ValueError, match="Link 1 is not a link to a post"):
        ImportSites(SITE).links([link])


def test_gallery_links_are_recognised_by_their_site() -> None:
    sites = ImportSites(SITE, GALLERY)
    [link] = sites.links(["http://gallery.test/view/b%2Fc d/?t=1#top", "www.gallery.test/view/b%2Fc d/?t=1"])
    assert link == PostLink(GALLERY, "b-c-d", "https://www.gallery.test/view/b%2Fc d/?t=1")
    for other in ("https://gallery.test/", "https://gallery.test.evil.test/a"):
        with pytest.raises(ValueError, match="Link 1 is not a link to a post"):
            sites.links([other])


def test_page_without_the_post_or_without_media_is_an_error() -> None:
    with pytest.raises(PostError, match="deleted or need a login"):
        read_post(SITE, PostLink(SITE, "gone", SITE.origin), "<h1>Log in</h1>")
    with pytest.raises(PostError, match="no photos or videos"):
        read_post(SITE, PostLink(SITE, "x", SITE.origin), '<div id="post-x"></div>')


def test_import_saves_only_the_main_post_at_best_quality(app: tuple[TestClient, AppState], web: FakePostServer) -> None:
    client, state = app
    assert client.get("/api/imports").json() == {"enabled": True}

    job = _import(app)

    assert job["status"] == "completed"
    assert job["result"] == {"folders": [FOLDER], "imported": 3, "skipped": 0, "failed": []}
    assert (job["done"], job["total"]) == (3, 3)
    assert _tree(state) == [f"Imports/{FOLDER}/{name}" for name in FILES]
    assert {referer for _, referer in web.requests} == {f"{web.site.origin}/"}
    index_all(state)
    assert _tree(state) == [f"Imports/{FOLDER}/{name}" for name in FILES]


def test_undo_and_redo_cover_the_whole_import(app: tuple[TestClient, AppState]) -> None:
    client, state = app
    job = _import(app)
    conn = state.services().catalog.conn()

    assert client.post("/api/actions/undo", json={"batch_id": job["batch_id"]}).json()["skipped"] == []
    assert _tree(state) == []
    assert conn.execute("SELECT 1 FROM folder WHERE name = ?", (FOLDER,)).fetchone() is None

    assert client.post("/api/actions/redo").json()["skipped"] == []
    folder = conn.execute("SELECT id FROM folder WHERE name = ?", (FOLDER,)).fetchone()["id"]
    names = [r["name"] for r in conn.execute("SELECT name FROM media WHERE folder_id = ? ORDER BY name", (folder,))]
    assert names == FILES
    assert len(_tree(state)) == 3


def test_importing_again_adds_only_what_is_missing(app: tuple[TestClient, AppState], web: FakePostServer) -> None:
    client, state = app
    web.broken.add("/media/dusk.png")
    first = _import(app)
    assert first["status"] == "completed"
    assert first["result"]["imported"] == 2
    assert first["result"]["failed"] == ["Link 1, file 3: the site answered with error 404"]

    web.broken.clear()
    web.requests.clear()
    web.pages[f"/post/{POST_ID}"] = web.pages[f"/post/{POST_ID}"].replace("Harbour", "Renamed")
    second = _import(app)
    assert second["result"]["imported"] == 1
    assert second["result"]["skipped"] == 2
    assert [path for path, _ in web.requests] == [f"/post/{POST_ID}", "/media/dusk.png"]
    assert _tree(state) == [f"Imports/{FOLDER}/{name}" for name in FILES]

    client.put("/api/settings", json={"import_folder": "Elsewhere"})
    third = _import(app)
    assert (third["result"]["imported"], third["result"]["skipped"]) == (0, 3)
    conn = state.services().catalog.conn()
    assert conn.execute("SELECT count(*) FROM folder WHERE name LIKE '%[Demo1]'").fetchone()[0] == 1


def test_one_bad_link_does_not_stop_the_others(app: tuple[TestClient, AppState]) -> None:
    job = _import(app, "http://127.0.0.1/post/Missing", LINK, LINK)
    assert job["result"]["imported"] == 3
    assert job["result"]["failed"] == ["Link 1: the site answered with error 404"]


def test_downloads_stay_on_the_site_and_must_be_complete(web: FakePostServer) -> None:
    client = PostClient(web.site, Event())
    web.redirects["/media/away.png"] = "http://localhost:1/secret"
    web.redirects["/media/loop.png"] = "/media/loop.png"
    web.redirects["/media/moved.png"] = "/media/dawn.png"
    web.truncated.add("/media/half.png")
    origin = web.site.origin

    assert client.file(f"{origin}/media/moved.png") == client.file(f"{origin}/media/dawn.png")
    for name, reason in {
        "media/away.png": "outside the configured site",
        "media/loop.png": "too many times",
        "media/half.png": "cut off",
        f"post/{POST_ID}": "a web page instead",
    }.items():
        with pytest.raises(PostError, match=reason):
            client.file(f"{origin}/{name}")


def test_a_profile_saves_every_listed_file_and_again_only_new_ones(
    app: tuple[TestClient, AppState], web: FakePostServer
) -> None:
    _, state = app
    job = _import(app, "http://127.0.0.1/walks")
    assert job["result"] == {"folders": [PROFILE_FOLDER], "imported": 3, "skipped": 0, "failed": []}
    names = ["1_old.png", "2_reel.png", "3_new one.png"]
    assert _tree(state) == [f"Imports/{PROFILE_FOLDER}/{name}" for name in names]

    web.listing[0].insert(0, "media/newest.png")
    web.requests.clear()
    again = _import(app, "http://127.0.0.1/walks")
    assert (again["result"]["imported"], again["result"]["skipped"]) == (1, 3)
    assert f"Imports/{PROFILE_FOLDER}/4_newest.png" in _tree(state)
    assert "/media/old.png" not in [path for path, _ in web.requests]


@pytest.mark.parametrize("link", [LINK, "http://127.0.0.1/walks"])
def test_moved_and_renamed_files_are_recognised_without_downloading(
    app: tuple[TestClient, AppState], web: FakePostServer, link: str
) -> None:
    client, state = app
    assert _import(app, link)["result"]["imported"] == 3
    root = state.services().catalog.conn().execute("SELECT id FROM folder WHERE parent_id IS NULL").fetchone()["id"]
    ids = [
        int(row["id"])
        for row in state.services().catalog.conn().execute("SELECT id FROM media WHERE rel_path LIKE 'Imports/%'")
    ]
    moved = client.post("/api/actions/move", json={"media_ids": ids, "folder_ids": [], "target_folder_id": root})
    assert moved.status_code == 200, moved.text
    for number, media_id in enumerate(ids):
        renamed = client.post("/api/actions/rename", json={"media_id": media_id, "new_name": f"mine {number}.png"})
        assert renamed.status_code == 200, renamed.text
    index_all(state)
    assert _tree(state) == []

    web.downloads.clear()
    again = _import(app, link)
    assert (again["result"]["imported"], again["result"]["skipped"]) == (0, 3)
    assert web.downloads == []


def test_moving_the_whole_import_folder_does_not_bring_it_back(
    app: tuple[TestClient, AppState], web: FakePostServer
) -> None:
    client, state = app
    _import(app)
    conn = state.services().catalog.conn()
    folder = conn.execute("SELECT id FROM folder WHERE name = 'Imports'").fetchone()["id"]
    client.post("/api/actions/rename", json={"folder_id": folder, "new_name": "Kept"})
    web.downloads.clear()
    assert _import(app)["result"]["skipped"] == 3
    assert web.downloads == []
    assert conn.execute("SELECT 1 FROM folder WHERE name = 'Imports'").fetchone() is None


def test_a_file_seen_through_another_link_is_not_downloaded_twice(
    app: tuple[TestClient, AppState], web: FakePostServer
) -> None:
    web.listing = [["media/pier.png?token=new"]]
    _import(app, "http://127.0.0.1/clip/43")
    web.downloads.clear()
    job = _import(app, "http://127.0.0.1/walks")
    assert (job["result"]["imported"], job["result"]["skipped"]) == (0, 1)
    assert web.downloads == []


def test_files_imported_before_sources_were_kept_are_learned_in_place(
    app: tuple[TestClient, AppState], web: FakePostServer
) -> None:
    client, state = app
    _import(app)
    conn = state.services().catalog.conn()
    conn.execute("DELETE FROM import_source")
    conn.commit()
    _import(app)
    media_id = conn.execute("SELECT id FROM media WHERE name = '001_dawn.png'").fetchone()["id"]
    client.post("/api/actions/rename", json={"media_id": media_id, "new_name": "mine.png"})
    web.downloads.clear()
    assert _import(app)["result"]["skipped"] == 3
    assert web.downloads == []


def test_undone_imports_can_be_imported_again(app: tuple[TestClient, AppState]) -> None:
    client, _ = app
    job = _import(app)
    client.post("/api/actions/undo", json={"batch_id": job["batch_id"]})
    assert _import(app)["result"]["imported"] == 3


def test_only_a_fingerprint_of_the_address_is_kept(app: tuple[TestClient, AppState]) -> None:
    _, state = app
    _import(app)
    rows = [tuple(row) for row in state.services().catalog.conn().execute("SELECT url_hash FROM import_source")]
    assert len(rows) == 3
    assert all(re.fullmatch(r"[0-9a-f]{64}", str(value)) for (value,) in rows)


def test_addresses_that_name_the_file_in_the_query_stay_distinct() -> None:
    base = "https://files.gallery.test"
    assert url_hash(f"{base}/a.mp4?token=1") == url_hash(f"{base}/a.mp4?token=2#t")
    assert url_hash(f"{base}/get?id=1") != url_hash(f"{base}/get?id=2")
    assert url_hash(f"{base}/a.mp4") != url_hash("https://small.gallery.test/a.mp4")


def test_finding_the_file_host_works_without_head_requests(web: FakePostServer) -> None:
    web.refuses_head = True
    assert len(_read(web, web.gallery, "/walks")) == 3


def test_a_gallery_post_saves_the_one_file_in_its_player(app: tuple[TestClient, AppState]) -> None:
    _, state = app
    job = _import(app, "http://127.0.0.1/clip/42", "http://127.0.0.1/clip/43", LINK)
    assert job["result"]["failed"] == []
    assert [path for path in _tree(state) if FOLDER not in path] == [
        "Imports/Low tide [42]/001_tide_hd.png",
        "Imports/Pier [43]/001_pier.png",
    ]
    assert len(_tree(state)) == 5


def _read(web: FakePostServer, site: GallerySite, path: str) -> list[str]:
    [link] = ImportSites(gallery=site).links([f"{site.origin}{path}"])
    return [file_name(media) for media in read_link(link, PostClient(site, Event())).media]


@pytest.mark.parametrize("first_page", [0, 1])
def test_listing_may_count_pages_from_zero_or_one(web: FakePostServer, first_page: int) -> None:
    web.first_page = first_page
    assert _read(web, web.gallery, "/walks") == ["3_new one.png", "2_reel.png", "1_old.png"]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("walks", ["/media/new one.png", "/media/old.png", "/media/reel.png"]),
        ("clip/42", ["/media/tide_hd.png"]),
        ("clip/43", ["/media/pier.png"]),
    ],
)
def test_adverts_and_suggested_media_are_never_downloaded(
    app: tuple[TestClient, AppState], web: FakePostServer, path: str, expected: list[str]
) -> None:
    job = _import(app, f"http://127.0.0.1/{path}")
    assert job["result"]["failed"] == []
    assert sorted(unquote(download) for download in web.downloads) == expected


def test_a_pace_spaces_requests_and_backs_off() -> None:
    now = 100.0
    waits: list[float] = []

    class Stop(Event):
        def wait(self, timeout: float | None = None) -> bool:
            nonlocal now
            assert timeout is not None
            waits.append(timeout)
            now += timeout
            return False

    pace = Pace(2.0, clock=lambda: now)
    stop = Stop()
    assert all(pace.wait(stop) for _ in range(3))
    assert waits == [2.0, 2.0]
    pace.back_off(60.0)
    assert pace.wait(stop) and pace.wait(stop)
    assert waits[2:] == [60.0, 4.0]
    for _ in range(10):
        pace.back_off(0.0)
    assert pace.gap_s == 30.0
    stop.set()
    assert not pace.wait(stop)


@pytest.mark.parametrize("answered", [0, 3, 7])
def test_an_import_pauses_when_the_site_checks_the_browser_and_then_continues(
    app: tuple[TestClient, AppState], web: FakePostServer, monkeypatch: pytest.MonkeyPatch, answered: int
) -> None:
    monkeypatch.setattr(post_client, "PAUSES_S", (0.01, 0.01, 0.01))
    monkeypatch.setattr(pace_module, "FIRST_GAP_S", 0.01)
    web.checks_browser_after, web.checks_left = answered, 3
    job = _import(app, "http://127.0.0.1/walks")
    assert (job["status"], job["result"]["imported"], job["result"]["failed"]) == ("completed", 3, [])
    assert (web.checks_left, job["paused"]) == (0, False)


def test_an_import_stops_when_the_site_keeps_refusing_and_later_continues(
    app: tuple[TestClient, AppState], web: FakePostServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(post_client, "PAUSES_S", (0.01, 0.01, 0.01))
    monkeypatch.setattr(pace_module, "FIRST_GAP_S", 0.01)
    _read(web, web.gallery, "/walks")
    web.checks_browser_after, web.checks_left = 2 * len(web.requests) + 1, 1000
    job = _import(app, "http://127.0.0.1/walks")
    assert job["status"] == "failed"
    assert "too fast" in job["error"]
    assert (job["result"]["imported"], job["result"]["failed"]) == (1, [])
    assert web.checks_left == 1000 - 4

    web.checks_left = 0
    again = _import(app, "http://127.0.0.1/walks")
    assert (again["result"]["imported"], again["result"]["skipped"]) == (2, 1)


def _unfinished(state: AppState) -> int:
    return int(state.services().catalog.conn().execute("SELECT count(*) FROM pending_import").fetchone()[0])


def _reopen(state: AppState) -> list[dict[str, Any]]:
    state.lock()
    state.unlock(PASSPHRASE)
    return post_import.resume_imports(state.services(), state.config.import_sites)


def _finish(state: AppState, job: dict[str, Any]) -> dict[str, Any]:
    services = state.services()
    services.work.drain()
    assert services.batch_jobs is not None
    finished = services.batch_jobs.get(job["id"])
    assert finished is not None
    return finished


def test_an_import_cut_off_by_locking_continues_after_unlock(
    app: tuple[TestClient, AppState], web: FakePostServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state = app
    original = PostClient.file

    def lock_after_first(self: PostClient, url: str) -> bytes:
        services = state.services()
        services.stopping.set()
        assert services.batch_jobs is not None
        services.batch_jobs.cancel_all()
        return original(self, url)

    with monkeypatch.context() as patch:
        patch.setattr(PostClient, "file", lock_after_first)
        client.post("/api/imports", json={"links": ["http://127.0.0.1/walks"]})
        state.services().work.drain()
    assert _unfinished(state) == 1

    [job] = _reopen(state)
    assert job["resumed"] is True
    web.downloads.clear()
    finished = _finish(state, job)
    result = finished["result"]
    assert (finished["status"], result["imported"] + result["skipped"], result["failed"]) == ("completed", 3, [])
    assert len(web.downloads) == result["imported"]
    assert len(_tree(state)) == 3
    assert _unfinished(state) == 0
    assert _reopen(state) == []


def test_unlocking_continues_an_import_by_itself(
    config: Config, clock: FakeClock, library: Path, web: FakePostServer
) -> None:
    drive = FakeDrive()
    drive.seed(library)
    web.listing = [[f"media/{number}.png" for number in range(12)]]
    slow = replace(web.gallery, delay_s=0.1)
    state = AppState(
        replace(config, import_sites=ImportSites(gallery=slow)), clock=clock, start_background=True, drive=drive
    )

    def wait_for(done: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 30
        while not done():
            assert time.monotonic() < deadline
            time.sleep(0.02)

    def indexed() -> bool:
        try:
            archiving.drive_root_folder(state.services().catalog.conn())
        except ValueError:
            return False
        return True

    try:
        state.setup(PASSPHRASE)
        wait_for(indexed)
        post_import.enqueue_import(state.services(), ImportSites(gallery=slow).links([f"{slow.origin}/walks"]))
        wait_for(lambda: len(web.downloads) >= 3)
        state.lock()
        saved = len(web.downloads)
        assert saved < 12

        state.unlock(PASSPHRASE)
        assert _unfinished(state) == 1
        wait_for(lambda: _unfinished(state) == 0)
        assert len(_tree(state)) == 12
        assert len(web.downloads) <= 13
    finally:
        state.lock()


def test_a_queued_import_starts_after_unlock_in_the_folder_chosen_for_it(app: tuple[TestClient, AppState]) -> None:
    client, state = app
    client.post("/api/imports", json={"links": [LINK]})
    client.post("/api/imports", json={"links": [LINK]})
    assert _unfinished(state) == 1
    state.lock()
    state.unlock(PASSPHRASE)
    state.services().settings["import_folder"] = "Elsewhere"
    [job] = post_import.resume_imports(state.services(), state.config.import_sites)
    assert _finish(state, job)["result"]["imported"] == 3
    assert len(_tree(state)) == 3


def test_finished_and_cancelled_imports_are_forgotten(app: tuple[TestClient, AppState], web: FakePostServer) -> None:
    client, state = app
    _import(app)
    web.broken.add("/media/tide_hd.png")
    assert _import(app, "http://127.0.0.1/clip/42")["result"]["failed"]
    assert _unfinished(state) == 0
    job = client.post("/api/imports", json={"links": [LINK]}).json()["job"]
    assert _unfinished(state) == 1
    client.post(f"/api/jobs/{job['id']}/cancel")
    assert _unfinished(state) == 0
    assert _reopen(state) == []


def test_an_import_the_site_blocked_is_tried_again_after_unlock(
    app: tuple[TestClient, AppState], web: FakePostServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, state = app
    monkeypatch.setattr(post_client, "PAUSES_S", ())
    web.checks_browser_after, web.checks_left = 0, 1
    assert _import(app, "http://127.0.0.1/walks")["status"] == "failed"
    [job] = _reopen(state)
    assert _finish(state, job)["result"]["imported"] == 3
    assert _unfinished(state) == 0


def test_unlocking_works_when_an_unfinished_import_cannot_continue(app: tuple[TestClient, AppState]) -> None:
    client, state = app
    client.post("/api/imports", json={"links": [LINK]})
    state.lock()
    state.unlock(PASSPHRASE)
    assert post_import.resume_imports(state.services(), ImportSites()) == []
    assert _unfinished(state) == 1
    state.disconnect_drive()
    assert _unfinished(state) == 0


def test_cancelling_ends_a_pause_at_once(web: FakePostServer) -> None:
    web.checks_browser_after, web.checks_left = 0, 1000
    stop = Event()
    pauses: list[bool] = []

    def cancel(paused: bool) -> None:
        pauses.append(paused)
        stop.set()

    started = time.monotonic()
    with pytest.raises(post_client.ImportStoppedError):
        PostClient(web.gallery, stop, on_pause=cancel).text(f"{web.gallery.origin}/walks")
    assert pauses == [True, False]
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(("name", "default"), [("DELAY", 15.0), ("FILE_DELAY", 1.0)])
def test_gallery_delay_settings(name: str, default: float) -> None:
    for text, seconds in {"": default, "0.5": 0.5, "0": 0.0}.items():
        site = GallerySite.from_env({**GALLERY_ENV, f"TRIPTYCH_IMPORT_GALLERY_{name}": text})
        assert site is not None
        assert (site.delay_s if name == "DELAY" else site.file_delay_s) == seconds
    for text in ("soon", "-1", "nan"):
        with pytest.raises(SystemExit, match=f"GALLERY_{name} must be"):
            GallerySite.from_env({**GALLERY_ENV, f"TRIPTYCH_IMPORT_GALLERY_{name}": text})


def test_pages_and_files_are_paced_apart(web: FakePostServer, monkeypatch: pytest.MonkeyPatch) -> None:
    connect = socket.create_connection

    def connect_locally(address: tuple[str, int], timeout: float, source: None) -> socket.socket:
        return connect(("127.0.0.1", address[1]), timeout, source)

    monkeypatch.setattr(socket, "create_connection", connect_locally)
    port = web.server_port
    site = replace(web.gallery, origin=f"http://www.gallery.test:{port}", delay_s=5.0, file_delay_s=1.0)
    paces = Paces()
    client = PostClient(site, Event(), paces=paces)
    client.text(f"{site.origin}/walks")
    client.file(f"http://files.gallery.test:{port}/media/reel.png")
    assert paces.of(f"www.gallery.test:{port}", 0).gap_s == 5.0
    assert paces.of(f"files.gallery.test:{port}", 0).gap_s == 1.0


def test_an_expired_listing_token_is_renewed(web: FakePostServer) -> None:
    web.listing = [[f"media/{number}.png"] for number in range(5)]
    web.ticket_lasts = 3
    assert len(_read(web, web.gallery, "/walks")) == 5
    assert web.tickets > 1

    web.ticket_lasts = 0
    with pytest.raises(PostError, match="files with an access token"):
        _read(web, web.gallery, "/walks")


def test_listing_token_settings(web: FakePostServer) -> None:
    with pytest.raises(PostError, match="files without an access token"):
        _read(web, replace(web.gallery, token_key="", token_header=""), "/walks")
    with pytest.raises(PostError, match="no access token under the name"):
        _read(web, replace(web.gallery, token_key="renamed"), "/walks")

    names = {f"TRIPTYCH_IMPORT_GALLERY_{name}": name for name in ("TOKEN_KEY", "TOKEN_HEADER")}
    expected = replace(GALLERY, token_key="TOKEN_KEY", token_header="TOKEN_HEADER")
    assert GallerySite.from_env({**GALLERY_ENV, **names}) == expected
    with pytest.raises(SystemExit, match="GALLERY_TOKEN_HEADER"):
        GallerySite.from_env({**GALLERY_ENV, "TRIPTYCH_IMPORT_GALLERY_TOKEN_KEY": "key"})


def test_listing_and_files_are_found_on_other_hosts_of_the_site(
    web: FakePostServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = socket.create_connection

    def connect_locally(address: tuple[str, int], timeout: float, source: None) -> socket.socket:
        return connect(("127.0.0.1", address[1]), timeout, source)

    monkeypatch.setattr(socket, "create_connection", connect_locally)
    port = web.server_port
    site = replace(web.gallery, origin=f"http://www.gallery.test:{port}")
    web.hosts = {"/api/": "api.gallery.test", "/media/": "files.gallery.test"}
    with pytest.raises(PostError, match="couldn't find the list"):
        _read(web, site, "/walks")

    web.pages["/app.js"] = f'a="http:\\/\\/api.gallery.test:{port}\\/v1";b="http://elsewhere.test:{port}"'
    with pytest.raises(PostError, match="couldn't find where"):
        _read(web, site, "/walks")

    web.pages["/walks"] += f'<img src="http://files.gallery.test:{port}/media/small.png">'
    [link] = ImportSites(gallery=site).links([f"{site.origin}/walks"])
    urls = [media.url for media in read_link(link, PostClient(site, Event())).media]
    assert urls[1] == f"http://files.gallery.test:{port}/media/reel.png"


def test_gallery_pages_without_files_say_why(web: FakePostServer) -> None:
    web.pages["/empty"] = '<div class="player"><video></video></div>'
    web.pages["/login"] = "<h1>Log in</h1>"
    for path, reason in {"/empty": "no photos or videos", "/login": "need a login"}.items():
        with pytest.raises(PostError, match=reason):
            _read(web, web.gallery, path)
    web.listing_status = 401
    with pytest.raises(PostError, match="refused to list"):
        _read(web, web.gallery, "/walks")
    web.listing_status, web.listing = 200, []
    with pytest.raises(PostError, match="the profile has no photos or videos"):
        _read(web, web.gallery, "/walks")


SECRETS = ("127.0.0.1", "Harbour", "walks", "Demo1", "hd.png", "reel", "old.png", "secret", "gallery.test")


def _assert_private(caplog: pytest.LogCaptureFixture, *shown: str) -> None:
    text = "\n".join([caplog.text, *shown])
    assert [word for word in SECRETS if word.lower() in text.lower()] == []


def test_failures_reveal_nothing_about_the_site(
    app: tuple[TestClient, AppState], web: FakePostServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="triptych")
    web.broken |= {"/media/clip_hd.png", "/media/dusk.png"}
    web.listing = [["media/reel.png", "media/secret.html"], ["media/old.png"]]
    web.truncated.add("/media/old.png")
    job = _import(app, LINK, "http://127.0.0.1/walks", "http://127.0.0.1/walks-gone")
    assert job["status"] == "completed"
    assert job["result"]["imported"] == 2
    assert job["result"]["failed"] == [
        "Link 3: the site answered with error 404",
        "Link 1, file 2: the site answered with error 404",
        "Link 1, file 3: the site answered with error 404",
        "Link 2, file 2: it is not a photo or video Triptych supports",
        "Link 2, file 3: the download was cut off",
    ]
    assert "import problem (3x): the site answered with error 404" in caplog.text
    _assert_private(caplog, *job["result"]["failed"])


def test_an_unexpected_page_error_skips_only_that_link(
    app: tuple[TestClient, AppState], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def explode(*_: object) -> None:
        raise RuntimeError("http://127.0.0.1/walks secret")

    monkeypatch.setattr(post_import, "read_gallery", explode)
    job = _import(app, "http://127.0.0.1/walks", LINK)
    assert (job["status"], job["result"]["imported"]) == ("completed", 3)
    [failure] = job["result"]["failed"]
    assert re.fullmatch(r"Link 1: unexpected RuntimeError at post_import\.py:\d+", failure)
    _assert_private(caplog, failure)


def test_an_unexpected_save_error_stops_the_import_and_keeps_finished_files(
    app: tuple[TestClient, AppState], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, state = app
    original = PostClient.file

    def disk_full_on_second(self: PostClient, url: str) -> bytes:
        if "clip" in url:
            raise OSError(28, "No space left on device", "/secret/clip_hd.png")
        return original(self, url)

    monkeypatch.setattr(PostClient, "file", disk_full_on_second)
    job = _import(app)
    assert (job["status"], job["result"]["imported"]) == ("failed", 1)
    assert re.fullmatch(r"unexpected OSError at post_import\.py:\d+", job["error"])
    _assert_private(caplog, job["error"])
    assert client.post("/api/actions/undo", json={"batch_id": job["batch_id"]}).json()["skipped"] == []
    assert _tree(state) == []


def test_malformed_addresses_are_refused_without_repeating_them() -> None:
    for address in ("http://[secret", "http://example.com:secret/post/x", "secret", "http://a\u2100secret/x"):
        with pytest.raises(ValueError, match="Link 1 is not a link to a post") as link_error:
            ImportSites(SITE, GALLERY).links([address])
        with pytest.raises(SystemExit) as env_error:
            PostSite.from_env({**ENV, "TRIPTYCH_IMPORT_SITE": address})
        assert "secret" not in f"{link_error.value}{env_error.value}"


def test_streaming_playlists_are_refused(web: FakePostServer, monkeypatch: pytest.MonkeyPatch) -> None:
    def playlist(*_: object) -> bytes:
        return b"#EXTM3U\n"

    monkeypatch.setattr(PostClient, "_read", playlist)
    with pytest.raises(PostError, match="streaming playlist"):
        PostClient(web.site, Event()).file(f"{web.site.origin}/media/a.png")


def test_cancelling_keeps_finished_files(
    app: tuple[TestClient, AppState], web: FakePostServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state = app
    original = PostClient.file

    def cancel_after_first(self: PostClient, url: str) -> bytes:
        data = original(self, url)
        for job in client.get("/api/jobs").json()["jobs"]:
            client.post(f"/api/jobs/{job['id']}/cancel")
        return data

    monkeypatch.setattr(PostClient, "file", cancel_after_first)
    job = _import(app)
    assert job["status"] == "cancelled"
    assert job["result"]["imported"] == 1
    assert _tree(state) == [f"Imports/{FOLDER}/{FILES[0]}"]
    assert "/media/dusk.png" not in [path for path, _ in web.requests]


def test_requests_are_refused_with_a_reason(app: tuple[TestClient, AppState], config: Config) -> None:
    client, _ = app
    for links, reason in ([[], "at least one"], [["https://other.test/post/x"], "Link 1 is not a link"]):
        response = client.post("/api/imports", json={"links": links})
        assert response.status_code == 400
        assert reason in response.json()["detail"]

    st = AppState(replace(config, data_dir=config.data_dir / "off"), start_background=False)
    with TestClient(
        create_app(st.config, st), base_url="http://127.0.0.1", cookies={"triptych_session": "test-token"}
    ) as c:
        c.post("/api/setup", json={"passphrase": PASSPHRASE})
        assert c.get("/api/imports").json() == {"enabled": False}
        assert c.post("/api/imports", json={"links": [LINK]}).status_code == 404
