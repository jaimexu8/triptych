from __future__ import annotations

import io
import json
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE
from triptych.api.app import create_app
from triptych.config import Config
from triptych.drive.client import (
    ChangesTokenExpiredError,
    DriveClient,
    DriveNotFoundError,
    DriveRateLimitedError,
)
from triptych.drive.google import GoogleDriveClient, RateLimiter
from triptych.drive.model import FOLDER_MIME
from triptych.drive.oauth import (
    HttpResponse,
    OAuthClientConfig,
    OAuthError,
    build_auth_flow,
    parse_client_config,
)
from triptych.library import actions
from triptych.session import AppState


class StubTransport:
    def __init__(self, handler: Callable[[str, str, Mapping[str, str], bytes | None], HttpResponse]) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        del timeout
        hdrs = dict(headers or {})
        self.calls.append((method, url, hdrs, body))
        return self._handler(method, url, hdrs, body)


def _json_resp(data: Any, status: int = 200) -> HttpResponse:
    return HttpResponse(status=status, headers={"content-type": "application/json"}, body=json.dumps(data).encode())


def _sample_file(fid: str = "f1", name: str = "sunset.jpg", **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": fid,
        "name": name,
        "mimeType": "image/jpeg",
        "parents": ["root-id"],
        "size": "4096",
        "md5Checksum": "abcdef123456",
        "modifiedTime": "2026-05-01T12:00:00.000Z",
        "trashed": False,
        "hasThumbnail": True,
        "thumbnailLink": f"https://thumbs.example/{fid}",
        "appProperties": {"t": "tag1", "imp": "1"},
        "imageMediaMetadata": {
            "width": 1920,
            "height": 1080,
            "time": "2026:05:01 11:30:00",
            "cameraMake": "Fuji",
            "cameraModel": "X100V",
        },
    }
    base.update(extra)
    return base


def test_parse_client_config_variants() -> None:
    installed = parse_client_config(
        json.dumps(
            {
                "installed": {
                    "client_id": "cid-1",
                    "client_secret": "sec-1",
                    "auth_uri": "https://auth.example/o",
                    "token_uri": "https://tok.example/t",
                }
            }
        )
    )
    assert installed.client_id == "cid-1"
    assert installed.client_secret == "sec-1"
    assert installed.auth_uri == "https://auth.example/o"
    assert installed.token_uri == "https://tok.example/t"

    web = parse_client_config({"web": {"client_id": "cid-2", "client_secret": "sec-2"}})
    assert web.client_id == "cid-2"
    assert web.token_uri == "https://oauth2.googleapis.com/token"

    flat = parse_client_config({"client_id": "cid-3", "client_secret": "sec-3"})
    assert flat.client_id == "cid-3"

    with pytest.raises(OAuthError):
        parse_client_config("{not json")
    with pytest.raises(OAuthError):
        parse_client_config({"installed": {"client_id": "only-id"}})


