from __future__ import annotations

import io
import json
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast
from urllib.parse import quote

from PIL import Image

from triptych.library.post_site import GallerySite, ImportSites, PostSite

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

PROFILE = "Harbour Walks"
TICKET_FIELD = "listingTicket"
TICKET_HEADER = "X-Listing-Ticket"
_PROFILE_PAGE = f"""<!doctype html><script src="/app.js"></script><p class="profile-name"> {PROFILE} </p>
<h1>Walks: 2026</h1><a href="/clip/42"><img src="/media/small.png"></a>
<video src="/media/advert.png"></video><a href="/clip/43"><img src="/media/suggested.png"></a>
<script type="application/json">{{"{TICKET_FIELD}": "%TICKET%"}}</script>"""
_CLIP_PAGE = """<!doctype html><img src="/media/logo.png"><h1>Low tide</h1>
<div class="player big"><div><img src="data:image/png;base64,x"><img src="/media/poster.png">
<video><source src="/media/tide_sd.png" res="480"><source src="/media/tide_hd.png" res="1080"></video></div></div>
<div><video src="/media/advert.png"></video></div>"""
_PHOTO_PAGE = """<!doctype html><h1>Pier</h1><div class="player"><img src="/media/pier.png"></div>"""


def _png(name: str) -> bytes:
    shade = sum(name.encode()) % 256
    out = io.BytesIO()
    Image.new("RGB", (24, 16), (shade, 90, 255 - shade)).save(out, format="PNG")
    return out.getvalue()


class FakePostServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.pages = {
            f"/post/{POST_ID}": _PAGE,
            "/walks": _PROFILE_PAGE,
            "/clip/42": _CLIP_PAGE,
            "/clip/43": _PHOTO_PAGE,
        }
        self.listing = [["media/new one.png", "media/reel.png"], ["media/old.png"]]
        self.first_page = 1
        self.listing_status = 200
        self.tickets = 0
        self.ticket_lasts = 1000
        self.ticket_uses = 0
        self.hosts: dict[str, str] = {}
        self.redirects: dict[str, str] = {}
        self.broken: set[str] = set()
        self.truncated: set[str] = set()
        self.requests: list[tuple[str, str]] = []
        self.downloads: list[str] = []
        self.refuses_head = False
        self.checks_left = 0
        self.checks_browser_after: int | None = None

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

    @property
    def gallery(self) -> GallerySite:
        return GallerySite(
            origin=f"http://127.0.0.1:{self.server_port}",
            player_class="player",
            profile_class="profile-name",
            listing="/api/files/{name}/{page}",
            list_key="items",
            file_key="path",
            token_key=TICKET_FIELD,
            token_header=TICKET_HEADER,
        )

    @property
    def sites(self) -> ImportSites:
        return ImportSites(self.site, self.gallery)

    def page(self, path: str) -> str:
        if "%TICKET%" not in self.pages[path]:
            return self.pages[path]
        self.tickets += 1
        self.ticket_uses = 0
        return self.pages[path].replace("%TICKET%", f"ticket.{self.tickets}")

    def admits(self, given: str | None) -> bool:
        self.ticket_uses += 1
        return given == f"ticket.{self.tickets}" and self.ticket_uses <= self.ticket_lasts

    def listed(self, number: int) -> str:
        page = number - self.first_page
        paths = self.listing[page] if 0 <= page < len(self.listing) else []
        everything = [path for paths in self.listing for path in paths]
        items = [{"id": len(everything) - everything.index(path), "path": path} for path in paths]
        suggested = [{"id": 900, "path": "media/suggested.png"}]
        return json.dumps({"items": items, "page": str(number), "similar": suggested, "adverts": suggested})


class _Handler(BaseHTTPRequestHandler):
    @property
    def fake(self) -> FakePostServer:
        return cast(FakePostServer, self.server)

    def do_HEAD(self) -> None:
        if self.fake.refuses_head:
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)
        else:
            self.do_GET()

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if self.fake.checks_browser_after == len(self.fake.requests) and self.fake.checks_left:
            self.fake.checks_left -= 1
            self._send("text/html", b"<h1>Checking your browser</h1>", status=HTTPStatus.FORBIDDEN)
            return
        self.fake.requests.append((path, self.headers.get("Referer", "")))
        host = (self.headers.get("Host") or "").partition(":")[0]
        home = next((home for prefix, home in self.fake.hosts.items() if path.startswith(prefix)), host)
        listing_path = f"/api/files/{quote(PROFILE)}/"
        if host != home:
            self._send("text/html", b"<h1>Home</h1>")
        elif path.startswith(listing_path) and self.fake.listing_status != HTTPStatus.OK:
            self.send_error(self.fake.listing_status)
        elif path.startswith(listing_path) and not self.fake.admits(self.headers.get(TICKET_HEADER)):
            self.send_error(HTTPStatus.FORBIDDEN)
        elif path.startswith(listing_path):
            self._send("application/json", self.fake.listed(int(path.removeprefix(listing_path))).encode())
        elif path in self.fake.redirects:
            self.send_response(302)
            self.send_header("Location", self.fake.redirects[path])
            self.end_headers()
        elif path in self.fake.pages:
            self._send("text/html; charset=utf-8", self.fake.page(path).encode())
        elif path.startswith("/media/") and path not in self.fake.broken:
            if self.command == "GET":
                self.fake.downloads.append(path)
            self._send("image/png", _png(path), cut=path in self.fake.truncated)
        else:
            self.send_error(404)

    def _send(self, content_type: str, body: bytes, *, cut: bool = False, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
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
