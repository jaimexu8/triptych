from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from triptych.drive.client import (
    ByteStream,
    ChangesTokenExpiredError,
    DriveError,
    DriveFullError,
    DriveNotFoundError,
    DriveRateLimitedError,
    DriveSignInError,
    DriveUnavailableError,
)
from triptych.drive.model import FOLDER_MIME, Change, ChangesPage, DriveFile, FilesPage
from triptych.drive.oauth import (
    HttpResponse,
    HttpTransport,
    OAuthClientConfig,
    UrllibTransport,
    refresh_tokens,
)
from triptych.media.formats import MIME, ext_of

DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"

FILE_FIELDS = (
    "id,name,mimeType,parents,size,md5Checksum,modifiedTime,trashed,hasThumbnail,thumbnailLink,"
    "appProperties,imageMediaMetadata(width,height,rotation,time,cameraMake,cameraModel),"
    "videoMediaMetadata(width,height,durationMillis)"
)

COST_LIST = 100
COST_EDIT = 50
COST_DOWNLOAD = 200
UPLOAD_CHUNK_BYTES = 32 * 256 * 1024
DEFAULT_UNITS_PER_MIN = 260_000  # 80% of Drive's 325,000 units/min per-user quota
TOKEN_REFRESH_MARGIN_S = 60
_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"})


class RateLimiter:
    def __init__(
        self,
        units_per_minute: int = DEFAULT_UNITS_PER_MIN,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._capacity = float(units_per_minute)
        self._rate = float(units_per_minute) / 60.0
        self._tokens = float(units_per_minute)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self, cost: int, *, interactive: bool = False) -> None:
        if self._rate <= 0:
            return
        needed = float(cost)
        while True:
            with self._lock:
                now = self._clock()
                elapsed = max(0.0, now - self._last)
                self._last = now
                self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
                floor = 0.0 if interactive else self._capacity * 0.2
                if self._tokens - needed >= floor or (interactive and self._tokens >= needed):
                    self._tokens -= needed
                    return
                deficit = needed - (self._tokens - floor)
                wait_s = max(0.01, deficit / self._rate)
            self._sleep(wait_s)


def _parse_iso_ms(raw: Any) -> int:
    if not raw or not isinstance(raw, str):
        return 0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _parse_exif_ms(raw: Any) -> int | None:
    if not raw or not isinstance(raw, str):
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw[:19], fmt).replace(tzinfo=UTC)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    parsed = _parse_iso_ms(raw)
    return parsed or None


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_map(value: Any) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _parse_file(raw: Mapping[str, Any]) -> DriveFile:
    img_map = _as_map(raw.get("imageMediaMetadata"))
    vid_map = _as_map(raw.get("videoMediaMetadata"))
    width = _int_or_none(img_map.get("width")) or _int_or_none(vid_map.get("width"))
    height = _int_or_none(img_map.get("height")) or _int_or_none(vid_map.get("height"))
    if (_int_or_none(img_map.get("rotation")) or 0) % 2:
        width, height = height, width
    duration_ms = _int_or_none(vid_map.get("durationMillis"))
    taken_ms = _parse_exif_ms(img_map.get("time"))
    make = str(img_map.get("cameraMake") or "").strip()
    model = str(img_map.get("cameraModel") or "").strip()
    camera = f"{make} {model}".strip() if make or model else None
    parents = tuple(str(p) for p in _as_list(raw.get("parents")))
    props = {str(k): str(v) for k, v in _as_map(raw.get("appProperties")).items()}
    has_thumb = bool(raw.get("hasThumbnail") or raw.get("thumbnailLink"))
    return DriveFile(
        id=str(raw["id"]),
        name=str(raw.get("name") or ""),
        mime_type=str(raw.get("mimeType") or "application/octet-stream"),
        parents=parents,
        size=int(raw.get("size") or 0),
        md5=str(raw["md5Checksum"]) if raw.get("md5Checksum") else None,
        modified_ms=_parse_iso_ms(raw.get("modifiedTime")),
        width=width,
        height=height,
        duration_ms=duration_ms,
        taken_ms=taken_ms,
        camera=camera,
        has_thumbnail=has_thumb,
        trashed=bool(raw.get("trashed")),
        app_properties=props,
    )