def test_build_auth_flow_uses_pkce_and_offline_access() -> None:
    cfg = OAuthClientConfig(client_id="cid-1", client_secret="sec-1")
    flow, url = build_auth_flow(cfg, "http://127.0.0.1:8000/api/drive/oauth/callback")
    parsed = urllib.parse.urlparse(url)
    params = urllib.parse.parse_qs(parsed.query)
    assert params["client_id"] == ["cid-1"]
    assert params["redirect_uri"] == ["http://127.0.0.1:8000/api/drive/oauth/callback"]
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["select_account consent"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == [flow.state]
    assert "https://www.googleapis.com/auth/drive" in params["scope"][0]
    assert "https://www.googleapis.com/auth/drive.appdata" in params["scope"][0]


def test_rate_limiter_reserves_budget_for_interactive() -> None:
    now = [0.0]
    slept: list[float] = []

    def clock() -> float:
        return now[0]

    def sleep(dt: float) -> None:
        slept.append(dt)
        now[0] += dt

    limiter = RateLimiter(units_per_minute=600, clock=clock, sleep=sleep)
    # 20% floor = 120 units reserved for interactive.
    limiter.acquire(480, interactive=False)
    assert slept == []
    # Interactive can spend down to 0 without sleeping.
    limiter.acquire(100, interactive=True)
    assert slept == []
    # Background must wait to recover above the 20% floor.
    limiter.acquire(50, interactive=False)
    assert len(slept) == 1
    assert slept[0] > 0


def test_google_drive_client_full_protocol() -> None:
    appdata_store: dict[str, tuple[str, bytes]] = {}
    refreshed: list[tuple[str, str, int]] = []
    now = [1_000.0]

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)

        if url.startswith("https://oauth2.googleapis.com/token"):
            return _json_resp({"access_token": "tok-new", "expires_in": 3600})

        assert headers.get("Authorization") in ("Bearer tok-1", "Bearer tok-new")

        if parsed.path == "/drive/v3/changes/startPageToken":
            return _json_resp({"startPageToken": "42"})

        if parsed.path == "/drive/v3/files" and method == "GET":
            if qs.get("spaces") == ["appDataFolder"]:
                q_str = qs.get("q", [""])[0]
                if "name = '" in q_str:
                    wanted = q_str.split("name = '", 1)[1].split("'", 1)[0]
                    if wanted in appdata_store:
                        return _json_resp({"files": [{"id": appdata_store[wanted][0], "name": wanted}]})
                    return _json_resp({"files": []})
                items = [{"id": fid, "name": name} for name, (fid, _) in appdata_store.items()]
                return _json_resp({"files": items})
            if qs.get("pageToken") is None:
                return _json_resp(
                    {
                        "files": [_sample_file("root-id", "My Drive", mimeType=FOLDER_MIME), _sample_file("f1")],
                        "nextPageToken": "p2",
                    }
                )
            return _json_resp(
                {
                    "files": [
                        _sample_file(
                            "v1",
                            "clip.mp4",
                            mimeType="video/mp4",
                            imageMediaMetadata=None,
                            videoMediaMetadata={"width": 1280, "height": 720, "durationMillis": "15000"},
                        )
                    ]
                }
            )

        if parsed.path == "/drive/v3/changes":
            if qs.get("pageToken") == ["expired"]:
                return _json_resp({"error": {"message": "expired"}}, status=410)
            return _json_resp(
                {
                    "changes": [
                        {"fileId": "f1", "removed": False, "file": _sample_file("f1", "renamed.jpg")},
                        {"fileId": "f-gone", "removed": True},
                    ],
                    "newStartPageToken": "43",
                }
            )

        if url == "https://thumbs.example/f1":
            return HttpResponse(200, {"content-type": "image/jpeg"}, b"\xff\xd8\xffthumb")

        if parsed.path == "/drive/v3/files/f1" and method == "GET":
            if qs.get("alt") == ["media"]:
                rng = headers.get("Range", "")
                if rng == "bytes=0-3":
                    return HttpResponse(206, {}, b"abcd")
                if rng == "bytes=99-105":
                    return HttpResponse(416, {}, b"")
                return HttpResponse(200, {}, b"0123456789")
            return _json_resp(_sample_file("f1"))

        if parsed.path == "/drive/v3/files/f1" and method == "PATCH":
            payload: dict[str, Any] = json.loads(body.decode()) if body else {}
            name = str(payload.get("name", "sunset.jpg"))
            trashed = bool(payload.get("trashed", False))
            parents = [qs["addParents"][0]] if "addParents" in qs else ["root-id"]
            raw_props: dict[str, Any] = payload.get("appProperties") or {}
            props = {str(k): str(v) for k, v in raw_props.items() if v is not None}
            return _json_resp(_sample_file("f1", name, trashed=trashed, parents=parents, appProperties=props))

        if parsed.path == "/drive/v3/files" and method == "POST":
            payload_post: dict[str, Any] = json.loads(body.decode()) if body else {}
            return _json_resp(
                _sample_file(
                    "dir-1",
                    str(payload_post["name"]),
                    mimeType=FOLDER_MIME,
                    parents=payload_post["parents"],
                    size="0",
                )
            )

        if parsed.path == "/upload/drive/v3/files" and method == "POST":
            raw = body or b""
            parts = raw.split(b"\r\n\r\n")
            meta = json.loads(parts[1].split(b"\r\n--", 1)[0].decode())
            file_bytes = parts[2].rsplit(b"\r\n--", 1)[0]
            if meta.get("parents") == ["appDataFolder"]:
                fid = f"app-{len(appdata_store) + 1}"
                appdata_store[meta["name"]] = (fid, file_bytes)
                return _json_resp({"id": fid})
            return _json_resp(_sample_file("up-1", meta["name"], parents=meta["parents"], size=str(len(file_bytes))))

        if parsed.path.startswith("/upload/drive/v3/files/app-") and method == "PATCH":
            fid = parsed.path.rsplit("/", 1)[1]
            for name, (existing_id, _) in list(appdata_store.items()):
                if existing_id == fid:
                    appdata_store[name] = (fid, body or b"")
            return _json_resp({"id": fid})

        if parsed.path.startswith("/drive/v3/files/app-") and method == "GET":
            fid = parsed.path.rsplit("/", 1)[1]
            for existing_id, data in appdata_store.values():
                if existing_id == fid:
                    return HttpResponse(200, {}, data)
            return _json_resp({"error": {"message": "not found"}}, status=404)

        if parsed.path.startswith("/drive/v3/files/app-") and method == "DELETE":
            fid = parsed.path.rsplit("/", 1)[1]
            for name, (existing_id, _) in list(appdata_store.items()):
                if existing_id == fid:
                    del appdata_store[name]
            return HttpResponse(204, {}, b"")

        if parsed.path == "/drive/v3/files/f1/copy" and method == "POST":
            payload_copy: dict[str, Any] = json.loads(body.decode()) if body else {}
            return _json_resp(_sample_file("copy-1", str(payload_copy["name"]), parents=payload_copy["parents"]))

        if parsed.path == "/drive/v3/files/missing":
            return _json_resp({"error": {"message": "File not found"}}, status=404)

        if parsed.path == "/drive/v3/files/limited":
            return _json_resp(
                {"error": {"message": "Rate limit", "errors": [{"reason": "userRateLimitExceeded"}]}},
                status=403,
            )

        raise AssertionError(f"Unhandled request: {method} {url}")

    transport = StubTransport(handler)
    client: DriveClient = GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="tok-1",
        refresh_token="ref-1",
        expires_at=5_000,
        account_email="user@example.com",
        root_folder_id="root-id",
        transport=transport,
        on_token_refresh=lambda a, r, e: refreshed.append((a, r, e)),
        wall_clock=lambda: now[0],
    )

    assert client.account() == "user@example.com"
    assert client.root_id() == "root-id"
    assert client.start_page_token() == "42"

    page1 = client.list_files(None)
    assert [f.id for f in page1.files] == ["f1"]
    assert page1.files[0].width == 1920
    assert page1.files[0].camera == "Fuji X100V"
    assert page1.files[0].taken_ms is not None
    assert page1.next_page_token == "p2"

    page2 = client.list_files("p2")
    assert [f.id for f in page2.files] == ["v1"]
    assert page2.files[0].duration_ms == 15_000
    assert page2.next_page_token is None

    chg = client.changes("42")
    assert chg.new_start_page_token == "43"
    assert len(chg.changes) == 2
    assert chg.changes[0].file is not None and chg.changes[0].file.name == "renamed.jpg"
    assert chg.changes[1].removed is True

    with pytest.raises(ChangesTokenExpiredError):
        client.changes("expired")

    assert client.thumbnail("f1") == b"\xff\xd8\xffthumb"
    assert client.download("f1", 0, 3) == b"abcd"
    assert client.download("f1", 99, 105) == b""
    assert client.download("f1", 2, 5) == b"2345"

    assert client.get("f1").id == "f1"
    assert client.rename("f1", "new.jpg").name == "new.jpg"
    assert client.move("f1", "dest", "root-id").parents == ("dest",)
    assert client.set_trashed("f1", True).trashed is True
    assert client.create_folder("Trips", "root-id").is_folder is True
    assert client.upload("pic.jpg", b"hello", "root-id").size == 5
    assert client.copy("f1", "dest", "f1-copy.jpg").id == "copy-1"
    assert client.set_properties("f1", {"t": "a", "imp": None}).app_properties == {"t": "a"}

    assert client.read_appdata("triptych-tags.json") is None
    client.write_appdata("triptych-tags.json", b'{"v":1}')
    assert client.read_appdata("triptych-tags.json") == b'{"v":1}'
    client.write_appdata("triptych-tags.json", b'{"v":2}')
    assert client.read_appdata("triptych-tags.json") == b'{"v":2}'
    client.write_appdata("triptych-project-abc.json", b"{}")
    assert client.list_appdata("triptych-project-") == ["triptych-project-abc.json"]
    client.delete_appdata("triptych-project-abc.json")
    assert client.list_appdata("triptych-project-") == []

    with pytest.raises(DriveNotFoundError):
        client.get("missing")
    with pytest.raises(DriveRateLimitedError):
        client.get("limited")

    # Advancing wall clock past expiry triggers automatic token refresh + callback.
    now[0] = 6_000.0
    assert client.start_page_token() == "42"
    assert len(refreshed) == 1
    assert refreshed[0][0] == "tok-new"


