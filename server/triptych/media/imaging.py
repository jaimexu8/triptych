from __future__ import annotations

import functools
import io
from typing import BinaryIO

import pillow_heif
from PIL import Image, ImageOps

THUMB_EDGE = 480
DISPLAY_EDGE = 4096


class ImageUnreadableError(Exception):
    pass


@functools.cache
def register_openers() -> None:
    pillow_heif.register_heif_opener()


def encode_jpeg(img: Image.Image, quality: int) -> bytes:
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, (14, 11, 25))
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.getchannel("A"))
        img = background
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _encode_jpeg(img: Image.Image, quality: int) -> bytes:
    return encode_jpeg(img, quality)


def render_jpeg(src: BinaryIO, edge: int, quality: int) -> bytes:
    register_openers()
    try:
        with Image.open(src) as img:
            if img.format == "JPEG":
                img.draft("RGB", (edge, edge))
            img.load()
            oriented = ImageOps.exif_transpose(img)
            oriented.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            return _encode_jpeg(oriented, quality)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageUnreadableError(type(exc).__name__) from exc


def thumbnail(src: BinaryIO) -> bytes:
    return render_jpeg(src, THUMB_EDGE, 82)


def display_copy(src: BinaryIO) -> bytes:
    return render_jpeg(src, DISPLAY_EDGE, 90)


def full_jpeg(data: bytes) -> bytes:
    register_openers()
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            icc = img.info.get("icc_profile")
            oriented = ImageOps.exif_transpose(img)
            exif = oriented.getexif().tobytes()
            if oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            out = io.BytesIO()
            oriented.save(out, "JPEG", quality=92, optimize=True, exif=exif, icc_profile=icc)
            return out.getvalue()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageUnreadableError(type(exc).__name__) from exc


def thumbnail_from_bytes(data: bytes) -> bytes:
    return thumbnail(io.BytesIO(data))
