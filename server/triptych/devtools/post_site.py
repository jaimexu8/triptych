from __future__ import annotations

import io
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast

from PIL import Image

from triptych.library.post_site import PostSite

POST_ID = "Demo1"
POST_TITLE = "Harbour: day/night"

_PAGE = """<!doctype html><title>x</title><h1 class="post-title"> Harbour: day/night </h1>
<div class="post-photo" data-src="/media/before.png"></div>
<div id="post-Demo1" class="wrap">
  <div class="post-item"><div><div class="post-photo" data-src="/media/dawn.png?v=1"><img></div></div></div>
  <div class="post-item"><video><source src="/media/clip_sd.png" res="480"><source src="/media/clip_hd.png" res="720">
  </video></div>
  <div class="post-item"><div class="post-photo" data-src="/media/dusk.png"></div></div>
</div>
<div id="post-Other"><div class="post-item"><div class="post-photo" data-src="/media/other.png"></div></div></div>"""


def _png(name: str) -> bytes:
    shade = sum(name.encode()) % 256
    out = io.BytesIO()
    Image.new("RGB", (24, 16), (shade, 90, 255 - shade)).save(out, format="PNG")
    return out.getvalue()


class FakePostServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.pages = {f"/post/{POST_ID}": _PAGE}
        self.redirects: dict[str, str] = {}
        self.broken: set[str] = set()
        self.truncated: set[str] = set()
        self.requests: list[tuple[str, str]] = []

    @property
    def site(self) -> PostSite:
        return PostSite(
            origin=f"http://127.0.0.1:{self.server_port}",
            post_path="/post/",
            post_id_prefix="post-",
            title_class="post-title",
            group_class="post-item",
            photo_class="post-photo",
        )


class _Handler(BaseHTTPRequestHandler):
    @property
    def fake(self) -> FakePostServer:
        return cast(FakePostServer, self.server)

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        self.fake.requests.append((path, self.headers.get("Referer", "")))
        if path in self.fake.redirects:
            self.send_response(302)
            self.send_header("Location", self.fake.redirects[path])
            self.end_headers()
        elif path in self.fake.pages:
            self._send("text/html; charset=utf-8", self.fake.pages[path].encode())
        elif path.startswith("/media/") and path not in self.fake.broken:
            self._send("image/png", _png(path), cut=path in self.fake.truncated)
        else:
            self.send_error(404)

    def _send(self, content_type: str, body: bytes, *, cut: bool = False) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[: len(body) // 2] if cut else body)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


@contextmanager
def running() -> Generator[FakePostServer]:
    with FakePostServer() as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
