from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

ENV_PREFIX = "TRIPTYCH_IMPORT_"
MAX_LINKS = 50


@dataclass(frozen=True)
class PostSite:
    origin: str
    post_path: str
    post_id_prefix: str
    title_class: str
    group_class: str
    photo_class: str

    @staticmethod
    def from_env(env: Mapping[str, str]) -> PostSite | None:
        names = ("SITE", "POST_PATH", "POST_ID_PREFIX", "TITLE_CLASS", "GROUP_CLASS", "PHOTO_CLASS")
        values = {name: env.get(ENV_PREFIX + name, "").strip() for name in names}
        if not any(values.values()):
            return None
        missing = [ENV_PREFIX + name for name, value in values.items() if not value]
        if missing:
            raise SystemExit(f"importing from links needs these in .env too: {', '.join(missing)}")
        site = urlsplit(values["SITE"])
        if site.scheme not in ("http", "https") or not site.hostname:
            raise SystemExit(f"{ENV_PREFIX}SITE must be a web address such as https://www.example.com")
        return PostSite(
            origin=f"{site.scheme}://{site.netloc}",
            post_path=f"/{values['POST_PATH'].strip('/')}/",
            post_id_prefix=values["POST_ID_PREFIX"],
            title_class=values["TITLE_CLASS"],
            group_class=values["GROUP_CLASS"],
            photo_class=values["PHOTO_CLASS"],
        )

    def _covers(self, host: str | None) -> bool:
        domain = (urlsplit(self.origin).hostname or "").removeprefix("www.")
        return host is not None and (host == domain or host.endswith(f".{domain}"))

    def serves(self, url: SplitResult) -> bool:
        own = urlsplit(self.origin)
        return url.scheme == own.scheme and url.port == own.port and self._covers(url.hostname)

    def post_url(self, post_id: str) -> str:
        return f"{self.origin}{self.post_path}{post_id}"

    def post_id(self, link: str) -> str:
        address = link.strip()
        url = urlsplit(address if "://" in address else f"https://{address}")
        post_id = url.path.removeprefix(self.post_path).removesuffix("/")
        known = url.scheme in ("http", "https") and self._covers(url.hostname) and url.path.startswith(self.post_path)
        if not known or not re.fullmatch(r"\w+", post_id, re.ASCII):
            raise ValueError(f"Not a link to a post: {address}")
        return post_id

    def post_ids(self, links: list[str]) -> list[str]:
        found = list(dict.fromkeys(self.post_id(link) for link in links if link.strip()))
        if not found:
            raise ValueError("Paste at least one link")
        if len(found) > MAX_LINKS:
            raise ValueError(f"Import at most {MAX_LINKS} links at a time")
        return found
