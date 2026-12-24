from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

from triptych.library.post_site import PostLink, PostSite


class PostError(Exception):
    pass


@dataclass(frozen=True)
class Media:
    label: str
    url: str


@dataclass(frozen=True)
class Post:
    id: str
    title: str
    media: tuple[Media, ...]


def in_order(urls: Iterable[str]) -> tuple[Media, ...]:
    return tuple(Media(f"{position:03d}", url) for position, url in enumerate(dict.fromkeys(urls), start=1))


@dataclass
class _Group:
    photos: list[str] = field(default_factory=list[str])
    video: str | None = None
    video_height: int = -1


class _PostReader(HTMLParser):
    def __init__(self, site: PostSite, post_id: str) -> None:
        super().__init__()
        self._site = site
        self._container = f"{site.post_id_prefix}{post_id}"
        self._open_divs = 0
        self._in_title = False
        self.found = False
        self.title = ""
        self.groups: list[_Group] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        classes = values.get("class", "").split()
        if tag == "h1":
            self._in_title = self._site.title_class in classes
        elif tag == "div":
            self._open_div(values, classes)
        elif tag == "source" and self._open_divs and self.groups and values.get("src"):
            height = int(values["res"]) if values.get("res", "").isdecimal() else 0
            group = self.groups[-1]
            if height > group.video_height:
                group.video, group.video_height = values["src"], height

    def _open_div(self, values: dict[str, str], classes: list[str]) -> None:
        if not self._open_divs:
            if self.found or values.get("id") != self._container:
                return
            self.found = True
        self._open_divs += 1
        if self._site.group_class in classes:
            self.groups.append(_Group())
        elif self._site.photo_class in classes and self.groups and values.get("data-src"):
            self.groups[-1].photos.append(values["data-src"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "h1":
            self._in_title = False
        elif tag == "div" and self._open_divs:
            self._open_divs -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def read_post(site: PostSite, link: PostLink, html: str) -> Post:
    reader = _PostReader(site, link.id)
    reader.feed(html)
    reader.close()
    if not reader.found:
        raise PostError("no post on that page; it may be deleted or need a login")
    files = [file for group in reader.groups for file in (*group.photos, group.video) if file]
    if not files:
        raise PostError("the post has no photos or videos")
    return Post(link.id, " ".join(reader.title.split()), in_order(urljoin(link.url, file) for file in files))
