from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import PASSPHRASE, FakeClock
from test_drive_actions import flush, folder_id, media_id, remote
from triptych.catalog import migrations
from triptych.catalog.db import connect
from triptych.catalog.migrations import migrate
from triptych.config import Config
from triptych.drive.client import DriveError, DriveFullError, DriveUnavailableError
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.drive.google import GoogleDriveClient
from triptych.drive.oauth import HttpResponse, OAuthClientConfig, OAuthError
from triptych.library import actions
from triptych.session import AppState, Services
from triptych.vault import SecretKey


def _zip() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("a.txt", "a")
    return out.getvalue()


ZIP = _zip()


class MoodyDrive(FakeDrive):
    problem: DriveError | None = None

    def _call(self, name: str) -> None:
        super()._call(name)
        if self.problem is not None:
            raise self.problem


@pytest.fixture
def drive(library: Path) -> MoodyDrive:
    fake = MoodyDrive()
    fake.seed(library)
    return fake


@pytest.fixture
def state(config: Config, clock: FakeClock, drive: MoodyDrive) -> AppState:
    state = AppState(config, clock=clock, start_background=False, drive=drive)
    state.setup(PASSPHRASE)
    sync = state.services().drive_sync
    assert sync is not None
    sync.run_once()
    return state


@pytest.fixture
def srv(state: AppState) -> Services:
    return state.services()


def retry_now(srv: Services) -> None:
    srv.catalog.conn().execute("UPDATE sync_queue SET next_attempt_at = 0")
    flush(srv)


def upload(srv: Services, folder: str) -> int:
    actions.upload_file(srv, folder_id(srv, folder), "trip.zip", ZIP)
    return media_id(srv, f"{folder}/trip.zip")


@pytest.mark.parametrize(
    ("problem", "blocked_by"),
    [(DriveUnavailableError("503"), None), (DriveFullError("full"), "full"), (OAuthError("expired"), "sign_in")],
)
def test_changes_wait_until_drive_works_again(
    srv: Services, drive: MoodyDrive, problem: DriveError, blocked_by: str | None
) -> None:
    outbox = srv.drive_outbox
    assert outbox is not None
    mid = upload(srv, "Paris")
    actions.rename_item(srv, mid, None, "holiday")
    drive.problem = problem
    outbox.flush()
    assert outbox.counts() == (2, 0)
    assert outbox.blocked_by() == blocked_by

    drive.problem = None
    retry_now(srv)
    assert outbox.counts() == (0, 0)
    assert outbox.blocked_by() is None
    assert remote(drive, "holiday.zip") == [("holiday.zip", "Paris", False)]


@pytest.mark.parametrize("new_folder", [False, True])
def test_an_upload_lands_in_my_drive_when_its_folder_was_deleted_there(
    srv: Services, drive: MoodyDrive, new_folder: bool
) -> None:
    folder = "Paris"
    if new_folder:
        actions.create_folder(srv, folder_id(srv, "Paris"), "Zips")
        folder = "Paris/Zips"
    upload(srv, folder)
    drive.delete(next(f.id for f in drive.list_all() if f.name == "Paris"))
    flush(srv)
    assert srv.drive_outbox is not None
    assert srv.drive_outbox.counts() == (0, 0)
    assert remote(drive, "trip.zip") == [("trip.zip", "Zips" if new_folder else "My Drive", False)]
    assert media_id(srv, "Zips/trip.zip" if new_folder else "trip.zip")


def test_a_damaged_upload_stays_listed_and_retries_with_its_changes(
    state: AppState, srv: Services, drive: MoodyDrive
) -> None:
    mid = upload(srv, "Paris")
    actions.rename_item(srv, mid, None, "holiday")
    assert srv.blobs is not None and srv.drive_outbox is not None
    blob = str(srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0])
    path = srv.blobs.path_for(blob)
    saved = path.read_bytes()
    path.unlink()
    flush(srv)
    assert srv.drive_outbox.unsaved() == ["holiday.zip"]
    assert media_id(srv, "Paris/holiday.zip") == mid

    path.write_bytes(saved)
    state.lock()
    state.unlock(PASSPHRASE)
    again = state.services()
    flush(again)
    assert again.drive_outbox is not None
    assert again.drive_outbox.counts() == (0, 0)
    assert again.drive_outbox.unsaved() == []
    assert remote(drive, "holiday.zip") == [("holiday.zip", "Paris", False)]


def test_trashing_an_upload_drive_never_got_clears_it(srv: Services) -> None:
    mid = upload(srv, "Paris")
    assert srv.blobs is not None and srv.drive_outbox is not None
    blob = str(srv.catalog.conn().execute("SELECT blob_id FROM media WHERE id = ?", (mid,)).fetchone()[0])
    srv.blobs.delete(blob)
    flush(srv)
    assert srv.drive_outbox.unsaved() == ["trip.zip"]
    actions.trash_items(srv, [mid], [])
    flush(srv)
    assert srv.drive_outbox.unsaved() == []


