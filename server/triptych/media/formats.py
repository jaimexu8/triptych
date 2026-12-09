from __future__ import annotations

from typing import Literal

MediaType = Literal["image", "video", "zip", "other"]

IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "avif"})
VIDEO_EXTS = frozenset({"mp4", "m4v", "mov", "webm", "mkv", "avi"})
ZIP_EXTS = frozenset({"zip"})

BROWSER_IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "webp", "gif", "avif"})
BROWSER_VIDEO_EXTS = frozenset({"mp4", "m4v", "mov", "webm"})

MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "avif": "image/avif",
    "heic": "image/heic",
    "heif": "image/heif",
    "mp4": "video/mp4",
    "m4v": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
    "avi": "video/x-msvideo",
    "zip": "application/zip",
    "txt": "text/plain",
}


def ext_of(name: str) -> str:
    dot = name.rfind(".")
    return name[dot + 1 :].lower() if dot > 0 else ""


def classify(name: str) -> MediaType | None:
    ext = ext_of(name)
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in ZIP_EXTS:
        return "zip"
    return None


_TYPES: dict[str, MediaType] = {"image": "image", "video": "video", "zip": "zip", "other": "other"}


def as_media_type(value: str) -> MediaType:
    try:
        return _TYPES[value]
    except KeyError:
        raise ValueError(f"unknown media type {value!r}") from None