def test_rotated_photos_report_the_size_they_are_shown_at() -> None:
    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        del method, headers, body
        parsed = urllib.parse.urlparse(url)
        assert "rotation" in urllib.parse.parse_qs(parsed.query)["fields"][0]
        fid = parsed.path.rsplit("/", 1)[-1]
        meta = {"width": 4032, "height": 3024, "rotation": 1 if fid == "portrait" else 2}
        return _json_resp(_sample_file(fid, imageMediaMetadata=meta))

    client = GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="tok",
        refresh_token="ref-1",
        expires_at=9_999_999_999,
        account_email="user@example.com",
        root_folder_id="root-id",
        transport=StubTransport(handler),
    )

    portrait = client.get("portrait")
    upside_down = client.get("upside-down")

    assert (portrait.width, portrait.height) == (3024, 4032)
    assert (upside_down.width, upside_down.height) == (4032, 3024)


def test_google_drive_client_retries_once_on_401() -> None:
    attempts = [0]

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        del method, body
        if "oauth2.googleapis.com/token" in url:
            return _json_resp({"access_token": "fresh-tok", "expires_in": 3600})
        attempts[0] += 1
        if headers.get("Authorization") == "Bearer stale-tok":
            return _json_resp({"error": {"message": "invalid credentials"}}, status=401)
        return _json_resp({"startPageToken": "99"})

    client = GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="stale-tok",
        refresh_token="ref-1",
        expires_at=9_999_999_999,
        account_email="user@example.com",
        root_folder_id="root-id",
        transport=StubTransport(handler),
    )
    assert client.start_page_token() == "99"
    assert attempts[0] == 2