def test_a_copy_of_a_file_deleted_on_drive_goes_away(srv: Services, drive: MoodyDrive) -> None:
    actions.copy_items(srv, [media_id(srv, "Paris/eiffel.png")], [], folder_id(srv, "Family"))
    drive.delete(next(f.id for f in drive.list_all() if f.name == "eiffel.png"))
    flush(srv)
    assert srv.drive_outbox is not None
    assert srv.drive_outbox.counts() == (0, 0)
    with pytest.raises(AssertionError):
        media_id(srv, "Family/eiffel.png")


def test_upgrading_keeps_failed_uploads_and_drops_changes_drive_already_undid(tmp_path: Path) -> None:
    key = SecretKey.generate()
    conn = connect(tmp_path / "catalog.db", key)
    known = migrations.load_migrations()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(migrations, "load_migrations", lambda: known[:25])
        migrate(conn, key, tmp_path / "backups")
    conn.execute("INSERT INTO drive_alias (pending_id, drive_id) VALUES ('pending:sent', 'f2')")
    rows = [
        ("upload", {"created": "pending:a", "parent": "p", "name": "a.zip", "blob": "b"}, "failed"),
        ("rename", {"target": "pending:a", "name": "b.zip"}, "failed"),
        ("rename", {"target": "f1", "name": "old"}, "failed"),
        ("trash", {"target": "pending:sent"}, "failed"),
        ("appdata", {"name": "tags", "data": "00"}, "failed"),
        ("rename", {"target": "f3", "name": "new"}, "pending"),
    ]
    conn.executemany(
        "INSERT INTO sync_queue (id, op, payload, status, created_at) VALUES (?, ?, ?, ?, 0)",
        [(i, op, json.dumps(payload), status) for i, (op, payload, status) in enumerate(rows, 1)],
    )
    migrate(conn, key, tmp_path / "backups")
    assert [r["id"] for r in conn.execute("SELECT id FROM sync_queue ORDER BY id")] == [1, 2, 6]
    conn.close()


class Replies:
    def __init__(self, reply: Callable[[str], HttpResponse]) -> None:
        self._reply = reply

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: object = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        del method, headers, body, timeout
        return self._reply(url)


def google(reply: Callable[[str], HttpResponse], *, expires_at: int = 9_999_999_999) -> GoogleDriveClient:
    return GoogleDriveClient(
        oauth_config=OAuthClientConfig("cid", "sec"),
        access_token="tok",
        refresh_token="ref",
        expires_at=expires_at,
        account_email="user@example.com",
        root_folder_id=ROOT_ID,
        transport=Replies(reply),
    )


def _error(status: int, reason: str = "") -> HttpResponse:
    body = {"error": {"message": reason, "errors": [{"reason": reason}]}}
    return HttpResponse(status, {}, json.dumps(body).encode())


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (_error(500, "internalError"), "DriveUnavailableError"),
        (_error(503, "backendError"), "DriveUnavailableError"),
        (_error(403, "storageQuotaExceeded"), "DriveFullError"),
        (_error(403, "dailyLimitExceeded"), "DriveRateLimitedError"),
        (_error(401, "authError"), "DriveSignInError"),
        (_error(403, "insufficientFilePermissions"), "DriveError"),
        (_error(404, "notFound"), "DriveNotFoundError"),
    ],
)
def test_google_errors_say_whether_waiting_helps(reply: HttpResponse, expected: str) -> None:
    def answer(url: str) -> HttpResponse:
        if "oauth2" in url:
            return HttpResponse(200, {}, b'{"access_token": "new", "expires_in": 3600}')
        return reply

    with pytest.raises(DriveError) as caught:
        google(answer).rename("f1", "x")
    assert type(caught.value).__name__ == expected


@pytest.mark.parametrize(("status", "expected"), [(400, OAuthError), (503, DriveUnavailableError)])
def test_a_failed_token_refresh_is_an_expired_sign_in_only_when_google_says_so(
    status: int, expected: type[DriveError]
) -> None:
    client = google(lambda _url: HttpResponse(status, {}, b'{"error": "invalid_grant"}'), expires_at=0)
    with pytest.raises(expected):
        client.rename("f1", "x")


def test_an_expired_upload_session_can_be_retried() -> None:
    def answer(url: str) -> HttpResponse:
        return _error(404) if "upload_id" in url else HttpResponse(200, {"location": f"{url}&upload_id=1"}, b"")

    with pytest.raises(DriveUnavailableError):
        google(answer).upload_stream("a.zip", io.BytesIO(b"abc"), 3, ROOT_ID)
