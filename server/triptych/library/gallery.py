from __future__ import annotations

import itertools
import json
import re
from collections import Counter
from collections.abc import Iterator
from html.parser import HTMLParser
from http import HTTPStatus
from typing import Any
from urllib.parse import quote, urljoin

from triptych.library.post_client import HttpStatusError, PostClient
from triptych.library.post_page import Media, Post, PostError, in_order
from triptych.library.post_site import GallerySite, PostLink, safe_id

MAX_PAGES = 2000
PROBED_FILES = 3
_ORIGIN = re.compile(r"https?://[\w.-]+(?::\d+)?")
_REFUSED = (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN)


class _GalleryPage(HTMLParser):
    def __init__(self, site: GallerySite) -> None:
        super().__init__()
        self._site = site
        self._player_tag = ""
        self._player_depth = 0
        self._reading: str | None = None
        self._text = {"title": "", "profile": ""}
        self._profile_tag = ""
        self._video_height = -1
        self.has_player = False
        self.video: str | None = None
        self.photo: str | None = None
        self.scripts: list[str] = []

    @property
    def title(self) -> str:
        return " ".join(self._text["title"].split())

    @property
    def profile(self) -> str:
        return self._text["profile"].strip()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        classes = values.get("class", "").split()
        if tag == "script" or (tag == "link" and values.get("rel") == "modulepreload"):
            self.scripts += [address for address in (values.get("src"), values.get("href")) if address]
        elif tag == "h1" and not self.title:
            self._reading = "title"
        elif self._site.profile_class in classes and not self.profile:
            self._reading, self._profile_tag = "profile", tag
        if self._player_depth:
            self._player_depth += tag == self._player_tag
            self._read_player(tag, values)
        elif self._site.player_class in classes and not self.has_player:
            self.has_player, self._player_tag, self._player_depth = True, tag, 1

    def _read_player(self, tag: str, values: dict[str, str]) -> None:
        address = values.get("src", "")
        if not address or address.startswith(("data:", "blob:")):
            return
        if tag in ("video", "source"):
            height = int(values["res"]) if values.get("res", "").isdecimal() else 0
            if height > self._video_height:
                self.video, self._video_height = address, height
        elif tag == "img" and self.photo is None:
            self.photo = address

    def handle_endtag(self, tag: str) -> None:
        if (self._reading == "title" and tag == "h1") or (self._reading == "profile" and tag == self._profile_tag):
            self._reading = None
        if self._player_depth and tag == self._player_tag:
            self._player_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._reading is not None:
            self._text[self._reading] += data


def read_gallery(site: GallerySite, link: PostLink, client: PostClient) -> Post:
    html = client.text(link.url)
    page = _GalleryPage(site)
    page.feed(html)
    page.close()
    if page.has_player:
        file = page.video or page.photo
        if file is None:
            raise PostError("the post has no photos or videos")
        return Post(link.id, page.title, in_order([urljoin(link.url, file)]))
    if not page.profile:
        raise PostError("no post or profile on that page; it may be deleted or need a login")
    origins = _origins(site, link, client, html, page.scripts)
    listing = _Listing(site, client, link, page.profile, _token(site, html))
    return Post(safe_id(page.profile), page.title, listing.media(origins))


def _token(site: GallerySite, html: str) -> str:
    if not site.token_key:
        return ""
    found = re.search(rf'"{re.escape(site.token_key)}"\s*:\s*"([\w.~+/=-]+)"', html)
    if found is None:
        raise PostError("the profile page has no access token under the name set in .env")
    return found[1]


def _origins(site: GallerySite, link: PostLink, client: PostClient, html: str, scripts: list[str]) -> Iterator[str]:
    seen = {site.origin}
    yield site.origin
    for origin in _origins_in(html):
        if origin not in seen:
            seen.add(origin)
            yield origin
    for script in dict.fromkeys(scripts):
        try:
            code = client.text(urljoin(link.url, script))
        except PostError:
            continue
        for origin in _origins_in(code):
            if origin not in seen:
                seen.add(origin)
                yield origin


def _origins_in(text: str) -> list[str]:
    return _ORIGIN.findall(text.replace("\\u002F", "/").replace("\\/", "/"))


class _Listing:
    def __init__(self, site: GallerySite, client: PostClient, link: PostLink, name: str, token: str) -> None:
        self._site = site
        self._client = client
        self._link = link
        self._token = token
        self._path = site.listing.replace("{name}", quote(name, safe=""))

    def media(self, origins: Iterator[str]) -> tuple[Media, ...]:
        for_listing, for_files = itertools.tee(origins)
        paths = self._all_paths(self._listing_origin(for_listing))
        if not paths:
            raise PostError("the profile has no photos or videos")
        base = self._file_origin(for_files, list(paths.values())[:PROBED_FILES])
        return tuple(Media(label, urljoin(f"{base}/", path)) for label, path in paths.items())

    def _listing_origin(self, origins: Iterator[str]) -> str:
        failures: list[PostError] = []
        for origin in origins:
            try:
                self._page(origin, 1)
            except PostError as exc:
                failures.append(exc)
            else:
                return origin
        refused = next((exc for exc in failures if isinstance(exc, HttpStatusError) and exc.status in _REFUSED), None)
        if refused is not None:
            token = "with" if self._token else "without"
            raise PostError(f"the site refused to list the profile's files {token} an access token ({refused.status})")
        raise PostError(f"couldn't find the list of the profile's files on the site ({_tried(failures)})")

    def _file_origin(self, origins: Iterator[str], paths: list[str]) -> str:
        failures: list[PostError] = []
        for origin, path in itertools.product(origins, paths):
            try:
                self._client.check_file(urljoin(f"{origin}/", path))
            except PostError as exc:
                failures.append(exc)
            else:
                return origin
        raise PostError(f"couldn't find where the site keeps the profile's files ({_tried(failures)})")

    def _all_paths(self, origin: str) -> dict[str, str]:
        paths = self._page_zero(origin)
        for number in range(1, MAX_PAGES + 1):
            try:
                found = self._page_with_fresh_token(origin, number)
            except HttpStatusError as exc:
                if exc.status != HTTPStatus.NOT_FOUND:
                    raise PostError(f"page {number} of the profile's files: {exc}") from None
                break
            if not found or (number > 1 and found.keys() <= paths.keys()):
                break
            paths |= found
        return paths

    def _page_zero(self, origin: str) -> dict[str, str]:
        try:
            return self._page(origin, 0)
        except PostError:
            return {}

    def _page_with_fresh_token(self, origin: str, number: int) -> dict[str, str]:
        try:
            return self._page(origin, number)
        except HttpStatusError as exc:
            if not self._token or exc.status not in _REFUSED:
                raise
        self._token = _token(self._site, self._client.text(self._link.url))
        return self._page(origin, number)

    def _page(self, origin: str, number: int) -> dict[str, str]:
        headers = {self._site.token_header: self._token} if self._token else None
        try:
            body: Any = json.loads(self._client.text(f"{origin}{self._path.replace('{page}', str(number))}", headers))
            entries: list[dict[str, Any]] = body[self._site.list_key]
            files = [(safe_id(str(entry["id"])), entry[self._site.file_key]) for entry in entries]
            return {label: str(path) for label, path in files if path}
        except (ValueError, KeyError, TypeError) as exc:
            raise PostError(f"the site sent an unexpected list of files ({type(exc).__name__})") from None


def _tried(failures: list[PostError]) -> str:
    counts = Counter(str(exc) for exc in failures)
    return "; ".join(f"{count}x {reason}" for reason, count in counts.items())