def test_oauth_api_flow_persists_encrypted_and_disconnects(config: Config) -> None:
    revoked: list[bytes] = []

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        del method, headers
        if "oauth2.googleapis.com/token" in url:
            return _json_resp(
                {
                    "access_token": "secret-access-token-xyz",
                    "refresh_token": "secret-refresh-token-xyz",
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/drive https://www.googleapis.com/auth/drive.appdata",
                }
            )
        if "oauth2.googleapis.com/revoke" in url:
            revoked.append(body or b"")
            return HttpResponse(200, {}, b"")
        if "/drive/v3/about" in url:
            return _json_resp({"user": {"emailAddress": "alice.sentinel@example.com"}})
        if "/drive/v3/files/root" in url:
            return _json_resp({"id": "real-root-123"})
        if "/drive/v3/changes/startPageToken" in url:
            return _json_resp({"startPageToken": "1"})
        if "/drive/v3/files" in url:
            return _json_resp({"files": []})
        raise AssertionError(f"unexpected URL: {url}")

    transport = StubTransport(handler)
    st = AppState(config, start_background=False, drive_transport=transport)
    st.setup(PASSPHRASE)
    app = create_app(config, st)

    authed = TestClient(app, cookies={"triptych_session": config.token})
    unauthed = TestClient(app)

    assert authed.get("/api/drive").json()["connected"] is False

    client_json = json.dumps({"installed": {"client_id": "oauth-cid-123", "client_secret": "oauth-super-secret-999"}})
    start_resp = authed.post("/api/drive/oauth/start", json={"client_json": client_json})
    assert start_resp.status_code == 200
    auth_url = str(start_resp.json()["auth_url"])
    oauth_state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]

    # Bad state rejected even without session cookie.
    bad = unauthed.get("/api/drive/oauth/callback", params={"code": "abc", "state": "wrong"}, follow_redirects=False)
    assert bad.status_code == 400

    # Valid Google redirect succeeds without session cookie (SameSite=Strict browser redirect)
    # and returns a same-site HTML meta-refresh so the follow-up navigation sends the Strict cookie.
    ok = unauthed.get(
        "/api/drive/oauth/callback", params={"code": "auth-code-1", "state": oauth_state}, follow_redirects=False
    )
    assert ok.status_code == 200
    assert 'content="0;url=/?drive=connected"' in ok.text

    status = authed.get("/api/drive").json()
    assert status["connected"] is True
    assert status["account"] == "alice.sentinel@example.com"

    # Replaying the same state fails (one-time nonce).
    replay = unauthed.get(
        "/api/drive/oauth/callback", params={"code": "auth-code-1", "state": oauth_state}, follow_redirects=False
    )
    assert replay.status_code == 400

    # Lock: verify zero OAuth secrets leak on disk at rest.
    st.lock()
    needles = [
        b"secret-access-token-xyz",
        b"secret-refresh-token-xyz",
        b"oauth-super-secret-999",
        b"alice.sentinel@example.com",
    ]
    for path in config.data_dir.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            for needle in needles:
                assert needle not in data, f"leaked {needle!r} in {path}"

    # Unlock: GoogleDriveClient automatically reconnects from encrypted catalog.
    st.unlock(PASSPHRASE)
    status_after = authed.get("/api/drive").json()
    assert status_after["connected"] is True
    assert status_after["account"] == "alice.sentinel@example.com"

    # Disconnect revokes token and clears stored credentials.
    disc = authed.post("/api/drive/disconnect")
    assert disc.status_code == 200
    assert disc.json()["connected"] is False
    assert len(revoked) == 1

    st.lock()
    st.unlock(PASSPHRASE)
    assert authed.get("/api/drive").json()["connected"] is False


