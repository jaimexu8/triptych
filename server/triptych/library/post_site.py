from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import SplitResult, unquote, urlsplit

ENV_PREFIX = "TRIPTYCH_IMPORT_"
GALLERY_PREFIX = f"{ENV_PREFIX}GALLERY_"
MAX_LINKS = 50
GALLERY_DELAY_S = 15.0
GALLERY_FILE_DELAY_S = 1.0


@dataclass(frozen=True)
class WebSite:
    origin: str
    delay_s: float = field(default=0.0, kw_only=True)
    file_delay_s: float = field(default=0.0, kw_only=True)

    def covers(self, host: str | None) -> bool:
        domain = (urlsplit(self.origin).hostname or "").removeprefix("www.")
        return host is not None and (host == domain or host.endswith(f".{domain}"))

    def serves(self, url: SplitResult) -> bool:
        own = urlsplit(self.origin)
        return url.scheme == own.scheme and url.port == own.port and self.covers(url.hostname)


@dataclass(frozen=True)
class PostSite(WebSite):
    post_path: str
    post_id_prefix: str
    title_class: str
    group_class: str
    photo_class: str

    @staticmethod
    def from_env(env: Mapping[str, str]) -> PostSite | None:
        names = ("POST_PATH", "POST_ID_PREFIX", "TITLE_CLASS", "GROUP_CLASS", "PHOTO_CLASS")
        values = _site_settings(env, ENV_PREFIX, names)
        if values is None:
            return None
        return PostSite(
            origin=values["SITE"],
            post_path=f"/{values['POST_PATH'].strip('/')}/",
            post_id_prefix=values["POST_ID_PREFIX"],
            title_class=values["TITLE_CLASS"],
            group_class=values["GROUP_CLASS"],
            photo_class=values["PHOTO_CLASS"],
        )

    def link(self, url: SplitResult) -> PostLink | None:
        post_id = url.path.removeprefix(self.post_path).removesuffix("/")
        known = self.covers(url.hostname) and url.path.startswith(self.post_path)
        if not known or not re.fullmatch(r"\w+", post_id, re.ASCII):
            return None
        return PostLink(self, post_id, f"{self.origin}{self.post_path}{post_id}")


@dataclass(frozen=True)
class GallerySite(WebSite):
    player_class: str
    profile_class: str
    listing: str
    list_key: str
    file_key: str
    token_key: str = ""
    token_header: str = ""

    @staticmethod
    def from_env(env: Mapping[str, str]) -> GallerySite | None:
        names = ("PLAYER_CLASS", "PROFILE_CLASS", "LISTING", "LIST_KEY", "FILE_KEY")
        token = {name: env.get(GALLERY_PREFIX + name, "").strip() for name in ("TOKEN_KEY", "TOKEN_HEADER")}
        values = _site_settings(env, GALLERY_PREFIX, (*names, *token) if any(token.values()) else names)
        if values is None:
            return None
        listing = values["LISTING"]
        if "{name}" not in listing or "{page}" not in listing:
            raise SystemExit(f"{GALLERY_PREFIX}LISTING must contain {{name}} and {{page}}")
        return GallerySite(
            origin=values["SITE"],
            player_class=values["PLAYER_CLASS"],
            profile_class=values["PROFILE_CLASS"],
            listing=f"/{listing.lstrip('/')}",
            list_key=values["LIST_KEY"],
            file_key=values["FILE_KEY"],
            token_key=token["TOKEN_KEY"],
            token_header=token["TOKEN_HEADER"],
            delay_s=_delay(env, "DELAY", GALLERY_DELAY_S),
            file_delay_s=_delay(env, "FILE_DELAY", GALLERY_FILE_DELAY_S),
        )

    def link(self, url: SplitResult) -> PostLink | None:
        page_id = safe_id(unquote(url.path.rstrip("/").rpartition("/")[2]))
        if not self.covers(url.hostname) or not page_id:
            return None
        query = f"?{url.query}" if url.query else ""
        return PostLink(self, page_id, f"{self.origin}{url.path}{query}")


@dataclass(frozen=True)
class PostLink:
    site: PostSite | GallerySite
    id: str
    url: str


@dataclass(frozen=True)
class ImportSites:
    post: PostSite | None = None
    gallery: GallerySite | None = None

    @staticmethod
    def from_env(env: Mapping[str, str]) -> ImportSites:
        return ImportSites(PostSite.from_env(env), GallerySite.from_env(env))

    @property
    def enabled(self) -> bool:
        return self.post is not None or self.gallery is not None

    def links(self, addresses: list[str]) -> list[PostLink]:
        given = [address.strip() for address in addresses if address.strip()]
        found = list(dict.fromkeys(self._link(number, address) for number, address in enumerate(given, start=1)))
        if not found:
            raise ValueError("Paste at least one link")
        if len(found) > MAX_LINKS:
            raise ValueError(f"Import at most {MAX_LINKS} links at a time")
        return found

    def _link(self, number: int, address: str) -> PostLink:
        url = _split(address if "://" in address else f"https://{address}")
        if url is not None:
            for site in (self.post, self.gallery):
                link = site.link(url) if site is not None else None
                if link is not None:
                    return link
        raise ValueError(f"Link {number} is not a link to a post")


def safe_id(text: str) -> str:
    return re.sub(r"[^\w.-]+", "-", text).strip("-.")


def _delay(env: Mapping[str, str], name: str, default: float) -> float:
    text = env.get(GALLERY_PREFIX + name, "").strip()
    try:
        delay = float(text) if text else default
    except ValueError:
        delay = -1.0
    if not 0 <= delay <= 60:
        raise SystemExit(f"{GALLERY_PREFIX}{name} must be a number of seconds from 0 to 60")
    return delay


def _split(address: str) -> SplitResult | None:
    try:
        url = urlsplit(address)
        _ = url.port
    except ValueError:
        return None
    return url if url.scheme in ("http", "https") else None


def _site_settings(env: Mapping[str, str], prefix: str, names: tuple[str, ...]) -> dict[str, str] | None:
    values = {name: env.get(prefix + name, "").strip() for name in ("SITE", *names)}
    if not values["SITE"]:
        return None
    missing = [prefix + name for name, value in values.items() if not value]
    if missing:
        raise SystemExit(f"importing from links needs these in .env too: {', '.join(missing)}")
    site = _split(values["SITE"])
    if site is None or not site.hostname:
        raise SystemExit(f"{prefix}SITE must be a web address such as https://www.example.com")
    return {**values, "SITE": f"{site.scheme}://{site.netloc}"}
