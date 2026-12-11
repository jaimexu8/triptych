from __future__ import annotations

import json
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, FakeClock, index_all
from triptych.api.app import SECURE_COOKIE, create_app
from triptych.config import Config
from triptych.library import exporter, projects
from triptych.request_origin import current_origin
from triptych.session import AppState

ORIGIN = "https://triptych.example"
SETUP_CODE = "ABCD-EFGH-JKLM"
MAC = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"}
WINDOWS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}


@pytest.fixture
def serve_config(config: Config) -> Config:
    return replace(config, token="", serve=True, public_origin=ORIGIN, setup_code=SETUP_CODE)


@pytest.fixture
def serve_state(serve_config: Config, clock: FakeClock) -> Generator[AppState]:
    app_state = AppState(serve_config, clock=clock, start_background=False)
    yield app_state
    app_state.lock()


def _client(serve_config: Config, serve_state: AppState, headers: dict[str, str]) -> TestClient:
    return TestClient(create_app(serve_config, serve_state), base_url=ORIGIN, headers=headers)


@pytest.fixture
def mac(serve_config: Config, serve_state: AppState) -> Generator[TestClient]:
    with _client(serve_config, serve_state, MAC) as c:
        yield c


@pytest.fixture
def windows(serve_config: Config, serve_state: AppState) -> Generator[TestClient]:
    with _client(serve_config, serve_state, WINDOWS) as c:
        yield c


def _state(client: TestClient) -> str:
    return str(client.get("/api/session").json()["state"])


def _set_up(client: TestClient) -> None:
    response = client.post("/api/setup", json={"passphrase": PASSPHRASE, "setup_code": SETUP_CODE.lower()})
    assert response.status_code == 204, response.text


def test_setup_needs_the_code_the_server_printed(mac: TestClient, serve_state: AppState) -> None:
    assert _state(mac) == "setup"
    wrong = mac.post("/api/setup", json={"passphrase": PASSPHRASE, "setup_code": "nope"})
    assert wrong.status_code == 403
    assert serve_state.state == "setup"

    _set_up(mac)

    assert SECURE_COOKIE in mac.cookies
    assert _state(mac) == "unlocked"
    assert mac.get("/api/status").status_code == 200


def test_setup_is_refused_when_the_server_has_no_code(serve_config: Config, clock: FakeClock) -> None:
    config = replace(serve_config, setup_code=None)
    app_state = AppState(config, clock=clock, start_background=False)
    with TestClient(create_app(config, app_state), base_url=ORIGIN) as c:
        response = c.post("/api/setup", json={"passphrase": PASSPHRASE, "setup_code": ""})
    assert response.status_code == 403
    assert app_state.state == "setup"


def test_the_session_cookie_is_secure_and_host_only(mac: TestClient) -> None:
    response = mac.post("/api/setup", json={"passphrase": PASSPHRASE, "setup_code": SETUP_CODE})
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SECURE_COOKIE}=")
    for attribute in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attribute.lower() in cookie.lower()
    assert "domain=" not in cookie.lower()


def test_a_second_device_must_sign_in_even_while_the_server_is_unlocked(
    mac: TestClient, windows: TestClient, serve_state: AppState
) -> None:
    _set_up(mac)

    assert serve_state.state == "unlocked"
    assert _state(windows) == "locked"
    assert windows.get("/api/status").status_code == 423
    assert windows.post("/api/unlock", json={"passphrase": "wrong passphrase"}).status_code == 401
    assert windows.get("/api/status").status_code == 423

    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204

    assert _state(windows) == "unlocked"
    assert windows.get("/api/status").status_code == 200
    assert mac.get("/api/status").status_code == 200


def test_wrong_passphrases_from_a_second_device_are_throttled(
    mac: TestClient, windows: TestClient, serve_state: AppState
) -> None:
    _set_up(mac)
    codes = [windows.post("/api/unlock", json={"passphrase": f"wrong {n}"}).status_code for n in range(6)]

    assert codes[:5] == [401] * 5
    assert codes[5] == 429
    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 429
    assert serve_state.retry_after() > 0


def test_locking_from_either_device_locks_the_server_for_both(
    mac: TestClient, windows: TestClient, serve_state: AppState
) -> None:
    _set_up(mac)
    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204

    assert windows.post("/api/lock").status_code == 204

    assert serve_state.state == "locked"
    for device in (mac, windows):
        assert _state(device) == "locked"
        assert device.get("/api/status").status_code == 423
    assert mac.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    assert _state(mac) == "unlocked"
    assert _state(windows) == "locked"


def test_the_server_locks_only_when_every_device_is_idle(
    mac: TestClient, windows: TestClient, serve_state: AppState, clock: FakeClock
) -> None:
    _set_up(mac)
    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    limit = int(mac.get("/api/settings").json()["auto_lock_minutes"]) * 60

    clock.advance(limit - 10)
    assert windows.post("/api/activity").status_code == 204
    clock.advance(20)
    assert not serve_state.check_idle()

    clock.advance(limit)
    assert serve_state.check_idle()
    assert _state(mac) == "locked"
    assert _state(windows) == "locked"


