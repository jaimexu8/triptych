from __future__ import annotations

from collections.abc import Generator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api.app import create_app
from triptych.config import Config
from triptych.devtools.post_site import POST_ID, FakePostServer, running
from triptych.drive.fake import FakeDrive
from triptych.library.post_client import PostClient
from triptych.library.post_page import PostError, read_post
from triptych.library.post_site import PostSite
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


@pytest.fixture
def web() -> Generator[FakePostServer]:
    with running() as server:
        yield server


@pytest.fixture
def app(config: Config, clock: FakeClock, library: Path, web: FakePostServer) -> Generator[tuple[TestClient, AppState]]:
    drive = FakeDrive()
    drive.seed(library)
    config = replace(config, post_site=web.site)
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
    assert SITE.post_ids([link, ""]) == ["aB3"]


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
    with pytest.raises(ValueError, match="Not a link to a post"):
        SITE.post_ids([link])


def test_page_without_the_post_or_without_media_is_an_error() -> None:
    with pytest.raises(PostError, match="deleted or need a login"):
        read_post(SITE, "gone", "<h1>Log in</h1>")
    with pytest.raises(PostError, match="no photos or videos"):
        read_post(SITE, "x", '<div id="post-x"></div>')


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
    assert first["result"]["failed"] == ["003_dusk.png: the site answered with error 404"]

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
    assert job["result"]["failed"] == ["Post Missing: the site answered with error 404"]


def test_downloads_stay_on_the_site_and_must_be_complete(web: FakePostServer) -> None:
    client = PostClient(web.site, lambda: False)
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
    for links, reason in ([[], "at least one"], [["https://other.test/post/x"], "Not a link"]):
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
