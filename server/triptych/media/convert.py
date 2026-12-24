from __future__ import annotations

import logging
import tempfile
from pathlib import Path, PurePosixPath

from triptych.media import imaging, video
from triptych.media.formats import BROWSER_IMAGE_EXTS, classify, ext_of

log = logging.getLogger(__name__)


def _with_ext(name: str, ext: str) -> str:
    return f"{PurePosixPath(name).stem}.{ext}"


def _video(name: str, data: bytes) -> tuple[str, bytes]:
    ext = ext_of(name)
    with tempfile.TemporaryDirectory(prefix="triptych-convert-") as tmp:
        src = Path(tmp) / f"source.{ext or 'bin'}"
        src.write_bytes(data)
        probed = video.probe_media(f"file:{src}", ())
        if not probed.streams or video.plays_in_browser(ext, probed.streams):
            return name, data
        return _with_ext(name, "mp4"), video.browser_mp4(src, probed)


def browser_ready(name: str, data: bytes) -> tuple[str, bytes]:
    kind = classify(name)
    ext = ext_of(name)
    try:
        if kind == "image" and ext not in BROWSER_IMAGE_EXTS:
            return _with_ext(name, "jpg"), imaging.full_jpeg(data)
        if kind == "video":
            return _video(name, data)
    except (imaging.ImageUnreadableError, video.VideoError) as exc:
        log.info("kept %s as uploaded; converting it failed: %s", ext, type(exc).__name__)
    return name, data