def test_activity_without_a_session_does_not_keep_the_server_unlocked(
    mac: TestClient, windows: TestClient, serve_state: AppState, clock: FakeClock
) -> None:
    _set_up(mac)
    limit = int(mac.get("/api/settings").json()["auto_lock_minutes"]) * 60

    clock.advance(limit - 10)
    assert windows.post("/api/activity").status_code == 423
    clock.advance(20)

    assert serve_state.check_idle()


def test_requests_for_another_host_are_refused(mac: TestClient) -> None:
    assert mac.get("/api/session", headers={"Host": "evil.example"}).status_code == 400
    assert mac.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert mac.get("/api/session", headers={"Host": "127.0.0.1:8010"}).status_code == 200


def test_cross_origin_writes_are_refused(mac: TestClient) -> None:
    _set_up(mac)
    refused = mac.post("/api/lock", headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403
    assert _state(mac) == "unlocked"
    assert mac.post("/api/lock", headers={"Origin": ORIGIN}).status_code == 204


def test_the_token_handoff_and_quit_are_gone(mac: TestClient, serve_state: AppState) -> None:
    assert mac.get("/api/enter", params={"t": ""}, follow_redirects=False).status_code == 423
    _set_up(mac)
    assert mac.get("/api/enter", params={"t": ""}, follow_redirects=False).status_code == 403
    assert mac.post("/api/quit", json={"empty_trash": False}).status_code == 404
    assert serve_state.state == "unlocked"
    assert mac.get("/api/session").json()["serve"] is True


def test_the_events_stream_reports_a_lock_from_the_other_device(
    mac: TestClient, windows: TestClient, serve_state: AppState
) -> None:
    _set_up(mac)
    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204

    with mac.stream("GET", "/api/events") as stream:
        events = (json.loads(line.removeprefix("data: ")) for line in stream.iter_lines() if line.startswith("data:"))
        assert next(events) == {"state": "unlocked"}
        assert windows.post("/api/lock").status_code == 204
        assert next(events) == {"state": "locked"}
        assert next(events, None) is None


def test_the_events_stream_needs_a_session(mac: TestClient) -> None:
    _set_up(mac)
    with TestClient(mac.app, base_url=ORIGIN) as stranger:
        assert stranger.get("/api/events").status_code == 423


def test_jobs_name_the_device_that_started_them(
    mac: TestClient, windows: TestClient, serve_state: AppState, library: Path
) -> None:
    _set_up(mac)
    assert windows.post("/api/unlock", json={"passphrase": PASSPHRASE}).status_code == 204
    added = mac.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE})
    assert added.status_code == 201, added.text
    index_all(serve_state)
    media_id = int(serve_state.services().catalog.conn().execute("SELECT id FROM media LIMIT 1").fetchone()[0])

    queued = windows.post("/api/actions/trash", json={"media_ids": [media_id], "folder_ids": [], "background": True})

    assert queued.status_code == 202
    assert queued.json()["job"]["origin"] == "Windows"
    active = mac.get("/api/status").json()["active_jobs"]
    assert [(job["kind"], job["origin"]) for job in active] == [("trash", "Windows")]


def test_the_drive_redirect_uses_the_public_address(mac: TestClient) -> None:
    _set_up(mac)
    client_json = json.dumps({"web": {"client_id": "id.apps.googleusercontent.com", "client_secret": "secret"}})

    response = mac.post("/api/drive/oauth/start", json={"client_json": client_json})

    assert response.status_code == 200, response.text
    assert "redirect_uri=https%3A%2F%2Ftriptych.example%2Fapi%2Fdrive%2Foauth%2Fcallback" in response.json()["auth_url"]


def test_exports_show_as_jobs_with_the_device_that_started_them(mac: TestClient, serve_state: AppState) -> None:
    _set_up(mac)
    conn = serve_state.services().catalog.conn()
    project = projects.create_project(conn, "Trip", kind="slides")
    token = current_origin.set("Mac")
    try:
        job = exporter.create_export_job(conn, int(project["id"]), "png", {})
    finally:
        current_origin.reset(token)

    active = mac.get("/api/status").json()["active_jobs"]
    assert [(j["id"], j["kind"], j["label"], j["origin"]) for j in active] == [
        (f"export-{job['id']}", "export", "Exporting Trip", "Mac")
    ]
    assert mac.post(f"/api/jobs/export-{job['id']}/cancel").status_code == 200
    assert mac.get("/api/status").json()["active_jobs"] == []


def test_emptying_the_trash_replaces_quit(mac: TestClient, serve_state: AppState, library: Path) -> None:
    _set_up(mac)
    assert mac.post("/api/sources", json={"path": str(library), "passphrase": PASSPHRASE}).status_code == 201
    index_all(serve_state)
    row = serve_state.services().catalog.conn().execute("SELECT id, rel_path FROM media LIMIT 1").fetchone()
    assert mac.post("/api/actions/trash", json={"media_ids": [row["id"]], "folder_ids": []}).status_code == 200
    assert mac.get("/api/trash/local").json()["count"] == 1

    emptied = mac.post("/api/trash/local/empty")

    assert emptied.json() == {"count": 1}
    assert mac.get("/api/trash/local").json()["count"] == 0
    assert not (library / row["rel_path"]).exists()
    assert serve_state.state == "unlocked"