def test_signing_in_again_keeps_the_changes_that_were_waiting(config: Config) -> None:
    signed_in = [True]
    renamed: list[str] = []
    photo = _sample_file("f1", "beach.jpg", parents=["root-1"])

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        del headers
        if "oauth2.googleapis.com/token" in url:
            if b"authorization_code" in (body or b""):
                signed_in[0] = True
            if not signed_in[0]:
                return _json_resp({"error": "invalid_grant"}, 400)
            return _json_resp({"access_token": "tok", "refresh_token": "ref", "expires_in": 3600})
        if not signed_in[0]:
            return _json_resp({"error": {"message": "expired"}}, 401)
        if "/drive/v3/about" in url:
            return _json_resp({"user": {"emailAddress": "user@example.com"}})
        if "/drive/v3/files/root" in url:
            return _json_resp({"id": "root-1"})
        if "/drive/v3/changes/startPageToken" in url:
            return _json_resp({"startPageToken": "1"})
        if "/drive/v3/changes" in url:
            return _json_resp({"changes": [], "newStartPageToken": "1"})
        if method == "PATCH":
            renamed.append(json.loads(body or b"{}")["name"])
            return _json_resp({**photo, "name": renamed[-1]})
        return _json_resp({"files": [] if "appDataFolder" in url else [photo]})

    st = AppState(config, start_background=False, drive_transport=StubTransport(handler))
    st.setup(PASSPHRASE)
    api = TestClient(create_app(config, st), cookies={"triptych_session": config.token})
    assert api.post("/api/drive/oauth/restart").status_code == 409

    def finish(auth_url: str) -> None:
        state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]
        assert api.get("/api/drive/oauth/callback", params={"code": "c", "state": state}).status_code == 200

    finish(st.start_drive_oauth({"client_id": "cid", "client_secret": "sec"}, "http://testserver/cb"))
    api.post("/api/drive/sync")
    services = st.services()
    media_id = int(services.catalog.conn().execute("SELECT id FROM media WHERE name = 'beach.jpg'").fetchone()[0])
    actions.rename_item(services, media_id, None, "dunes")

    signed_in[0] = False
    assert services.drive_outbox is not None
    services.drive_outbox.flush()
    status = api.get("/api/drive").json()
    assert (status["waiting"], status["unsaved"], status["blocked_by"]) == (1, [], "sign_in")

    finish(str(api.post("/api/drive/oauth/restart").json()["auth_url"]))
    services.drive_outbox.flush()
    status = api.get("/api/drive").json()
    assert (status["waiting"], status["unsaved"], status["blocked_by"]) == (0, [], None)
    assert renamed == ["dunes.jpg"]


