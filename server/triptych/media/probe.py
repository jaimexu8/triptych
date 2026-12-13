from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import BinaryIO

from PIL import Image

from triptych.contained import OpenedFile
from triptych.media import imaging, pdf
from triptych.media.formats import MediaType
from triptych.media.video import fd_input

PROBE_TIMEOUT_S = 30
_EXIF_IFD = 0x8769
_DATETIME_ORIGINAL = 0x9003
_DATETIME = 0x0132
_MAKE = 0x010F
_MODEL = 0x0110
_ORIENTATION = 0x0112


class ProbeError(Exception):
    pass


@dataclass(frozen=True)
class Probe:
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    taken_at: int | None = None
    camera: str | None = None


def content_hash(opened: OpenedFile) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    offset = 0
    while block := opened.pread(1 << 20, offset):
        digest.update(block)
        offset += len(block)
    return digest.hexdigest()


def _exif_time(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value.strip("\x00 "), "%Y:%m:%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return int(parsed.timestamp() * 1000)


def _camera(make: object, model: object) -> str | None:
    parts = [str(p).strip("\x00 ") for p in (make, model) if isinstance(p, str) and p.strip("\x00 ")]
    if len(parts) == 2 and parts[1].lower().startswith(parts[0].lower()):
        parts = parts[1:]
    return " ".join(parts) or None


def probe_image(opened: OpenedFile) -> Probe:
    with opened.reader() as src:
        return probe_image_stream(src)


def probe_image_stream(src: BinaryIO) -> Probe:
    imaging.register_openers()
    try:
        with Image.open(src) as img:
            width, height = img.size
            exif = img.getexif()
            orientation = exif.get(_ORIENTATION, 1)
            if orientation in (5, 6, 7, 8):
                width, height = height, width
            sub = exif.get_ifd(_EXIF_IFD)
            taken = _exif_time(sub.get(_DATETIME_ORIGINAL)) or _exif_time(exif.get(_DATETIME))
            return Probe(width=width, height=height, taken_at=taken, camera=_camera(exif.get(_MAKE), exif.get(_MODEL)))
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ProbeError(f"unreadable image ({type(exc).__name__})") from exc


def ffprobe_bin() -> str:
    found = shutil.which("ffprobe")
    if found is None:
        raise ProbeError("ffprobe is not installed")
    return found


def probe_video(opened: OpenedFile) -> Probe:
    cmd = [ffprobe_bin(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", fd_input(opened)]
    try:
        run = subprocess.run(cmd, capture_output=True, timeout=PROBE_TIMEOUT_S, check=True, pass_fds=(opened.fd,))
        out = run.stdout
        doc = json.loads(out)
    except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise ProbeError(f"unreadable video ({type(exc).__name__})") from exc
    video = next((s for s in doc.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ProbeError("no video stream")
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    rotation = abs(int(float(video.get("tags", {}).get("rotate", 0) or 0)))
    for side in video.get("side_data_list", []):
        if "rotation" in side:
            rotation = abs(int(float(side["rotation"])))
    if rotation in (90, 270):
        width, height = height, width
    fmt = doc.get("format", {})
    duration = fmt.get("duration") or video.get("duration")
    tags = {k.lower(): v for k, v in fmt.get("tags", {}).items()}
    taken = None
    created = tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate")
    if isinstance(created, str):
        try:
            taken = int(datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            taken = None
    camera = _camera(tags.get("com.apple.quicktime.make"), tags.get("com.apple.quicktime.model"))
    return Probe(
        width=width or None,
        height=height or None,
        duration_ms=int(float(duration) * 1000) if duration else None,
        taken_at=taken,
        camera=camera,
    )


def probe_pdf_stream(src: BinaryIO) -> Probe:
    try:
        sizes = pdf.page_sizes(src)
    except pdf.PdfError as exc:
        raise ProbeError(str(exc)) from exc
    if not sizes:
        raise ProbeError("pdf has no pages")
    return Probe(width=round(sizes[0].width), height=round(sizes[0].height))


def probe(opened: OpenedFile, media_type: MediaType) -> Probe:
    if media_type == "image":
        return probe_image(opened)
    if media_type == "video":
        return probe_video(opened)
    if media_type == "pdf":
        with opened.reader() as src:
            return probe_pdf_stream(src)
    return Probe()
