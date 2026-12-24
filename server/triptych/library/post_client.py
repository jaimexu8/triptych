from __future__ import annotations

import http.client
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from http import HTTPStatus
from urllib.parse import SplitResult, quote, urljoin, urlsplit

from triptych.library.pace import Pace, Paces
from triptych.library.post_page import PostError
from triptych.library.post_site import WebSite

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
TIMEOUT_S = 20.0
CHUNK_BYTES = 1024 * 1024
MAX_PAGE_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_REDIRECTS = 5
REDIRECTS = frozenset({301, 302, 303, 307, 308})
URL_SAFE = "/%:@!$&'()*+,;=~?"
PAUSES_S = (60.0, 300.0, 900.0)
LONGEST_PAUSE_S = 3600.0
MAX_CHECK_BYTES = 64 * 1024
MAY_BE_A_CHECK = (HTTPStatus.FORBIDDEN, HTTPStatus.SERVICE_UNAVAILABLE)
CHECK_PHRASES = (b"checking your browser", b"just a moment", b"captcha", b"too many requests")


class ImportStoppedError(Exception):
    pass


class ImportBlockedError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "the site keeps refusing requests for coming too fast; "
            "the import continues after the next unlock, or import the link again later"
        )


class _TooFastError(Exception):
    def __init__(self, host: str, retry_after_s: float) -> None:
        super().__init__()
        self.host = host
        self.retry_after_s = retry_after_s


class HttpStatusError(PostError):
    def __init__(self, status: int) -> None:
        super().__init__(f"the site answered with error {status}")
        self.status = status


class PostClient:
    def __init__(
        self,
        site: WebSite,
        stop: threading.Event,
        *,
        paces: Paces | None = None,
        slot: Callable[[], AbstractContextManager[None]] = nullcontext,
        on_pause: Callable[[bool], None] = lambda _: None,
    ) -> None:
        self._site = site
        self._stop = stop
        self._paces = paces or Paces()
        self._slot = slot
        self._on_pause = on_pause
        self._paused = False

    def text(self, url: str, headers: Mapping[str, str] | None = None) -> str:
        with self._open(url, headers=headers) as response:
            return self._read(response, MAX_PAGE_BYTES).decode("utf-8", errors="replace")

    def file(self, url: str) -> bytes:
        with self._open(url) as response:
            _require_file(response)
            data = self._read(response, MAX_FILE_BYTES)
        if data.startswith(b"#EXTM3U"):
            raise PostError("the video is a streaming playlist, which can't be saved")
        return data

    def check_file(self, url: str) -> None:
        try:
            with self._open(url, "HEAD") as response:
                _require_file(response)
        except HttpStatusError as exc:
            if exc.status == HTTPStatus.NOT_FOUND:
                raise
            with self._open(url) as response:
                _require_file(response)

    @contextmanager
    def _open(
        self, url: str, method: str = "GET", headers: Mapping[str, str] | None = None
    ) -> Generator[http.client.HTTPResponse]:
        for pause_s in (*PAUSES_S, None):
            try:
                with self._request(url, method, headers or {}) as response:
                    yield response
                    return
            except _TooFastError as exc:
                if pause_s is None:
                    break
                self._pace(exc.host).back_off(min(max(pause_s, exc.retry_after_s), LONGEST_PAUSE_S))
            self._show_pause(True)
        raise ImportBlockedError

    def _pace(self, host: str) -> Pace:
        serves_pages = host == urlsplit(self._site.origin).netloc
        return self._paces.of(host, self._site.delay_s if serves_pages else self._site.file_delay_s)

    def _wait(self, host: str) -> None:
        ready = self._pace(host).wait(self._stop)
        self._show_pause(False)
        if not ready:
            raise ImportStoppedError

    def _show_pause(self, paused: bool) -> None:
        if paused != self._paused:
            self._paused = paused
            self._on_pause(paused)

    @contextmanager
    def _request(self, url: str, method: str, headers: Mapping[str, str]) -> Generator[http.client.HTTPResponse]:
        sent = {"User-Agent": USER_AGENT, "Referer": f"{self._site.origin}/", **headers}
        try:
            for _ in range(MAX_REDIRECTS + 1):
                target = urlsplit(url)
                if not self._site.serves(target):
                    raise PostError("it is hosted outside the configured site")
                self._wait(target.netloc)
                with self._slot(), closing(self._connect(target)) as connection:
                    path = f"{target.path or '/'}{f'?{target.query}' if target.query else ''}"
                    connection.request(method, quote(path, safe=URL_SAFE), headers=sent)
                    response = connection.getresponse()
                    location = response.getheader("Location")
                    if response.status in REDIRECTS and location:
                        url = urljoin(url, location)
                        continue
                    if response.status != http.client.OK:
                        _refuse(response, target.netloc)
                    yield response
                    return
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise PostError(f"couldn't reach the site ({type(exc).__name__})") from None
        raise PostError("the site redirected too many times")

    def _connect(self, target: SplitResult) -> http.client.HTTPConnection:
        kind = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
        return kind(target.hostname or "", target.port, timeout=TIMEOUT_S)

    def _read(self, response: http.client.HTTPResponse, limit: int) -> bytes:
        expected = response.length
        chunks: list[bytes] = []
        size = 0
        while chunk := response.read(CHUNK_BYTES):
            if self._stop.is_set():
                raise ImportStoppedError
            size += len(chunk)
            if size > limit:
                raise PostError(f"it is larger than {limit // (1024 * 1024)} MB")
            chunks.append(chunk)
        if expected is not None and size != expected:
            raise PostError("the download was cut off")
        return b"".join(chunks)


def _refuse(response: http.client.HTTPResponse, host: str) -> None:
    status = response.status
    checking = status in MAY_BE_A_CHECK and any(
        phrase in response.read(MAX_CHECK_BYTES).lower() for phrase in CHECK_PHRASES
    )
    if checking or status == HTTPStatus.TOO_MANY_REQUESTS:
        after = response.getheader("Retry-After", "")
        raise _TooFastError(host, float(after) if after.isdecimal() else 0.0)
    raise HttpStatusError(status)


def _require_file(response: http.client.HTTPResponse) -> None:
    if response.getheader("Content-Type", "").startswith(("text/", "application/json")):
        raise PostError("the site sent a web page instead of the file")