def _error_reasons(resp: HttpResponse) -> tuple[str, set[str]]:
    try:
        payload = resp.json()
    except (ValueError, UnicodeDecodeError):
        return resp.body.decode("utf-8", errors="replace")[:200], set()
    root = _as_map(payload)
    if not root:
        return "", set()
    err = _as_map(root.get("error"))
    if err:
        message = str(err.get("message") or "")
        reasons = {
            str(_as_map(item).get("reason") or "")
            for item in _as_list(err.get("errors"))
            if _as_map(item).get("reason")
        }
        return message, reasons
    return str(root.get("error") or ""), set()


def _multipart_related(metadata: Mapping[str, Any], data: bytes, mime_type: str) -> tuple[bytes, str]:
    boundary = f"triptych_{secrets.token_hex(12)}"
    meta_bytes = json.dumps(metadata).encode("utf-8")
    body = b"".join(
        [
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode(),
            meta_bytes,
            f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode(),
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    return body, f"multipart/related; boundary={boundary}"


def _escape_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def fetch_account_and_root(access_token: str, transport: HttpTransport) -> tuple[str, str]:
    headers = {"Authorization": f"Bearer {access_token}"}
    about_url = f"{DRIVE_API}/about?{urllib.parse.urlencode({'fields': 'user(emailAddress)'})}"
    about_resp = transport.request("GET", about_url, headers=headers)
    if about_resp.status >= 400:
        msg, _ = _error_reasons(about_resp)
        raise DriveError(f"could not read Drive profile ({about_resp.status}): {msg}")
    about = _as_map(about_resp.json())
    email = str(_as_map(about.get("user")).get("emailAddress") or "")
    if not email:
        raise DriveError("Google Drive profile missing email address")

    root_url = f"{DRIVE_API}/files/root?{urllib.parse.urlencode({'fields': 'id'})}"
    root_resp = transport.request("GET", root_url, headers=headers)
    if root_resp.status >= 400:
        msg, _ = _error_reasons(root_resp)
        raise DriveError(f"could not read Drive root folder ({root_resp.status}): {msg}")
    root_id = str(root_resp.json().get("id") or "")
    if not root_id:
        raise DriveError("Google Drive root response missing id")
    return email, root_id


class GoogleDriveClient:
    """Production Google Drive v3 API client implementing DriveClient."""

    def __init__(
        self,
        *,
        oauth_config: OAuthClientConfig,
        access_token: str,
        refresh_token: str,
        expires_at: int,
        account_email: str,
        root_folder_id: str,
        transport: HttpTransport | None = None,
        on_token_refresh: Callable[[str, str, int], None] | None = None,
        rate_limiter: RateLimiter | None = None,
        wall_clock: Callable[[], float] = time.time,
        page_size: int = 1000,
    ) -> None:
        self._oauth = oauth_config
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._expires_at = expires_at
        self._account = account_email
        self._root_id = root_folder_id
        self._transport: HttpTransport = transport or UrllibTransport()
        self._on_token_refresh = on_token_refresh
        self._limiter = rate_limiter or RateLimiter()
        self._wall_clock = wall_clock
        self._page_size = page_size
        self._token_lock = threading.Lock()
        self._thumb_links: dict[str, str] = {}
        self._appdata_ids: dict[str, str] = {}

    def account(self) -> str:
        return self._account

    def root_id(self) -> str:
        return self._root_id

    def _bearer(self, *, force_refresh: bool = False) -> str:
        with self._token_lock:
            now = int(self._wall_clock())
            if not force_refresh and self._access_token and now < self._expires_at - TOKEN_REFRESH_MARGIN_S:
                return self._access_token
            refreshed = refresh_tokens(self._oauth, self._refresh_token, self._transport, now_s=now)
            self._access_token = refreshed.access_token
            self._refresh_token = refreshed.refresh_token
            self._expires_at = refreshed.expires_at
            if self._on_token_refresh is not None:
                self._on_token_refresh(self._access_token, self._refresh_token, self._expires_at)
            return self._access_token

    def _request(
        self,
        method: str,
        url: str,
        *,
        cost: int,
        interactive: bool = False,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
        allow_404: bool = False,
        allow_416: bool = False,
    ) -> HttpResponse:
        self._limiter.acquire(cost, interactive=interactive)
        token = self._bearer()
        req_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
        resp = self._transport.request(method, url, headers=req_headers, body=body, timeout=timeout)
        if resp.status == 401:
            token = self._bearer(force_refresh=True)
            req_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
            resp = self._transport.request(method, url, headers=req_headers, body=body, timeout=timeout)

        if resp.status < 400 or (allow_404 and resp.status == 404) or (allow_416 and resp.status == 416):
            return resp

        msg, reasons = _error_reasons(resp)
        if resp.status == 404:
            raise DriveNotFoundError(msg or url)
        if resp.status == 410:
            raise ChangesTokenExpiredError(msg or "changes token expired")
        if resp.status == 429 or (resp.status == 403 and bool(reasons & _RATE_LIMIT_REASONS)):
            raise DriveRateLimitedError(msg or "rate limit exceeded")
        if resp.status == 403 and "storageQuotaExceeded" in reasons:
            raise DriveFullError(msg or "Drive storage is full")
        if resp.status == 401:
            raise DriveSignInError(msg or "Drive sign-in expired")
        if resp.status >= 500 or resp.status == 408:
            raise DriveUnavailableError(f"Drive API error ({resp.status}): {msg}")
        raise DriveError(f"Drive API error ({resp.status}): {msg}")

    def _cache_thumb_link(self, raw: Mapping[str, Any]) -> None:
        fid = raw.get("id")
        link = raw.get("thumbnailLink")
        if isinstance(fid, str) and isinstance(link, str) and link:
            self._thumb_links[fid] = link

    def start_page_token(self) -> str:
        url = f"{DRIVE_API}/changes/startPageToken"
        resp = self._request("GET", url, cost=COST_LIST)
        token = resp.json().get("startPageToken")
        if not token:
            raise DriveError("Drive startPageToken response missing token")
        return str(token)

    def list_files(self, page_token: str | None) -> FilesPage:
        params: dict[str, str] = {
            "q": "trashed = false",
            "spaces": "drive",
            "pageSize": str(self._page_size),
            "fields": f"nextPageToken,files({FILE_FIELDS})",
        }
        if page_token is not None:
            params["pageToken"] = page_token
        url = f"{DRIVE_API}/files?{urllib.parse.urlencode(params)}"
        resp = self._request("GET", url, cost=COST_LIST)
        data = resp.json()
        files: list[DriveFile] = []
        for raw in _as_list(data.get("files")):
            item = _as_map(raw)
            if not item or str(item.get("id") or "") == self._root_id:
                continue
            self._cache_thumb_link(item)
            files.append(_parse_file(item))
        next_token = data.get("nextPageToken")
        return FilesPage(files=files, next_page_token=str(next_token) if next_token else None)

    def changes(self, page_token: str) -> ChangesPage:
        params = {
            "pageToken": page_token,
            "spaces": "drive",
            "pageSize": str(self._page_size),
            "includeRemoved": "true",
            "fields": f"nextPageToken,newStartPageToken,changes(fileId,removed,file({FILE_FIELDS}))",
        }
        url = f"{DRIVE_API}/changes?{urllib.parse.urlencode(params)}"
        try:
            resp = self._request("GET", url, cost=COST_LIST)
        except DriveError as exc:
            if "pageToken" in str(exc) or "Invalid Value" in str(exc):
                raise ChangesTokenExpiredError(str(exc)) from exc
            raise
        data = resp.json()
        changes: list[Change] = []
        for raw_item in _as_list(data.get("changes")):
            item = _as_map(raw_item)
            if not item:
                continue
            fid = str(item.get("fileId") or "")
            removed = bool(item.get("removed"))
            raw_file = _as_map(item.get("file"))
            parsed: DriveFile | None = None
            if raw_file and not removed:
                self._cache_thumb_link(raw_file)
                parsed = _parse_file(raw_file)
            changes.append(Change(file_id=fid, removed=removed, file=parsed))
        next_token = data.get("nextPageToken")
        new_start = data.get("newStartPageToken")
        return ChangesPage(
            changes=changes,
            next_page_token=str(next_token) if next_token else None,
            new_start_page_token=str(new_start) if new_start else None,
        )

    def thumbnail(self, file_id: str) -> bytes | None:
        link = self._thumb_links.get(file_id)
        if not link:
            params = urllib.parse.urlencode({"fields": "id,hasThumbnail,thumbnailLink"})
            url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}?{params}"
            resp = self._request("GET", url, cost=COST_LIST, interactive=True, allow_404=True)
            if resp.status == 404:
                return None
            raw = resp.json()
            self._cache_thumb_link(raw)
            link = self._thumb_links.get(file_id)
            if not link:
                return None
        thumb_resp = self._request("GET", link, cost=COST_DOWNLOAD, interactive=True, allow_404=True)
        if thumb_resp.status == 404 or not thumb_resp.body:
            self._thumb_links.pop(file_id, None)
            return None
        return thumb_resp.body

    def download(self, file_id: str, start: int, end: int) -> bytes:
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}?alt=media"
        resp = self._request(
            "GET",
            url,
            cost=COST_DOWNLOAD,
            interactive=True,
            headers={"Range": f"bytes={start}-{end}"},
            allow_416=True,
        )
        if resp.status == 416:
            return b""
        want = end - start + 1
        if resp.status == 206:
            if len(resp.body) < 1:
                raise DriveError(f"empty ranged body for {file_id}")
            cr = resp.headers.get("content-range", "")
            if cr.startswith("bytes "):
                try:
                    span = cr[6:].split("/", 1)[0]
                    got_start = int(span.split("-", 1)[0])
                except ValueError as exc:
                    raise DriveError(f"malformed Content-Range for {file_id}: {cr}") from exc
                if got_start != start:
                    raise DriveError(f"unexpected Content-Range {cr} for request {start}-{end}")
                return resp.body[:want]
            if len(resp.body) == want:
                return resp.body
            raise DriveError(f"206 response missing Content-Range for {file_id} range {start}-{end}")
        if resp.status == 200:
            body = resp.body
            if len(body) == want:
                return body
            if len(body) > end:
                return body[start : end + 1]
            raise DriveError(f"unexpected 200 body length {len(body)} for range {start}-{end}")
        raise DriveError(f"unexpected download status {resp.status} for {file_id}")

    def get(self, file_id: str) -> DriveFile:
        params = urllib.parse.urlencode({"fields": FILE_FIELDS})
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}?{params}"
        resp = self._request("GET", url, cost=COST_LIST, interactive=True)
        raw = resp.json()
        self._cache_thumb_link(raw)
        return _parse_file(raw)

    def _patch_file(
        self, file_id: str, payload: Mapping[str, Any], *, query: Mapping[str, str] | None = None
    ) -> DriveFile:
        params = {"fields": FILE_FIELDS, **(query or {})}
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}?{urllib.parse.urlencode(params)}"
        resp = self._request(
            "PATCH",
            url,
            cost=COST_EDIT,
            headers={"Content-Type": "application/json; charset=UTF-8"},
            body=json.dumps(payload).encode("utf-8"),
        )
        raw = resp.json()
        self._cache_thumb_link(raw)
        return _parse_file(raw)

    def rename(self, file_id: str, name: str) -> DriveFile:
        return self._patch_file(file_id, {"name": name})

    def move(self, file_id: str, new_parent: str, old_parent: str | None) -> DriveFile:
        remove_parent = old_parent
        if remove_parent is None:
            current = self.get(file_id)
            remove_parent = ",".join(current.parents) if current.parents else None
        query: dict[str, str] = {"addParents": new_parent}
        if remove_parent:
            query["removeParents"] = remove_parent
        return self._patch_file(file_id, {}, query=query)

    def set_trashed(self, file_id: str, trashed: bool) -> DriveFile:
        return self._patch_file(file_id, {"trashed": trashed})

    def list_trashed(self, page_token: str | None) -> FilesPage:
        params: dict[str, str] = {
            "q": "trashed = true",
            "spaces": "drive",
            "pageSize": str(self._page_size),
            "fields": f"nextPageToken,files({FILE_FIELDS})",
        }
        if page_token is not None:
            params["pageToken"] = page_token
        url = f"{DRIVE_API}/files?{urllib.parse.urlencode(params)}"
        resp = self._request("GET", url, cost=COST_LIST)
        data = resp.json()
        files: list[DriveFile] = []
        for raw in _as_list(data.get("files")):
            item = _as_map(raw)
            if not item:
                continue
            self._cache_thumb_link(item)
            files.append(_parse_file(item))
        next_token = data.get("nextPageToken")
        return FilesPage(files=files, next_page_token=str(next_token) if next_token else None)

    def delete(self, file_id: str) -> None:
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}"
        self._request("DELETE", url, cost=COST_EDIT, allow_404=True)

    def create_folder(self, name: str, parent: str) -> DriveFile:
        params = urllib.parse.urlencode({"fields": FILE_FIELDS})
        url = f"{DRIVE_API}/files?{params}"
        resp = self._request(
            "POST",
            url,
            cost=COST_EDIT,
            headers={"Content-Type": "application/json; charset=UTF-8"},
            body=json.dumps({"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}).encode("utf-8"),
        )
        return _parse_file(resp.json())

    def upload(self, name: str, data: bytes, parent: str, app_properties: Mapping[str, str] | None = None) -> DriveFile:
        mime = MIME.get(ext_of(name), "application/octet-stream")
        metadata: dict[str, Any] = {"name": name, "parents": [parent]}
        if app_properties:
            metadata["appProperties"] = dict(app_properties)
        body, content_type = _multipart_related(metadata, data, mime)
        params = urllib.parse.urlencode({"uploadType": "multipart", "fields": FILE_FIELDS})
        url = f"{DRIVE_UPLOAD_API}/files?{params}"
        resp = self._request(
            "POST",
            url,
            cost=COST_EDIT,
            headers={"Content-Type": content_type},
            body=body,
            timeout=300.0,
        )
        raw = resp.json()
        self._cache_thumb_link(raw)
        return _parse_file(raw)

    def find_by_property(self, parent: str, key: str, value: str) -> DriveFile | None:
        query = (
            f"'{_escape_query(parent)}' in parents and trashed = false and "
            f"appProperties has {{ key='{_escape_query(key)}' and value='{_escape_query(value)}' }}"
        )
        params = urllib.parse.urlencode({"q": query, "pageSize": "1", "fields": f"files({FILE_FIELDS})"})
        resp = self._request("GET", f"{DRIVE_API}/files?{params}", cost=COST_LIST)
        files = _as_list(resp.json().get("files"))
        if not files:
            return None
        raw = _as_map(files[0])
        self._cache_thumb_link(raw)
        return _parse_file(raw)

    def upload_stream(
        self,
        name: str,
        stream: ByteStream,
        size: int,
        parent: str,
        app_properties: Mapping[str, str] | None = None,
    ) -> DriveFile:
        mime = MIME.get(ext_of(name), "application/octet-stream")
        metadata: dict[str, Any] = {"name": name, "parents": [parent]}
        if app_properties:
            metadata["appProperties"] = dict(app_properties)
        params = urllib.parse.urlencode({"uploadType": "resumable", "fields": FILE_FIELDS})
        started = self._request(
            "POST",
            f"{DRIVE_UPLOAD_API}/files?{params}",
            cost=COST_EDIT,
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": mime,
                "X-Upload-Content-Length": str(size),
            },
            body=json.dumps(metadata).encode("utf-8"),
        )
        session = started.headers.get("location")
        if not session:
            raise DriveError("Drive did not start the upload")
        offset = 0
        while True:
            stream.seek(offset)
            chunk = stream.read(UPLOAD_CHUNK_BYTES)
            if not chunk and offset < size:
                raise DriveError("file ended before the upload finished")
            end = offset + len(chunk)
            content_range = f"bytes {offset}-{end - 1}/{size}" if chunk else f"bytes */{size}"
            try:
                resp = self._request(
                    "PUT", session, cost=COST_EDIT, headers={"Content-Range": content_range}, body=chunk, timeout=300.0
                )
            except (DriveNotFoundError, ChangesTokenExpiredError) as exc:
                raise DriveUnavailableError("the Drive upload session expired") from exc
            if resp.status in (200, 201):
                raw = resp.json()
                self._cache_thumb_link(raw)
                return _parse_file(raw)
            if resp.status != 308:
                raise DriveError(f"Drive upload stopped ({resp.status})")
            received = resp.headers.get("range", "")
            offset = int(received.rsplit("-", 1)[1]) + 1 if "-" in received else 0

    def copy(self, file_id: str, parent: str, name: str) -> DriveFile:
        params = urllib.parse.urlencode({"fields": FILE_FIELDS})
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}/copy?{params}"
        resp = self._request(
            "POST",
            url,
            cost=COST_EDIT,
            headers={"Content-Type": "application/json; charset=UTF-8"},
            body=json.dumps({"name": name, "parents": [parent]}).encode("utf-8"),
        )
        raw = resp.json()
        self._cache_thumb_link(raw)
        return _parse_file(raw)

    def set_properties(self, file_id: str, properties: dict[str, str | None]) -> DriveFile:
        return self._patch_file(file_id, {"appProperties": properties})

    def _find_appdata_id(self, name: str) -> str | None:
        cached = self._appdata_ids.get(name)
        if cached is not None:
            return cached
        params = urllib.parse.urlencode(
            {
                "spaces": "appDataFolder",
                "q": f"name = '{_escape_query(name)}' and trashed = false",
                "pageSize": "1",
                "fields": "files(id,name)",
            }
        )
        url = f"{DRIVE_API}/files?{params}"
        resp = self._request("GET", url, cost=COST_LIST)
        files = resp.json().get("files", [])
        if not files:
            return None
        file_id = str(files[0]["id"])
        self._appdata_ids[name] = file_id
        return file_id

    def read_appdata(self, name: str) -> bytes | None:
        file_id = self._find_appdata_id(name)
        if file_id is None:
            return None
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}?alt=media"
        resp = self._request("GET", url, cost=COST_DOWNLOAD, allow_404=True)
        if resp.status == 404:
            self._appdata_ids.pop(name, None)
            return None
        return resp.body

    def write_appdata(self, name: str, data: bytes) -> None:
        file_id = self._find_appdata_id(name)
        if file_id is not None:
            url = f"{DRIVE_UPLOAD_API}/files/{urllib.parse.quote(file_id, safe='')}?uploadType=media"
            resp = self._request(
                "PATCH",
                url,
                cost=COST_EDIT,
                headers={"Content-Type": "application/json"},
                body=data,
                allow_404=True,
            )
            if resp.status != 404:
                return
            self._appdata_ids.pop(name, None)
        body, content_type = _multipart_related({"name": name, "parents": ["appDataFolder"]}, data, "application/json")
        url = f"{DRIVE_UPLOAD_API}/files?uploadType=multipart&fields=id"
        resp = self._request(
            "POST",
            url,
            cost=COST_EDIT,
            headers={"Content-Type": content_type},
            body=body,
        )
        created_id = resp.json().get("id")
        if created_id:
            self._appdata_ids[name] = str(created_id)

    def list_appdata(self, prefix: str = "") -> list[str]:
        names: list[str] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {
                "spaces": "appDataFolder",
                "q": "trashed = false",
                "pageSize": "1000",
                "fields": "nextPageToken,files(id,name)",
            }
            if page_token is not None:
                params["pageToken"] = page_token
            url = f"{DRIVE_API}/files?{urllib.parse.urlencode(params)}"
            resp = self._request("GET", url, cost=COST_LIST)
            data = resp.json()
            for raw_item in _as_list(data.get("files")):
                item = _as_map(raw_item)
                if not item:
                    continue
                name = str(item.get("name") or "")
                fid = str(item.get("id") or "")
                if name and fid:
                    self._appdata_ids[name] = fid
                if name.startswith(prefix):
                    names.append(name)
            next_token = data.get("nextPageToken")
            if not next_token:
                break
            page_token = str(next_token)
        return sorted(set(names))

    def delete_appdata(self, name: str) -> None:
        file_id = self._find_appdata_id(name)
        if file_id is None:
            return
        url = f"{DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}"
        self._request("DELETE", url, cost=COST_EDIT, allow_404=True)
        self._appdata_ids.pop(name, None)
