from __future__ import annotations

import io
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import BinaryIO

import pypdfium2 as pdfium
from PIL import Image

from triptych.media import imaging

POINTS_PER_INCH = 72
PAGE_DPI = 150
MAX_RENDER_EDGE = 4096
MAX_RENDER_PIXELS = 40_000_000
PAGE_JPEG_QUALITY = 88

# pdfium keeps global state and is not thread-safe.
_PDFIUM = threading.Lock()

Source = bytes | BinaryIO


class PdfError(Exception):
    pass


@dataclass(frozen=True)
class PageSize:
    width: float
    height: float


@contextmanager
def _document(source: Source) -> Generator[pdfium.PdfDocument]:
    with _PDFIUM:
        try:
            doc = pdfium.PdfDocument(source)
        except pdfium.PdfiumError as exc:
            raise PdfError(f"unreadable pdf ({exc})") from exc
        try:
            yield doc
        except pdfium.PdfiumError as exc:
            raise PdfError(f"unreadable pdf page ({exc})") from exc
        finally:
            doc.close()


def page_sizes(source: Source) -> list[PageSize]:
    with _document(source) as doc:
        sizes: list[PageSize] = []
        for i in range(len(doc)):
            width, height = doc.get_page_size(i)
            sizes.append(PageSize(width, height))
        return sizes


def _scale(size: PageSize, width_px: int) -> float:
    scale = min(width_px, MAX_RENDER_EDGE) / max(size.width, 1.0)
    pixels = size.width * size.height * scale * scale
    if pixels > MAX_RENDER_PIXELS:
        scale *= (MAX_RENDER_PIXELS / pixels) ** 0.5
    return scale


def _render(doc: pdfium.PdfDocument, index: int, width_px: int) -> Image.Image:
    if not 0 <= index < len(doc):
        raise PdfError(f"no page {index + 1}")
    page = doc[index]
    try:
        size = PageSize(*page.get_size())
        bitmap = page.render(scale=_scale(size, width_px), fill_color=(255, 255, 255, 255))
        return bitmap.to_pil().convert("RGB")
    finally:
        page.close()


def _encode(img: Image.Image, fmt: str) -> bytes:
    out = io.BytesIO()
    if fmt == "PNG":
        img.save(out, "PNG", optimize=True)
    else:
        img.save(out, "JPEG", quality=PAGE_JPEG_QUALITY, optimize=True, progressive=True)
    return out.getvalue()


def render_page(source: Source, index: int, width_px: int) -> bytes:
    with _document(source) as doc:
        img = _render(doc, index, width_px)
    return _encode(img, "JPEG")


def thumbnail(source: Source) -> bytes:
    with _document(source) as doc:
        img = _render(doc, 0, imaging.THUMB_EDGE * 2)
    img.thumbnail((imaging.THUMB_EDGE, imaging.THUMB_EDGE), Image.Resampling.LANCZOS)
    return imaging.encode_jpeg(img, 82)


def page_count(source: Source) -> int:
    with _document(source) as doc:
        return len(doc)


def page_png(source: Source, index: int, dpi: int = PAGE_DPI) -> bytes:
    with _document(source) as doc:
        if not 0 <= index < len(doc):
            raise PdfError(f"no page {index + 1}")
        width, _ = doc.get_page_size(index)
        img = _render(doc, index, round(width * dpi / POINTS_PER_INCH))
    return _encode(img, "PNG")
