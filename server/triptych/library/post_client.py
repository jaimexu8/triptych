from __future__ import annotations

import http.client
from collections.abc import Callable
from contextlib import closing
from urllib.parse import SplitResult, urljoin, urlsplit

from triptych.library.post_page import Post, PostError, read_post
from triptych.library.post_site import PostSite

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
TIMEOUT_S = 20.0
CHUNK_BYTES = 1024 * 1024
MAX_PAGE_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_REDIRECTS = 5
REDIRECTS = frozenset({301, 302, 303, 307, 308})


class ImportStoppedError(Exception):
    pass


class PostClient:
    def __init__(self, site: PostSite, is_cancelled: Callable[[], bool]) -> None:
        self._site = site
        self._is_cancelled = is_cancelled

    def post(self, post_id: str) -> Post:
        _, body = self._get(self._site.post_url(post_id), MAX_PAGE_BYTES)
        return read_post(self._site, post_id, body.decode("utf-8", errors="replace"))

    def file(self, url: str) -> bytes:
        content_type, body = self._get(url, MAX_FILE_BYTES)
        if content_type.startswith("text/"):
            raise PostError("the site sent a web page instead of the file")
        return body

    def _get(self, url: str, limit: int) -> tuple[str, bytes]:
        try:
            for _ in range(MAX_REDIRECTS + 1):
                target = urlsplit(url)
                if not self._site.serves(target):
                    raise PostError("it is hosted outside the configured site")
                with closing(self._connect(target)) as connection:
                    path = f"{target.path or '/'}{f'?{target.query}' if target.query else ''}"
                    headers = {"User-Agent": USER_AGENT, "Referer": f"{self._site.origin}/"}
                    connection.request("GET", path, headers=headers)
                    response = connection.getresponse()
                    location = response.getheader("Location")
                    if response.status in REDIRECTS and location:
                        url = urljoin(url, location)
                        continue
                    if response.status != http.client.OK:
                        raise PostError(f"the site answered with error {response.status}")
                    return response.getheader("Content-Type", ""), self._read(response, limit)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise PostError(f"couldn't reach the site ({type(exc).__name__})") from exc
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
