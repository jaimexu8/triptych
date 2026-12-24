from __future__ import annotations

import http.client
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from http import HTTPStatus
from urllib.parse import SplitResult, quote, urljoin, urlsplit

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


class ImportStoppedError(Exception):
    pass


class HttpStatusError(PostError):
    def __init__(self, status: int) -> None:
        super().__init__(f"the site answered with error {status}")
        self.status = status


class PostClient:
    def __init__(self, site: WebSite, is_cancelled: Callable[[], bool]) -> None:
        self._site = site
        self._is_cancelled = is_cancelled

    def text(self, url: str) -> str:
        with self._open(url) as response:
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
    def _open(self, url: str, method: str = "GET") -> Generator[http.client.HTTPResponse]:
        try:
            for _ in range(MAX_REDIRECTS + 1):
                target = urlsplit(url)
                if not self._site.serves(target):
                    raise PostError("it is hosted outside the configured site")
                with closing(self._connect(target)) as connection:
                    path = f"{target.path or '/'}{f'?{target.query}' if target.query else ''}"
                    headers = {"User-Agent": USER_AGENT, "Referer": f"{self._site.origin}/"}
                    connection.request(method, quote(path, safe=URL_SAFE), headers=headers)
                    response = connection.getresponse()
                    location = response.getheader("Location")
                    if response.status in REDIRECTS and location:
                        url = urljoin(url, location)
                        continue
                    if response.status != http.client.OK:
                        raise HttpStatusError(response.status)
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
            if self._is_cancelled():
                raise ImportStoppedError
            size += len(chunk)
            if size > limit:
                raise PostError(f"it is larger than {limit // (1024 * 1024)} MB")
            chunks.append(chunk)
        if expected is not None and size != expected:
            raise PostError("the download was cut off")
        return b"".join(chunks)


def _require_file(response: http.client.HTTPResponse) -> None:
    if response.getheader("Content-Type", "").startswith(("text/", "application/json")):
        raise PostError("the site sent a web page instead of the file")