def test_switching_google_drive_accounts_resets_cached_drive_data(config: Config) -> None:
    active_account = ["first@example.com"]
    active_root = ["root-first"]
    files_by_account: dict[str, list[dict[str, Any]]] = {
        "first@example.com": [_sample_file("f-first", "first_only.jpg", parents=["root-first"])],
        "second@example.com": [_sample_file("f-second", "second_only.jpg", parents=["root-second"])],
    }

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        del method, headers, body
        if "oauth2.googleapis.com/token" in url:
            return _json_resp(
                {
                    "access_token": f"tok-{active_account[0]}",
                    "refresh_token": f"ref-{active_account[0]}",
                    "expires_in": 3600,
                }
            )
        if "oauth2.googleapis.com/revoke" in url:
            return HttpResponse(200, {}, b"")
        if "/drive/v3/about" in url:
            return _json_resp({"user": {"emailAddress": active_account[0]}})
        if "/drive/v3/files/root" in url:
            return _json_resp({"id": active_root[0]})
        if "/drive/v3/changes/startPageToken" in url:
            return _json_resp({"startPageToken": "10"})
        if "/drive/v3/files" in url:
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("spaces") == ["appDataFolder"]:
                return _json_resp({"files": []})
            return _json_resp({"files": files_by_account[active_account[0]]})
        raise AssertionError(f"unexpected URL: {url}")

    transport = StubTransport(handler)
    st = AppState(config, start_background=False, drive_transport=transport)
    st.setup(PASSPHRASE)
    app = create_app(config, st)
    authed = TestClient(app, cookies={"triptych_session": config.token})
    unauthed = TestClient(app)

    def connect(client_id: str) -> None:
        cfg_json = json.dumps({"installed": {"client_id": client_id, "client_secret": "sec"}})
        auth_url = str(authed.post("/api/drive/oauth/start", json={"client_json": cfg_json}).json()["auth_url"])
        oauth_state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]
        res = unauthed.get("/api/drive/oauth/callback", params={"code": "c", "state": oauth_state})
        assert res.status_code == 200

    # Connect and sync first account.
    connect("cid-first")
    sync_first = st.services().drive_sync
    assert sync_first is not None
    sync_first.run_once()
    conn = st.services().catalog.conn()
    assert [r["name"] for r in conn.execute("SELECT name FROM media WHERE source = 'drive'")] == ["first_only.jpg"]
    assert authed.get("/api/drive").json()["account"] == "first@example.com"

    # Disconnect clears cached Drive files and drive_state.
    authed.post("/api/drive/disconnect")
    assert conn.execute("SELECT count(*) FROM media WHERE source = 'drive'").fetchone()[0] == 0
    assert conn.execute("SELECT account, changes_token FROM drive_state WHERE id = 1").fetchone()["account"] is None

    # Connect and sync second account.
    active_account[0] = "second@example.com"
    active_root[0] = "root-second"
    connect("cid-second")
    assert authed.get("/api/drive").json()["account"] == "second@example.com"
    sync_second = st.services().drive_sync
    assert sync_second is not None
    sync_second.run_once()
    assert [r["name"] for r in conn.execute("SELECT name FROM media WHERE source = 'drive'")] == ["second_only.jpg"]

    # Even if drive_state still had stale metadata from the first account (pre-fix catalog),
    # DriveSync.run_once() automatically detects the mismatch and re-indexes the connected account.
    conn.execute(
        "UPDATE drive_state SET account = 'first@example.com', root_folder_id = 'root-first', changes_token = '999' "
        "WHERE id = 1"
    )
    conn.commit()
    sync_second.run_once()
    state_row = conn.execute("SELECT account, root_folder_id FROM drive_state WHERE id = 1").fetchone()
    assert state_row["account"] == "second@example.com"
    assert state_row["root_folder_id"] == "root-second"
    assert [r["name"] for r in conn.execute("SELECT name FROM media WHERE source = 'drive'")] == ["second_only.jpg"]
    st.lock()


