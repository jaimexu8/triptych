from __future__ import annotations

import base64
import hashlib
import http.client
import json
import secrets
import select
import threading
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from triptych.catalog.db import Connection, transaction
from triptych.drive.client import DriveError, DriveOfflineError, DriveSignInError, DriveUnavailableError

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_EXCHANGE_URL = "https://oauth2.googleapis.com/token"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
DEFAULT_SCOPES = (
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/drive.appdata",
)
FLOW_TTL_S = 600.0


class OAuthError(DriveSignInError):
    pass


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse: ...


type _ConnKey = tuple[str, str, int]


def _dropped(conn: http.client.HTTPConnection) -> bool:
    sock = conn.sock
    if sock is None:
        return True
    try:
        readable, _, _ = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return True
    return bool(readable)


class UrllibTransport:
    """Keeps one open connection per host and thread, so repeated Drive calls skip the TCP and TLS handshake."""

    def __init__(self) -> None:
        self._local = threading.local()

    def _pool(self) -> dict[_ConnKey, http.client.HTTPConnection]:
        pool: dict[_ConnKey, http.client.HTTPConnection] | None = getattr(self._local, "pool", None)
        if pool is None:
            pool = {}
            self._local.pool = pool
        return pool

    def _connection(self, key: _ConnKey, timeout: float) -> http.client.HTTPConnection:
        pool = self._pool()
        conn = pool.get(key)
        if conn is not None and _dropped(conn):
            conn.close()
            conn = None
        if conn is None:
            scheme, host, port = key
            conn = (
                http.client.HTTPSConnection(host, port, timeout=timeout)
                if scheme == "https"
                else http.client.HTTPConnection(host, port, timeout=timeout)
            )
            pool[key] = conn
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise DriveError(f"unsupported URL scheme: {parsed.scheme}")
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        key = (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        conn = self._connection(key, timeout)
        try:
            conn.request(method, path, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            raw_headers = {k.lower(): v for k, v in resp.getheaders()}
            data = resp.read()
        except (http.client.HTTPException, TimeoutError, OSError) as exc:
            conn.close()
            self._pool().pop(key, None)
            raise DriveOfflineError(f"network error: {type(exc).__name__}") from exc
        if resp.will_close:
            conn.close()
            self._pool().pop(key, None)
        return HttpResponse(int(resp.status), raw_headers, data)


@dataclass(frozen=True)
class OAuthClientConfig:
    client_id: str
    client_secret: str
    auth_uri: str = GOOGLE_AUTH_URL
    token_uri: str = GOOGLE_EXCHANGE_URL


@dataclass(frozen=True)
class OAuthTokens:
    access_token: str
    refresh_token: str
    expires_at: int
    scopes: str


@dataclass(frozen=True)
class OAuthRecord:
    client_id: str
    client_secret: str
    token_uri: str
    refresh_token: str
    access_token: str
    expires_at: int
    account: str
    root_folder_id: str
    scopes: str

    @property
    def client_config(self) -> OAuthClientConfig:
        return OAuthClientConfig(
            client_id=self.client_id,
            client_secret=self.client_secret,
            token_uri=self.token_uri,
        )


@dataclass(frozen=True)
class PendingOAuthFlow:
    state: str
    code_verifier: str
    redirect_uri: str
    config: OAuthClientConfig
    created_at: float


def parse_client_config(raw: str | Mapping[str, Any]) -> OAuthClientConfig:
    parsed: Any
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OAuthError("invalid OAuth client JSON") from exc
    else:
        parsed = raw
    if not isinstance(parsed, Mapping):
        raise OAuthError("OAuth client config must be a JSON object")
    root = cast(Mapping[str, Any], parsed)
    section: Mapping[str, Any] = root
    for key in ("installed", "web"):
        nested = root.get(key)
        if isinstance(nested, Mapping):
            section = cast(Mapping[str, Any], nested)
            break
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise OAuthError("OAuth client config must include client_id and client_secret")
    auth_uri = str(section.get("auth_uri") or GOOGLE_AUTH_URL).strip()
    token_uri = str(section.get("token_uri") or GOOGLE_EXCHANGE_URL).strip()
    return OAuthClientConfig(
        client_id=client_id,
        client_secret=client_secret,
        auth_uri=auth_uri,
        token_uri=token_uri,
    )


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_auth_flow(
    config: OAuthClientConfig,
    redirect_uri: str,
    *,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    now: float | None = None,
) -> tuple[PendingOAuthFlow, str]:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    params = urllib.parse.urlencode(
        {
            "client_id": config.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            "prompt": "select_account consent",
            "state": state,
            "code_challenge": _pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
    )
    sep = "&" if "?" in config.auth_uri else "?"
    url = f"{config.auth_uri}{sep}{params}"
    flow = PendingOAuthFlow(
        state=state,
        code_verifier=verifier,
        redirect_uri=redirect_uri,
        config=config,
        created_at=time.monotonic() if now is None else now,
    )
    return flow, url


def _post_form(transport: HttpTransport, url: str, form: dict[str, str]) -> dict[str, Any]:
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    resp = transport.request(
        "POST",
        url,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=encoded,
    )
    if resp.status >= 400:
        detail = _error_description(resp)
        if resp.status >= 500 or resp.status in (408, 429):
            raise DriveUnavailableError(f"OAuth token request failed ({resp.status}): {detail}")
        raise OAuthError(f"OAuth token request failed ({resp.status}): {detail}")
    data: Any = resp.json()
    if not isinstance(data, dict):
        raise OAuthError("unexpected OAuth token response")
    return cast(dict[str, Any], data)


def _error_description(resp: HttpResponse) -> str:
    try:
        data = resp.json()
    except (ValueError, UnicodeDecodeError):
        return resp.body.decode("utf-8", errors="replace")[:200] or "unknown error"
    if isinstance(data, dict):
        mapping = cast(dict[str, Any], data)
        desc = mapping.get("error_description") or mapping.get("error")
        if desc:
            return str(desc)
    return resp.body.decode("utf-8", errors="replace")[:200] or "unknown error"


def exchange_code(
    flow: PendingOAuthFlow,
    code: str,
    transport: HttpTransport,
    *,
    now_s: int | None = None,
) -> OAuthTokens:
    data = _post_form(
        transport,
        flow.config.token_uri,
        {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": flow.config.client_id,
            "client_secret": flow.config.client_secret,
            "redirect_uri": flow.redirect_uri,
            "code_verifier": flow.code_verifier,
        },
    )
    access_token = str(data.get("access_token") or "")
    refresh_token = str(data.get("refresh_token") or "")
    if not access_token or not refresh_token:
        raise OAuthError("OAuth response missing access_token or refresh_token")
    expires_in = int(data.get("expires_in") or 3600)
    current = int(time.time()) if now_s is None else now_s
    scopes = str(data.get("scope") or " ".join(DEFAULT_SCOPES))
    return OAuthTokens(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=current + expires_in,
        scopes=scopes,
    )


def refresh_tokens(
    config: OAuthClientConfig,
    refresh_token: str,
    transport: HttpTransport,
    *,
    now_s: int | None = None,
) -> OAuthTokens:
    data = _post_form(
        transport,
        config.token_uri,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": config.client_id,
            "client_secret": config.client_secret,
        },
    )
    access_token = str(data.get("access_token") or "")
    if not access_token:
        raise OAuthError("OAuth refresh response missing access_token")
    new_refresh = str(data.get("refresh_token") or refresh_token)
    expires_in = int(data.get("expires_in") or 3600)
    current = int(time.time()) if now_s is None else now_s
    scopes = str(data.get("scope") or " ".join(DEFAULT_SCOPES))
    return OAuthTokens(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_at=current + expires_in,
        scopes=scopes,
    )


def revoke_token(token: str, transport: HttpTransport) -> None:
    if not token:
        return
    try:
        transport.request(
            "POST",
            REVOKE_URI,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urllib.parse.urlencode({"token": token}).encode("utf-8"),
            timeout=10.0,
        )
    except DriveError:
        return


def load_oauth_record(conn: Connection) -> OAuthRecord | None:
    row = conn.execute("SELECT * FROM drive_oauth WHERE id = 1").fetchone()
    if row is None:
        return None
    return OAuthRecord(
        client_id=str(row["client_id"]),
        client_secret=str(row["client_secret"]),
        token_uri=str(row["token_uri"]),
        refresh_token=str(row["refresh_token"]),
        access_token=str(row["access_token"]),
        expires_at=int(row["expires_at"]),
        account=str(row["account"]),
        root_folder_id=str(row["root_folder_id"]),
        scopes=str(row["scopes"]),
    )


def save_oauth_record(conn: Connection, record: OAuthRecord) -> None:
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO drive_oauth (
                id, client_id, client_secret, token_uri, refresh_token,
                access_token, expires_at, account, root_folder_id, scopes
            )
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                client_id = excluded.client_id,
                client_secret = excluded.client_secret,
                token_uri = excluded.token_uri,
                refresh_token = excluded.refresh_token,
                access_token = excluded.access_token,
                expires_at = excluded.expires_at,
                account = excluded.account,
                root_folder_id = excluded.root_folder_id,
                scopes = excluded.scopes
            """,
            (
                record.client_id,
                record.client_secret,
                record.token_uri,
                record.refresh_token,
                record.access_token,
                record.expires_at,
                record.account,
                record.root_folder_id,
                record.scopes,
            ),
        )


def update_oauth_tokens(conn: Connection, access_token: str, refresh_token: str, expires_at: int) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE drive_oauth SET access_token = ?, refresh_token = ?, expires_at = ? WHERE id = 1",
            (access_token, refresh_token, expires_at),
        )


def delete_oauth_record(conn: Connection) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM drive_oauth WHERE id = 1")