def test_upload_stream_sends_chunks_and_resumes_from_the_confirmed_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triptych.drive.google.UPLOAD_CHUNK_BYTES", 4)
    data = b"0123456789"
    received = bytearray()
    session = "https://www.googleapis.com/upload/drive/v3/files?upload_id=abc"
    dropped = [False]

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        if method == "POST":
            assert "uploadType=resumable" in url
            assert headers["X-Upload-Content-Length"] == str(len(data))
            meta = json.loads((body or b"").decode())
            assert meta == {"name": "clip.mp4", "parents": ["archive-id"]}
            return HttpResponse(200, {"location": session}, b"")
        assert method == "PUT" and url == session
        start = int(headers["Content-Range"].split(" ")[1].split("-")[0])
        chunk = body or b""
        if start == 4 and not dropped[0]:
            dropped[0] = True
            chunk = chunk[:2]
        del received[start:]
        received.extend(chunk)
        if len(received) < len(data):
            return HttpResponse(308, {"range": f"bytes=0-{len(received) - 1}"}, b"")
        return _json_resp(_sample_file("up-9", "clip.mp4", parents=["archive-id"], size=str(len(received))))

    client = GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="tok",
        refresh_token="ref-1",
        expires_at=9_999_999_999,
        account_email="user@example.com",
        root_folder_id="root-id",
        transport=StubTransport(handler),
    )
    uploaded = client.upload_stream("clip.mp4", io.BytesIO(data), len(data), "archive-id")
    assert uploaded.id == "up-9"
    assert bytes(received) == data
    assert dropped[0]


def test_upload_stream_sends_app_properties() -> None:
    seen_meta: list[dict[str, object]] = []
    session = "https://www.googleapis.com/upload/drive/v3/files?upload_id=prop"

    def handler(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> HttpResponse:
        if method == "POST":
            seen_meta.append(json.loads((body or b"").decode()))
            return HttpResponse(200, {"location": session}, b"")
        return _json_resp(_sample_file("up-10", "big.mp4", parents=["parent-1"], size="5"))

    client = GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="tok",
        refresh_token="ref-1",
        expires_at=9_999_999_999,
        account_email="user@example.com",
        root_folder_id="root-id",
        transport=StubTransport(handler),
    )
    uploaded = client.upload_stream("big.mp4", io.BytesIO(b"hello"), 5, "parent-1", {"triptych_upload": "pending:1"})
    assert uploaded.id == "up-10"
    assert seen_meta == [
        {"name": "big.mp4", "parents": ["parent-1"], "appProperties": {"triptych_upload": "pending:1"}}
    ]
