from __future__ import annotations

import contextlib
import functools
import http.server
import io
import itertools
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import traceback
import zipfile
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, BinaryIO, cast

from PIL import Image, ImageOps

from triptych.catalog.db import Connection, DatabaseError, transaction
from triptych.config import normalize_host_path
from triptych.contained import UnsafePathError, open_contained, open_contained_fd
from triptych.drive.client import DriveError, DriveNotFoundError
from triptych.drive.downloader import FetchCancelledError, fetch_blob
from triptych.drive.outbox import enqueue
from triptych.jobs import Priority
from triptych.library import projects
from triptych.media import imaging
from triptych.request_origin import current_origin

if TYPE_CHECKING:
    from triptych.config import Config
    from triptych.session import Services

log = logging.getLogger(__name__)

DEFAULT_DRIVE_EXPORT_FOLDER = "Triptych Exports"
DRIVE_OUTPUT_PREFIX = "drive:"
EXPORT_JOB_PREFIX = "export-"
_STREAM_CHUNK_BYTES = 256 * 1024
_IMAGE_BUFFER_BYTES = 128 * 1024
_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class ExportError(Exception):
    pass


class ExportCancelledError(ExportError):
    pass


@dataclass(frozen=True)
class PanelRect:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class AudioPanelSpec:
    panel_id: int
    panel_index: int
    x: float
    y: float
    clip_duration: float
    loop: bool
    unmuted: bool
    has_audio: bool = True
    started_at: float = 0.0


@dataclass(frozen=True)
class _MediaSource:
    media_id: int
    source: str
    size_bytes: int
    ext: str
    blob_id: str | None
    drive_file_id: str | None
    local_folder_id: int | None
    rel_path: str | None


@dataclass(frozen=True)
class _FFmpegInput:
    spec: str
    fd: int | None


@dataclass(frozen=True)
class _VideoProbe:
    has_audio: bool
    duration: float | None


@dataclass(frozen=True)
class _VideoPanelPlan:
    panel_id: int
    panel_index: int
    rect: PanelRect
    source: _MediaSource
    fit: str
    focal_x: float
    focal_y: float
    in_point: float
    out_point: float | None
    clip_duration: float
    loop: bool
    unmuted: bool
    has_audio: bool
    x: float
    y: float


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise ExportError("ffmpeg is not installed")
    return found


def ffprobe_bin() -> str:
    found = shutil.which("ffprobe")
    if found is None:
        raise ExportError("ffprobe is not installed")
    return found


def parse_hex_color(hex_str: str) -> tuple[int, int, int]:
    raw = hex_str.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) == 6:
        try:
            return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
        except ValueError:
            pass
    return 0, 0, 0


def _ffmpeg_hex_color(rgb: tuple[int, int, int]) -> str:
    return f"0x{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def format_drive_output_path(drive_file_id: str, filename: str) -> str:
    return f"{DRIVE_OUTPUT_PREFIX}{drive_file_id}/{filename}"


def parse_drive_output_path(output_path: str) -> tuple[str, str] | None:
    if not output_path.startswith(DRIVE_OUTPUT_PREFIX):
        return None
    rest = output_path[len(DRIVE_OUTPUT_PREFIX) :]
    drive_id, sep, filename = rest.partition("/")
    if not sep or not drive_id or not filename:
        return None
    return drive_id, filename


def _safe_filename_stem(name: str, fallback: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", name.strip()).strip("._-")
    return cleaned[:80] if cleaned else fallback


def compute_panel_rect(
    canvas_w: int,
    canvas_h: int,
    gap: int,
    margin: int,
    geom: dict[str, float],
) -> PanelRect:
    # Same math as web/src/library/projectGeometry.ts computePanelPixelRect.
    x = float(geom.get("x", 0.0))
    y = float(geom.get("y", 0.0))
    w = float(geom.get("w", 1.0))
    h = float(geom.get("h", 1.0))

    inner_w = max(0, canvas_w - 2 * margin)
    inner_h = max(0, canvas_h - 2 * margin)
    left = round(margin + x * (inner_w + gap))
    top = round(margin + y * (inner_h + gap))
    width = max(1, round(w * (inner_w + gap) - gap))
    height = max(1, round(h * (inner_h + gap) - gap))

    return PanelRect(left=left, top=top, width=width, height=height)


def suggest_export_formats(project: dict[str, Any]) -> dict[str, Any]:
    slides = project.get("slides", [])
    has_video = False
    total_slides = len(slides)
    if project.get("kind") == "video":
        return {"suggested": "mp4", "available": ["mp4", "webm"], "has_video": True, "total_slides": total_slides}

    for s in slides:
        for pa in s.get("panels", []):
            med = pa.get("media")
            if med and med.get("type") == "video":
                has_video = True
                break
        if has_video:
            break

    if has_video:
        return {
            "suggested": "mp4",
            "available": ["mp4", "webm", "zip_posters"],
            "has_video": True,
            "total_slides": total_slides,
        }
    if total_slides <= 1:
        return {
            "suggested": "image",
            "available": ["image", "pdf"],
            "has_video": False,
            "total_slides": total_slides,
        }
    return {
        "suggested": "pdf",
        "available": ["pdf", "mp4", "zip_images"],
        "has_video": False,
        "total_slides": total_slides,
    }


class _RangeRawIO(io.RawIOBase):
    def __init__(self, size: int, read_range: Callable[[int, int], bytes]) -> None:
        self._size = max(0, size)
        self._read_range = read_range
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            pos = offset
        elif whence == os.SEEK_CUR:
            pos = self._pos + offset
        elif whence == os.SEEK_END:
            pos = self._size + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")
        if pos < 0:
            raise ValueError("Negative seek position")
        self._pos = pos
        return self._pos

    def tell(self) -> int:
        return self._pos

    def readinto(self, b: Any) -> int:
        if self._pos >= self._size:
            return 0
        length = min(len(b), self._size - self._pos)
        if length <= 0:
            return 0
        data = self._read_range(self._pos, length)
        actual = len(data)
        b[:actual] = data
        self._pos += actual
        return actual


def _lookup_media_source(services: Services, media_id: int) -> _MediaSource:
    row = (
        services.catalog.conn()
        .execute(
            "SELECT id, source, size_bytes, ext, blob_id, drive_file_id, local_folder_id, rel_path "
            "FROM media WHERE id = ?",
            (media_id,),
        )
        .fetchone()
    )
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")
    return _MediaSource(
        media_id=int(row["id"]),
        source=str(row["source"]),
        size_bytes=int(row["size_bytes"] or 0),
        ext=str(row["ext"] or ""),
        blob_id=str(row["blob_id"]) if row["blob_id"] is not None else None,
        drive_file_id=str(row["drive_file_id"]) if row["drive_file_id"] is not None else None,
        local_folder_id=int(row["local_folder_id"]) if row["local_folder_id"] is not None else None,
        rel_path=str(row["rel_path"]) if row["rel_path"] is not None else None,
    )


@contextmanager
def open_media_stream(services: Services, media_id: int) -> Generator[BinaryIO]:
    src = _lookup_media_source(services, media_id)
    if src.source == "drive":
        if src.blob_id is not None and services.blobs is not None:
            blobs = services.blobs
            blob_id = src.blob_id

            def read_blob(start: int, length: int) -> bytes:
                return blobs.read_range(blob_id, start, length)

            raw = _RangeRawIO(src.size_bytes, read_blob)
            with io.BufferedReader(raw, buffer_size=_IMAGE_BUFFER_BYTES) as reader:
                yield reader
            return

        if services.drive_reader is not None and src.drive_file_id is not None:
            drive_reader = services.drive_reader
            drive_file_id = src.drive_file_id

            def read_drive(start: int, length: int) -> bytes:
                if length <= 0:
                    return b""
                return b"".join(drive_reader.read(drive_file_id, start, start + length - 1))

            raw = _RangeRawIO(src.size_bytes, read_drive)
            with io.BufferedReader(raw, buffer_size=_IMAGE_BUFFER_BYTES) as reader:
                yield reader
            return

        raise RuntimeError("Drive reader not available")

    if src.local_folder_id is None or src.rel_path is None:
        raise FileNotFoundError("Local media path not available")
    root_obj = services.roots.get(src.local_folder_id)
    if root_obj is None:
        raise FileNotFoundError("Local root not available")
    with open_contained(root_obj, src.rel_path) as opened, opened.reader() as fh:
        yield fh


def _parse_byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header:
        return None
    m = _RANGE_HEADER_RE.match(header.strip())
    if not m:
        raise ValueError("Invalid range header")
    raw_start, raw_end = m.group(1), m.group(2)
    if not raw_start and not raw_end:
        raise ValueError("Empty range header")
    if not raw_start:
        suffix = int(raw_end)
        if suffix <= 0 or size <= 0:
            raise ValueError("Unsatisfiable suffix range")
        start = max(0, size - suffix)
        end = size - 1
        return start, end
    start = int(raw_start)
    end = int(raw_end) if raw_end else size - 1
    if start >= size or start > end:
        raise ValueError("Range out of bounds")
    return start, min(end, size - 1)


class _MediaRangeServer:
    """Ephemeral localhost HTTP server streaming Drive/blob media ranges directly to ffmpeg/ffprobe."""

    def __init__(self, services: Services) -> None:
        self._services = services
        self._token = secrets.token_urlsafe(24)
        self._sources: dict[int, _MediaSource] = {}
        self._lock = threading.Lock()
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _ensure_started(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return None

            def _resolve(self) -> _MediaSource | None:
                parts = self.path.lstrip("/").split("/")
                if len(parts) != 2 or not secrets.compare_digest(parts[0], parent._token):
                    self.send_error(403)
                    return None
                try:
                    mid = int(parts[1])
                except ValueError:
                    self.send_error(404)
                    return None
                with parent._lock:
                    src = parent._sources.get(mid)
                if src is None:
                    self.send_error(404)
                    return None
                return src

            def _serve(self, *, send_body: bool) -> None:
                src = self._resolve()
                if src is None:
                    return
                size = src.size_bytes
                range_header = self.headers.get("Range")
                try:
                    byte_range = _parse_byte_range(range_header, size)
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if byte_range is not None:
                    start, end = byte_range
                    length = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    start = 0
                    end = size - 1
                    length = size
                    self.send_response(200)

                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(length))
                self.send_header("Connection", "close")
                self.end_headers()

                if not send_body or length <= 0:
                    return

                try:
                    parent._stream_range(src, start, end, self.wfile)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def do_HEAD(self) -> None:
                self._serve(send_body=False)

            def do_GET(self) -> None:
                self._serve(send_body=True)

        class _Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        server = _Server(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, name="export-media-range", daemon=True)
        thread.start()
        self._server = server
        self._thread = thread
        return int(server.server_address[1])

    def _stream_range(self, src: _MediaSource, start: int, end: int, out: io.BufferedIOBase | BinaryIO) -> None:
        if src.source == "drive":
            if src.blob_id is not None and self._services.blobs is not None:
                offset = start
                while offset <= end:
                    chunk_len = min(_STREAM_CHUNK_BYTES, end - offset + 1)
                    chunk = self._services.blobs.read_range(src.blob_id, offset, chunk_len)
                    if not chunk:
                        break
                    out.write(chunk)
                    offset += len(chunk)
                return

            if self._services.drive_reader is not None and src.drive_file_id is not None:
                for piece in self._services.drive_reader.read(src.drive_file_id, start, end):
                    if not piece:
                        continue
                    out.write(piece)
                return

            raise RuntimeError("Drive reader not available")

        if src.local_folder_id is None or src.rel_path is None:
            raise FileNotFoundError("Local media path not available")
        root = self._services.roots.get(src.local_folder_id)
        if root is None:
            raise FileNotFoundError("Local root not available")
        with open_contained(root, src.rel_path) as opened:
            offset = start
            while offset <= end:
                chunk_len = min(_STREAM_CHUNK_BYTES, end - offset + 1)
                chunk = opened.pread(chunk_len, offset)
                if not chunk:
                    break
                out.write(chunk)
                offset += len(chunk)

    def register(self, src: _MediaSource) -> str:
        port = self._ensure_started()
        with self._lock:
            self._sources[src.media_id] = src
        return f"http://127.0.0.1:{port}/{self._token}/{src.media_id}"

    def close(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)

    def __enter__(self) -> _MediaRangeServer:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@contextmanager
def _open_ffmpeg_input(
    services: Services,
    src: _MediaSource,
    range_server: _MediaRangeServer,
) -> Generator[_FFmpegInput]:
    if src.source == "drive":
        if src.blob_id is not None and services.blobs is not None:
            yield _FFmpegInput(range_server.register(src), None)
            return
        if services.drive_reader is not None and src.drive_file_id is not None:
            yield _FFmpegInput(range_server.register(src), None)
            return
        raise RuntimeError("Drive reader not available")

    if src.local_folder_id is None or src.rel_path is None:
        raise FileNotFoundError("Local media path not available")
    root = services.roots.get(src.local_folder_id)
    if root is None:
        raise FileNotFoundError("Local root not available")
    opened = open_contained_fd(root, src.rel_path)
    try:
        yield _FFmpegInput("file:" + opened.proc_path, opened.fd)
    finally:
        os.close(opened.fd)


def _run_subprocess(
    cmd: list[str],
    *,
    pass_fds: tuple[int, ...] = (),
    check_cancelled: Callable[[], None] | None = None,
    capture_stdout: bool = False,
) -> bytes:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        pass_fds=pass_fds,
    )
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    def _drain(pipe: Any, target: list[bytes]) -> None:
        try:
            while True:
                chunk = pipe.read(65536)
                if not chunk:
                    break
                target.append(chunk)
        finally:
            with contextlib.suppress(OSError):
                pipe.close()

    threads: list[threading.Thread] = []
    if capture_stdout and proc.stdout is not None:
        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_out.start()
        threads.append(t_out)
    if proc.stderr is not None:
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_err.start()
        threads.append(t_err)

    try:
        while proc.poll() is None:
            if check_cancelled is not None:
                check_cancelled()
            time.sleep(0.05)
    except ExportCancelledError:
        with contextlib.suppress(OSError):
            proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            proc.wait()
        raise
    finally:
        for t in threads:
            t.join(timeout=2.0)

    if proc.returncode != 0:
        err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        tail = err_text[-400:] if err_text else f"exit code {proc.returncode}"
        raise ExportError(f"ffmpeg failed ({proc.returncode}): {tail}")
    return b"".join(stdout_chunks)


def _probe_video_source(
    services: Services,
    src: _MediaSource,
    range_server: _MediaRangeServer,
) -> _VideoProbe:
    try:
        with _open_ffmpeg_input(services, src, range_server) as inp:
            fds = (inp.fd,) if inp.fd is not None else ()
            cmd = [
                ffprobe_bin(),
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type:format=duration",
                "-of",
                "json",
                inp.spec,
            ]
            raw = _run_subprocess(cmd, pass_fds=fds, capture_stdout=True)
    except (ExportError, FileNotFoundError, RuntimeError, OSError, UnsafePathError):
        return _VideoProbe(has_audio=False, duration=None)

    try:
        data: dict[str, Any] = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _VideoProbe(has_audio=False, duration=None)

    raw_streams = data.get("streams")
    has_audio = False
    if isinstance(raw_streams, list):
        for item in cast(list[object], raw_streams):
            if isinstance(item, dict) and cast(dict[str, object], item).get("codec_type") == "audio":
                has_audio = True
                break
    fmt_info = data.get("format")
    dur_raw: object = cast(dict[str, object], fmt_info).get("duration") if isinstance(fmt_info, dict) else None
    duration: float | None = None
    if isinstance(dur_raw, (int, float, str)):
        with contextlib.suppress(ValueError, TypeError):
            parsed = float(dur_raw)
            if parsed > 0:
                duration = parsed
    return _VideoProbe(has_audio=has_audio, duration=duration)


def _extract_video_frame_from_source(
    services: Services,
    src: _MediaSource,
    time_s: float,
    range_server: _MediaRangeServer,
) -> bytes | None:
    tail = ["-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"]
    try:
        with _open_ffmpeg_input(services, src, range_server) as inp:
            fds = (inp.fd,) if inp.fd is not None else ()
            base = [ffmpeg_bin(), "-v", "error", "-nostdin"]
            if time_s > 0:
                try:
                    out = _run_subprocess(
                        [*base, "-ss", f"{time_s:.3f}", "-i", inp.spec, *tail],
                        pass_fds=fds,
                        capture_stdout=True,
                    )
                    if out:
                        return out
                except ExportError:
                    pass
            out = _run_subprocess(
                [*base, "-i", inp.spec, *tail],
                pass_fds=fds,
                capture_stdout=True,
            )
            return out or None
    except (ExportError, FileNotFoundError, RuntimeError, OSError, UnsafePathError):
        return None


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)


def _flatten_rgb(img: Image.Image, bg_color: tuple[int, int, int]) -> Image.Image:
    if _has_alpha(img):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (*bg_color, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def fit_image_to_panel(
    img: Image.Image,
    target_w: int,
    target_h: int,
    *,
    fit: str = "cover",
    focal_x: float = 0.5,
    focal_y: float = 0.5,
    bg_color: tuple[int, int, int] = (0, 0, 0),
) -> Image.Image:
    iw, ih = img.size
    if iw <= 0 or ih <= 0:
        return Image.new("RGB", (target_w, target_h), bg_color)

    fx = _clamp01(focal_x)
    fy = _clamp01(focal_y)

    if fit == "contain":
        scale = min(target_w / iw, target_h / ih)
        sw = max(1, min(target_w, round(iw * scale)))
        sh = max(1, min(target_h, round(ih * scale)))
        resized = img.resize((sw, sh), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]
        panel_img = Image.new("RGB", (target_w, target_h), bg_color)
        ox = max(0, min(target_w - sw, round((target_w - sw) * fx)))
        oy = max(0, min(target_h - sh, round((target_h - sh) * fy)))
        if _has_alpha(resized):
            rgba = resized.convert("RGBA")
            panel_img.paste(rgba, (ox, oy), mask=rgba)
        else:
            panel_img.paste(resized.convert("RGB"), (ox, oy))
        return panel_img

    scale = max(target_w / iw, target_h / ih)
    sw = max(target_w, round(iw * scale))
    sh = max(target_h, round(ih * scale))
    resized = img.resize((sw, sh), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]

    left = max(0, min(sw - target_w, round((sw - target_w) * fx)))
    top = max(0, min(sh - target_h, round((sh - target_h) * fy)))
    cropped = resized.crop((left, top, left + target_w, top + target_h))
    return _flatten_rgb(cropped, bg_color)


def render_slide_image(
    services: Services,
    project: dict[str, Any],
    slide: dict[str, Any],
    scale: float = 1.0,
    *,
    canvas_size: tuple[int, int] | None = None,
    include_videos: bool = True,
    range_server: _MediaRangeServer | None = None,
) -> Image.Image:
    imaging.register_openers()
    orig_w = int(project["width"])
    orig_h = int(project["height"])
    if canvas_size is not None:
        canvas_w, canvas_h = canvas_size
        eff_scale = canvas_h / orig_h if orig_h > 0 else 1.0
    else:
        canvas_w = max(1, round(orig_w * scale))
        canvas_h = max(1, round(orig_h * scale))
        eff_scale = scale

    gap = max(0, round(int(project["gap"]) * eff_scale))
    margin = max(0, round(int(project["margin"]) * eff_scale))
    bg_color = str(project.get("bg_color", "#000000"))
    default_fit = str(project.get("default_fit", "cover"))

    bg_rgb = parse_hex_color(bg_color)
    slide_img = Image.new("RGB", (canvas_w, canvas_h), bg_rgb)

    owned_server = range_server is None
    server = _MediaRangeServer(services) if range_server is None else range_server
    try:
        for pa in slide.get("panels", []):
            geom = pa.get("geometry", {})
            rect = compute_panel_rect(canvas_w, canvas_h, gap, margin, geom)
            mid = pa.get("media_id")
            fit = pa.get("fit") or default_fit
            focal_x = float(pa.get("focal_x", 0.5))
            focal_y = float(pa.get("focal_y", 0.5))

            if mid is None or pa.get("source_deleted"):
                continue

            med = pa.get("media")
            is_video = bool(med and med.get("type") == "video")
            if is_video and not include_videos:
                continue

            if is_video:
                try:
                    src = _lookup_media_source(services, int(mid))
                except FileNotFoundError:
                    continue
                in_pt = float(pa.get("in_point") or 0.0)
                frame_bytes = _extract_video_frame_from_source(services, src, in_pt, server)
                if frame_bytes:
                    try:
                        with Image.open(io.BytesIO(frame_bytes)) as pil_img:
                            oriented_img = ImageOps.exif_transpose(pil_img)
                            panel_img = fit_image_to_panel(
                                oriented_img,
                                rect.width,
                                rect.height,
                                fit=fit,
                                focal_x=focal_x,
                                focal_y=focal_y,
                                bg_color=bg_rgb,
                            )
                            slide_img.paste(panel_img, (rect.left, rect.top))
                    except (OSError, SyntaxError, ValueError):
                        pass
            else:
                try:
                    with open_media_stream(services, int(mid)) as stream, Image.open(stream) as pil_img:
                        oriented_img = ImageOps.exif_transpose(pil_img)
                        panel_img = fit_image_to_panel(
                            oriented_img,
                            rect.width,
                            rect.height,
                            fit=fit,
                            focal_x=focal_x,
                            focal_y=focal_y,
                            bg_color=bg_rgb,
                        )
                        slide_img.paste(panel_img, (rect.left, rect.top))
                except (FileNotFoundError, RuntimeError, UnsafePathError, OSError, SyntaxError, ValueError):
                    pass
    finally:
        if owned_server:
            server.close()

    return slide_img


def _compare_audio_panels(a: AudioPanelSpec, b: AudioPanelSpec) -> int:
    start_diff = a.started_at - b.started_at
    if abs(start_diff) > 1e-6:
        return -1 if start_diff < 0 else 1
    x_diff = a.x - b.x
    if abs(x_diff) > 1e-4:
        return -1 if x_diff < 0 else 1
    y_diff = a.y - b.y
    if abs(y_diff) > 1e-4:
        return -1 if y_diff < 0 else 1
    if a.panel_index != b.panel_index:
        return -1 if a.panel_index < b.panel_index else 1
    return 0


def compute_slide_audio_schedule(
    video_panels: Sequence[AudioPanelSpec],
    slide_duration: float,
) -> dict[int, list[tuple[float, float]]]:
    """Compute audible [start, end] intervals per video panel, matching playerLogic.ts arbitrateAudio."""
    end_t = max(0.0, slide_duration)
    if end_t <= 0.0 or not video_panels:
        return {}

    ordered = sorted(video_panels, key=functools.cmp_to_key(_compare_audio_panels))
    points: set[float] = {0.0, end_t}
    for p in ordered:
        start = max(0.0, min(end_t, p.started_at))
        points.add(start)
        if not p.loop:
            stop = max(start, min(end_t, p.started_at + max(0.0, p.clip_duration)))
            points.add(stop)

    sorted_pts = sorted(points)
    intervals: dict[int, list[tuple[float, float]]] = {}
    for t0, t1 in itertools.pairwise(sorted_pts):
        if t1 - t0 <= 1e-6:
            continue
        mid = (t0 + t1) / 2.0
        active = [p for p in ordered if p.started_at <= mid and (p.loop or mid < p.started_at + p.clip_duration)]
        if not active:
            continue
        audible = {active[0].panel_id} | {p.panel_id for p in active if p.unmuted}
        for pid in audible:
            slots = intervals.setdefault(pid, [])
            if slots and abs(slots[-1][1] - t0) <= 1e-5:
                slots[-1] = (slots[-1][0], t1)
            else:
                slots.append((t0, t1))

    return intervals


def export_single_image(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    slide_index: int = 0,
    image_format: str = "png",
    quality: int = 90,
    scale: float = 1.0,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")
    if progress_cb:
        progress_cb(0.1)
    idx = max(0, min(slide_index, len(slides) - 1))
    slide = slides[idx]

    img = render_slide_image(services, project, slide, scale=scale)
    if progress_cb:
        progress_cb(0.8)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fmt = image_format.upper()
    if fmt in ("JPG", "JPEG"):
        img.save(out_path, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(out_path, format="PNG", optimize=True)
    if progress_cb:
        progress_cb(1.0)
    return out_path


def export_pdf(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    quality: int = 90,
    scale: float = 1.0,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")

    images: list[Image.Image] = []
    total = len(slides)
    with _MediaRangeServer(services) as server:
        for i, s in enumerate(slides):
            if progress_cb:
                progress_cb(i / total * 0.9)
            img = render_slide_image(services, project, s, scale=scale, range_server=server)
            if img.mode != "RGB":
                img = img.convert("RGB")
            images.append(img)
            if progress_cb:
                progress_cb((i + 1) / total * 0.9)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(
        out_path,
        format="PDF",
        save_all=True,
        append_images=images[1:],
        resolution=100.0,
        quality=quality,
    )
    if progress_cb:
        progress_cb(1.0)
    return out_path


def export_zip(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    image_format: str = "png",
    quality: int = 90,
    scale: float = 1.0,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    ext = "jpg" if image_format.lower() in ("jpg", "jpeg") else "png"
    total = len(slides)

    with (
        _MediaRangeServer(services) as server,
        zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf,
    ):
        for i, s in enumerate(slides):
            if progress_cb:
                progress_cb(i / total)
            img = render_slide_image(services, project, s, scale=scale, range_server=server)
            buf = io.BytesIO()
            if ext == "jpg":
                img.save(buf, format="JPEG", quality=quality, optimize=True)
            else:
                img.save(buf, format="PNG", optimize=True)
            zf.writestr(f"slide_{i + 1:02d}.{ext}", buf.getvalue())
            if progress_cb:
                progress_cb((i + 1) / total)

    return out_path


def _resolve_video_dimensions(project: dict[str, Any], resolution: str) -> tuple[int, int, float]:
    orig_w = max(2, int(project["width"]))
    orig_h = max(2, int(project["height"]))
    aspect = orig_w / orig_h

    res = resolution.lower()
    if res == "4k":
        target_h = 2160
        target_w = round(target_h * aspect)
    elif res == "1080p":
        target_h = 1080
        target_w = round(target_h * aspect)
    elif res == "720p":
        target_h = 720
        target_w = round(target_h * aspect)
    else:
        target_w = orig_w
        target_h = orig_h

    target_w = max(2, target_w if target_w % 2 == 0 else target_w + 1)
    target_h = max(2, target_h if target_h % 2 == 0 else target_h + 1)
    scale = target_h / orig_h
    return target_w, target_h, scale


def _video_crf(quality: str, *, webm: bool) -> str:
    q = quality.lower()
    if webm:
        if q == "high":
            return "24"
        if q == "low":
            return "38"
        return "31"
    if q == "high":
        return "18"
    if q == "low":
        return "28"
    return "23"


def _resolve_crossfade_seconds(project: dict[str, Any], crossfade: bool | float) -> float:
    if isinstance(crossfade, bool):
        if not crossfade:
            return 0.0
        proj_xf = float(project.get("crossfade") or 0.0)
        return min(1.0, proj_xf) if proj_xf > 0 else 0.5
    return min(1.0, max(0.0, float(crossfade)))


def _panel_fit_filter(rect: PanelRect, fit: str, focal_x: float, focal_y: float, bg_hex: str) -> str:
    fx = _clamp01(focal_x)
    fy = _clamp01(focal_y)
    if fit == "contain":
        return (
            f"scale=w={rect.width}:h={rect.height}:force_original_aspect_ratio=decrease,"
            f"setsar=1,"
            f"pad=w={rect.width}:h={rect.height}"
            f":x='round((ow-iw)*{fx:.6f})':y='round((oh-ih)*{fy:.6f})':color={bg_hex}"
        )
    return (
        f"scale=w={rect.width}:h={rect.height}:force_original_aspect_ratio=increase,"
        f"setsar=1,"
        f"crop=w={rect.width}:h={rect.height}"
        f":x='max(0,min(iw-ow,round((iw-ow)*{fx:.6f})))'"
        f":y='max(0,min(ih-oh,round((ih-oh)*{fy:.6f})))'"
    )


def _extract_loop_subclip(
    services: Services,
    plan: _VideoPanelPlan,
    dest: Path,
    *,
    bg_hex: str,
    fps: int,
    crf: str,
    range_server: _MediaRangeServer,
    check_cancelled: Callable[[], None] | None,
) -> Path:
    even_w = plan.rect.width + (plan.rect.width % 2)
    even_h = plan.rect.height + (plan.rect.height % 2)
    fit_chain = _panel_fit_filter(plan.rect, plan.fit, plan.focal_x, plan.focal_y, bg_hex)
    needs_even = even_w != plan.rect.width or even_h != plan.rect.height
    pad_even = f",pad={even_w}:{even_h}:0:0:color={bg_hex}" if needs_even else ""
    v_filter = f"[0:v]{fit_chain}{pad_even},fps={fps},setpts=PTS-STARTPTS,format=yuv420p[vout]"

    with _open_ffmpeg_input(services, plan.source, range_server) as inp:
        fds = (inp.fd,) if inp.fd is not None else ()
        cmd = [ffmpeg_bin(), "-y", "-v", "error", "-nostdin"]
        if plan.in_point > 0:
            cmd += ["-ss", f"{plan.in_point:.6f}"]
        cmd += ["-t", f"{plan.clip_duration:.6f}", "-i", inp.spec]
        if plan.has_audio:
            a_filter = (
                f"[0:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS,apad=whole_dur={plan.clip_duration:.6f},"
                f"atrim=0:{plan.clip_duration:.6f}[aout]"
            )
            cmd += [
                "-filter_complex",
                f"{v_filter};{a_filter}",
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-b:a",
                "128k",
            ]
        else:
            cmd += ["-filter_complex", v_filter, "-map", "[vout]", "-an"]
        cmd += [
            "-t",
            f"{plan.clip_duration:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            crf,
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            str(dest),
        ]
        _run_subprocess(cmd, pass_fds=fds, check_cancelled=check_cancelled)
    return dest


def _render_video_slide_clip(
    services: Services,
    project: dict[str, Any],
    slide: dict[str, Any],
    slide_idx: int,
    *,
    target_w: int,
    target_h: int,
    scale: float,
    fps: int,
    crf: str,
    temp_dir: Path,
    range_server: _MediaRangeServer,
    check_cancelled: Callable[[], None] | None,
) -> tuple[Path, float]:
    gap = max(0, round(int(project["gap"]) * scale))
    margin = max(0, round(int(project["margin"]) * scale))
    bg_rgb = parse_hex_color(str(project.get("bg_color", "#000000")))
    bg_hex = _ffmpeg_hex_color(bg_rgb)
    default_fit = str(project.get("default_fit", "cover"))

    plans: list[_VideoPanelPlan] = []
    for pa in slide.get("panels", []):
        mid = pa.get("media_id")
        med = pa.get("media")
        if mid is None or pa.get("source_deleted") or not med or med.get("type") != "video":
            continue
        try:
            src = _lookup_media_source(services, int(mid))
        except FileNotFoundError:
            continue
        probe = _probe_video_source(services, src, range_server)
        raw_dur = med.get("duration")
        media_dur = float(raw_dur) if raw_dur is not None and float(raw_dur) > 0 else probe.duration
        in_pt = max(0.0, float(pa.get("in_point") or 0.0))
        out_raw = pa.get("out_point")
        out_pt: float | None = None
        if out_raw is not None:
            out_pt = max(in_pt, float(out_raw))
            if media_dur is not None:
                out_pt = min(out_pt, media_dur)
        elif media_dur is not None:
            out_pt = media_dur

        default_dur = max(0.1, float(project.get("default_image_duration") or 5.0))
        clip_dur = max(0.1, out_pt - in_pt) if out_pt is not None else default_dur
        geom = pa.get("geometry", {})
        rect = compute_panel_rect(target_w, target_h, gap, margin, geom)
        plans.append(
            _VideoPanelPlan(
                panel_id=int(pa.get("id", pa.get("panel_index", len(plans)))),
                panel_index=int(pa.get("panel_index", len(plans))),
                rect=rect,
                source=src,
                fit=str(pa.get("fit") or default_fit),
                focal_x=float(pa.get("focal_x", 0.5)),
                focal_y=float(pa.get("focal_y", 0.5)),
                in_point=in_pt,
                out_point=out_pt,
                clip_duration=clip_dur,
                loop=bool(pa.get("loop", True)),
                unmuted=bool(pa.get("unmuted", False)),
                has_audio=probe.has_audio,
                x=float(geom.get("x", 0.0)),
                y=float(geom.get("y", 0.0)),
            )
        )

    dur_override = slide.get("duration_override")
    if dur_override is not None:
        slide_duration = max(0.1, float(dur_override))
    elif plans:
        slide_duration = max(0.1, *(p.clip_duration for p in plans))
    else:
        fallback_dur = float(slide.get("effective_duration") or project.get("default_image_duration") or 5.0)
        slide_duration = max(0.1, fallback_dur)

    base_img = render_slide_image(
        services,
        project,
        slide,
        canvas_size=(target_w, target_h),
        include_videos=False,
        range_server=range_server,
    )
    base_path = temp_dir / f"base_{slide_idx:03d}.png"
    base_img.save(base_path, format="PNG")
    clip_path = temp_dir / f"clip_{slide_idx:03d}.mp4"

    if not plans:
        cmd = [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-nostdin",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-t",
            f"{slide_duration:.6f}",
            "-i",
            str(base_path),
            "-f",
            "lavfi",
            "-t",
            f"{slide_duration:.6f}",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            crf,
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-t",
            f"{slide_duration:.6f}",
            "-movflags",
            "+faststart",
            str(clip_path),
        ]
        _run_subprocess(cmd, check_cancelled=check_cancelled)
        return clip_path, slide_duration

    audio_schedule = compute_slide_audio_schedule(
        [
            AudioPanelSpec(
                panel_id=p.panel_id,
                panel_index=p.panel_index,
                x=p.x,
                y=p.y,
                clip_duration=p.clip_duration,
                loop=p.loop,
                unmuted=p.unmuted,
                has_audio=p.has_audio,
            )
            for p in plans
        ],
        slide_duration,
    )

    subclip_paths: dict[int, Path] = {}
    for k, plan in enumerate(plans):
        if plan.loop and plan.clip_duration < slide_duration - 1e-3:
            sub_path = temp_dir / f"subclip_{slide_idx:03d}_{k:02d}.mp4"
            _extract_loop_subclip(
                services,
                plan,
                sub_path,
                bg_hex=bg_hex,
                fps=fps,
                crf=crf,
                range_server=range_server,
                check_cancelled=check_cancelled,
            )
            subclip_paths[k] = sub_path

    with contextlib.ExitStack() as stack:
        cmd = [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-nostdin",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-t",
            f"{slide_duration:.6f}",
            "-i",
            str(base_path),
        ]
        pass_fds: list[int] = []
        input_indices: dict[int, int] = {}

        for k, plan in enumerate(plans):
            in_idx = k + 1
            input_indices[k] = in_idx
            if k in subclip_paths:
                cmd += ["-stream_loop", "-1", "-t", f"{slide_duration:.6f}", "-i", str(subclip_paths[k])]
            else:
                inp = stack.enter_context(_open_ffmpeg_input(services, plan.source, range_server))
                if inp.fd is not None:
                    pass_fds.append(inp.fd)
                if plan.in_point > 0:
                    cmd += ["-ss", f"{plan.in_point:.6f}"]
                read_dur = min(plan.clip_duration, slide_duration)
                cmd += ["-t", f"{read_dur:.6f}", "-i", inp.spec]

        audible_entries: list[tuple[int, _VideoPanelPlan, list[tuple[float, float]]]] = []
        for k, plan in enumerate(plans):
            slots = audio_schedule.get(plan.panel_id)
            if plan.has_audio and slots:
                audible_entries.append((input_indices[k], plan, slots))

        null_audio_idx: int | None = None
        if not audible_entries:
            null_audio_idx = len(plans) + 1
            cmd += [
                "-f",
                "lavfi",
                "-t",
                f"{slide_duration:.6f}",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100",
            ]

        filters: list[str] = [f"[0:v]scale={target_w}:{target_h},setsar=1,format=yuv420p[canvas0]"]
        for k, plan in enumerate(plans):
            in_idx = input_indices[k]
            if k in subclip_paths:
                chain = (
                    f"[{in_idx}:v]crop={plan.rect.width}:{plan.rect.height}:0:0,"
                    f"fps={fps},trim=duration={slide_duration:.6f},setpts=PTS-STARTPTS,format=yuv420p[vp{k}]"
                )
            else:
                fit_chain = _panel_fit_filter(plan.rect, plan.fit, plan.focal_x, plan.focal_y, bg_hex)
                tpad = ""
                if not plan.loop and plan.clip_duration < slide_duration - 1e-3:
                    pad_sec = max(0.05, slide_duration - plan.clip_duration + 0.1)
                    tpad = f",tpad=stop_mode=clone:stop_duration={pad_sec:.6f}"
                chain = (
                    f"[{in_idx}:v]{fit_chain},fps={fps},setpts=PTS-STARTPTS{tpad},"
                    f"trim=duration={slide_duration:.6f},setpts=PTS-STARTPTS,format=yuv420p[vp{k}]"
                )
            filters.append(chain)
            filters.append(
                f"[canvas{k}][vp{k}]overlay=x={plan.rect.left}:y={plan.rect.top}:eof_action=repeat[canvas{k + 1}]"
            )

        filters.append(
            f"[canvas{len(plans)}]trim=duration={slide_duration:.6f},setpts=PTS-STARTPTS,format=yuv420p[vout]"
        )

        if not audible_entries and null_audio_idx is not None:
            filters.append(
                f"[{null_audio_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"atrim=0:{slide_duration:.6f},asetpts=PTS-STARTPTS[aout]"
            )
        else:
            audio_labels: list[str] = []
            for m, (in_idx, _plan, slots) in enumerate(audible_entries):
                full_span = len(slots) == 1 and slots[0][0] <= 1e-5 and slots[0][1] >= slide_duration - 1e-5
                vol_stage = ""
                if not full_span:
                    cond = "+".join(f"between(t,{a:.6f},{b:.6f})" for a, b in slots)
                    vol_stage = f",volume=volume='if({cond},1,0)':eval=frame"
                label = f"ap{m}"
                filters.append(
                    f"[{in_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                    f"asetpts=PTS-STARTPTS,apad=whole_dur={slide_duration:.6f},"
                    f"atrim=0:{slide_duration:.6f}{vol_stage}[{label}]"
                )
                audio_labels.append(f"[{label}]")
            if len(audio_labels) == 1:
                filters.append(f"{audio_labels[0]}acopy[aout]")
            else:
                joined = "".join(audio_labels)
                filters.append(
                    f"{joined}amix=inputs={len(audio_labels)}:duration=first:dropout_transition=0:normalize=0,"
                    f"alimiter=limit=0.95[aout]"
                )

        cmd += [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            crf,
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-t",
            f"{slide_duration:.6f}",
            "-movflags",
            "+faststart",
            str(clip_path),
        ]
        _run_subprocess(cmd, pass_fds=tuple(pass_fds), check_cancelled=check_cancelled)

    return clip_path, slide_duration


_AUDIO_OUT = ["-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k"]
_AUDIO_FORMAT = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
_SILENCE = "anullsrc=channel_layout=stereo:sample_rate=44100"


def _even(n: int) -> int:
    return n + (n % 2)


def _video_out(crf: str, fps: int) -> list[str]:
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p", "-r", str(fps)]


def _still_panel_image(
    services: Services,
    clip: dict[str, Any],
    rect: PanelRect,
    *,
    fit: str,
    focal_x: float,
    focal_y: float,
    bg_rgb: tuple[int, int, int],
) -> Image.Image:
    canvas = Image.new("RGB", (_even(rect.width), _even(rect.height)), bg_rgb)
    media = clip.get("media")
    if media is None or clip.get("media_id") is None:
        return canvas
    imaging.register_openers()
    try:
        with open_media_stream(services, int(clip["media_id"])) as stream, Image.open(stream) as pil_img:
            fitted = fit_image_to_panel(
                ImageOps.exif_transpose(pil_img),
                rect.width,
                rect.height,
                fit=fit,
                focal_x=focal_x,
                focal_y=focal_y,
                bg_color=bg_rgb,
            )
            canvas.paste(fitted, (0, 0))
    except (FileNotFoundError, RuntimeError, UnsafePathError, OSError, SyntaxError, ValueError):
        log.info("could not read image %s for export", clip.get("media_id"))
    return canvas


def _render_clip_segment(
    services: Services,
    clip: dict[str, Any],
    rect: PanelRect,
    dest: Path,
    *,
    fit: str,
    focal_x: float,
    focal_y: float,
    bg_rgb: tuple[int, int, int],
    fps: int,
    crf: str,
    range_server: _MediaRangeServer,
    check_cancelled: Callable[[], None] | None,
) -> Path:
    duration = max(0.1, float(clip["duration"]))
    dur = f"{duration:.6f}"
    media = clip.get("media")
    src: _MediaSource | None = None
    if media is not None and media.get("type") == "video" and clip.get("media_id") is not None:
        with contextlib.suppress(FileNotFoundError):
            src = _lookup_media_source(services, int(clip["media_id"]))

    if src is None:
        still = dest.with_suffix(".png")
        _still_panel_image(services, clip, rect, fit=fit, focal_x=focal_x, focal_y=focal_y, bg_rgb=bg_rgb).save(
            still, format="PNG"
        )
        cmd = [
            ffmpeg_bin(),
            *("-y", "-v", "error", "-nostdin"),
            *("-loop", "1", "-framerate", str(fps), "-t", dur, "-i", str(still)),
            *("-f", "lavfi", "-t", dur, "-i", _SILENCE),
            *("-map", "0:v", "-map", "1:a"),
            *_video_out(crf, fps),
            *_AUDIO_OUT,
            *("-t", dur, str(dest)),
        ]
        _run_subprocess(cmd, check_cancelled=check_cancelled)
        return dest

    bg_hex = _ffmpeg_hex_color(bg_rgb)
    even_w, even_h = _even(rect.width), _even(rect.height)
    pad_even = f",pad={even_w}:{even_h}:0:0:color={bg_hex}" if (even_w, even_h) != (rect.width, rect.height) else ""
    v_filter = (
        f"[0:v]{_panel_fit_filter(rect, fit, focal_x, focal_y, bg_hex)}{pad_even},fps={fps},setpts=PTS-STARTPTS,"
        f"tpad=stop_mode=clone:stop_duration={dur},trim=duration={dur},setpts=PTS-STARTPTS,format=yuv420p[vout]"
    )
    audible = not clip.get("muted") and _probe_video_source(services, src, range_server).has_audio
    with _open_ffmpeg_input(services, src, range_server) as inp:
        fds = (inp.fd,) if inp.fd is not None else ()
        cmd = [ffmpeg_bin(), "-y", "-v", "error", "-nostdin"]
        in_point = float(clip.get("in_point") or 0.0)
        if in_point > 0:
            cmd += ["-ss", f"{in_point:.6f}"]
        cmd += ["-t", dur, "-i", inp.spec]
        if audible:
            a_filter = f"[0:a]{_AUDIO_FORMAT},asetpts=PTS-STARTPTS,apad=whole_dur={dur},atrim=0:{dur}[aout]"
        else:
            cmd += ["-f", "lavfi", "-t", dur, "-i", _SILENCE]
            a_filter = f"[1:a]{_AUDIO_FORMAT},atrim=0:{dur}[aout]"
        cmd += [
            *("-filter_complex", f"{v_filter};{a_filter}", "-map", "[vout]", "-map", "[aout]"),
            *_video_out(crf, fps),
            *_AUDIO_OUT,
            *("-t", dur, str(dest)),
        ]
        _run_subprocess(cmd, pass_fds=fds, check_cancelled=check_cancelled)
    return dest


def _concat_copy(parts: Sequence[Path], dest: Path, check_cancelled: Callable[[], None] | None) -> Path:
    if len(parts) == 1:
        return parts[0]
    listing = dest.with_suffix(".txt")
    with listing.open("w", encoding="utf-8") as f:
        for part in parts:
            escaped = str(part.resolve()).replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
    cmd = [
        ffmpeg_bin(),
        *("-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(listing)),
        *("-c", "copy", str(dest)),
    ]
    _run_subprocess(cmd, check_cancelled=check_cancelled)
    return dest


def _render_track_scene_clip(
    services: Services,
    project: dict[str, Any],
    slide: dict[str, Any],
    slide_idx: int,
    *,
    target_w: int,
    target_h: int,
    scale: float,
    fps: int,
    crf: str,
    temp_dir: Path,
    range_server: _MediaRangeServer,
    check_cancelled: Callable[[], None] | None,
) -> tuple[Path, float]:
    gap = max(0, round(int(project["gap"]) * scale))
    margin = max(0, round(int(project["margin"]) * scale))
    bg_rgb = parse_hex_color(str(project.get("bg_color", "#000000")))
    default_fit = str(project.get("default_fit", "cover"))
    scene_dur = max(0.1, float(slide.get("effective_duration") or project.get("default_image_duration") or 5.0))
    dur = f"{scene_dur:.6f}"

    tracks: list[tuple[PanelRect, Path]] = []
    for pa in slide.get("panels", []):
        clips: list[dict[str, Any]] = pa.get("clips") or []
        if not clips:
            continue
        rect = compute_panel_rect(target_w, target_h, gap, margin, pa.get("geometry", {}))
        parts = [
            _render_clip_segment(
                services,
                clip,
                rect,
                temp_dir / f"seg_{slide_idx:03d}_{int(pa['panel_index']):02d}_{k:03d}.mp4",
                fit=str(pa.get("fit") or default_fit),
                focal_x=float(pa.get("focal_x", 0.5)),
                focal_y=float(pa.get("focal_y", 0.5)),
                bg_rgb=bg_rgb,
                fps=fps,
                crf=crf,
                range_server=range_server,
                check_cancelled=check_cancelled,
            )
            for k, clip in enumerate(clips)
        ]
        track = _concat_copy(
            parts, temp_dir / f"track_{slide_idx:03d}_{int(pa['panel_index']):02d}.mp4", check_cancelled
        )
        tracks.append((rect, track))

    base_path = temp_dir / f"base_{slide_idx:03d}.png"
    Image.new("RGB", (target_w, target_h), bg_rgb).save(base_path, format="PNG")
    clip_path = temp_dir / f"clip_{slide_idx:03d}.mp4"
    cmd = [ffmpeg_bin(), "-y", "-v", "error", "-nostdin"]
    cmd += ["-loop", "1", "-framerate", str(fps), "-t", dur, "-i", str(base_path)]
    for _rect, track in tracks:
        cmd += ["-i", str(track)]
    filters = [f"[0:v]scale={target_w}:{target_h},setsar=1,format=yuv420p[canvas0]"]
    for k, (rect, _track) in enumerate(tracks):
        filters.append(
            f"[{k + 1}:v]crop={rect.width}:{rect.height}:0:0,setpts=PTS-STARTPTS,"
            f"tpad=stop_mode=clone:stop_duration={dur},trim=duration={dur},setpts=PTS-STARTPTS,format=yuv420p[vp{k}]"
        )
        filters.append(f"[canvas{k}][vp{k}]overlay=x={rect.left}:y={rect.top}:eof_action=repeat[canvas{k + 1}]")
    filters.append(f"[canvas{len(tracks)}]trim=duration={dur},setpts=PTS-STARTPTS,format=yuv420p[vout]")
    if tracks:
        labels: list[str] = []
        for k in range(len(tracks)):
            filters.append(f"[{k + 1}:a]{_AUDIO_FORMAT},asetpts=PTS-STARTPTS,apad=whole_dur={dur},atrim=0:{dur}[ap{k}]")
            labels.append(f"[ap{k}]")
        if len(labels) == 1:
            filters.append(f"{labels[0]}acopy[aout]")
        else:
            filters.append(
                f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.95[aout]"
            )
    else:
        cmd += ["-f", "lavfi", "-t", dur, "-i", _SILENCE]
        filters.append(f"[1:a]{_AUDIO_FORMAT},atrim=0:{dur}[aout]")
    cmd += [
        *("-filter_complex", ";".join(filters), "-map", "[vout]", "-map", "[aout]"),
        *_video_out(crf, fps),
        *_AUDIO_OUT,
        *("-t", dur, "-movflags", "+faststart", str(clip_path)),
    ]
    _run_subprocess(cmd, check_cancelled=check_cancelled)
    return clip_path, scene_dur


def _encode_final_video_args(video_format: str, quality: str, fps: int, threads: int) -> list[str]:
    if video_format == "webm":
        return [
            "-threads",
            str(threads),
            "-c:v",
            "libvpx-vp9",
            "-deadline",
            "good",
            "-cpu-used",
            "4",
            "-b:v",
            "0",
            "-crf",
            _video_crf(quality, webm=True),
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "libopus",
            "-b:a",
            "128k",
        ]
    return [
        "-threads",
        str(threads),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        _video_crf(quality, webm=False),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
    ]


def export_video_slideshow(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    video_format: str = "mp4",
    resolution: str = "canvas",
    fps: int = 30,
    quality: str = "high",
    crossfade: bool | float = False,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")

    target_w, target_h, scale = _resolve_video_dimensions(project, resolution)
    crossfade_sec = _resolve_crossfade_seconds(project, crossfade)
    stage_crf = _video_crf(quality, webm=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    last_progress = 0.05

    def check_cancelled() -> None:
        if progress_cb is not None:
            progress_cb(last_progress)

    with (
        tempfile.TemporaryDirectory(prefix="triptych_render_") as tmp_name,
        _MediaRangeServer(services) as range_server,
    ):
        temp_dir = Path(tmp_name)
        slide_clips: list[tuple[Path, float]] = []
        total_slides = len(slides)

        render_scene = _render_track_scene_clip if project.get("kind") == "video" else _render_video_slide_clip
        for i, slide in enumerate(slides):
            last_progress = (i / total_slides) * 0.8
            check_cancelled()
            clip_path, dur = render_scene(
                services,
                project,
                slide,
                i,
                target_w=target_w,
                target_h=target_h,
                scale=scale,
                fps=fps,
                crf=stage_crf,
                temp_dir=temp_dir,
                range_server=range_server,
                check_cancelled=check_cancelled,
            )
            slide_clips.append((clip_path, dur))
            last_progress = ((i + 1) / total_slides) * 0.8
            if progress_cb:
                progress_cb(last_progress)

        check_cancelled()
        if len(slide_clips) == 1:
            only_clip = slide_clips[0][0]
            if video_format == "mp4":
                shutil.copyfile(only_clip, out_path)
            else:
                cmd = [
                    ffmpeg_bin(),
                    "-y",
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    str(only_clip),
                    *_encode_final_video_args(video_format, quality, fps, services.lanes.export_threads()),
                    str(out_path),
                ]
                _run_subprocess(cmd, check_cancelled=check_cancelled)
        elif crossfade_sec > 0.0:
            cmd = [ffmpeg_bin(), "-y", "-v", "error", "-nostdin"]
            for clip_path, _ in slide_clips:
                cmd += ["-i", str(clip_path)]

            filters: list[str] = []
            for i in range(len(slide_clips)):
                filters.append(f"[{i}:v]fps={fps},settb=1/{fps},setpts=PTS-STARTPTS,format=yuv420p[xv{i}]")
                filters.append(f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[xa{i}]")

            prev_v = "xv0"
            prev_a = "xa0"
            acc_dur = slide_clips[0][1]
            for i in range(1, len(slide_clips)):
                cur_dur = slide_clips[i][1]
                d_xf = min(crossfade_sec, acc_dur * 0.5, cur_dur * 0.5)
                offset = max(0.0, acc_dur - d_xf)
                next_v = f"mv{i}"
                next_a = f"ma{i}"
                filters.append(
                    f"[{prev_v}][xv{i}]xfade=transition=fade:duration={d_xf:.6f}:offset={offset:.6f}[{next_v}]"
                )
                filters.append(f"[{prev_a}][xa{i}]acrossfade=d={d_xf:.6f}:c1=tri:c2=tri[{next_a}]")
                prev_v = next_v
                prev_a = next_a
                acc_dur = acc_dur + cur_dur - d_xf

            cmd += [
                "-filter_complex",
                ";".join(filters),
                "-map",
                f"[{prev_v}]",
                "-map",
                f"[{prev_a}]",
                *_encode_final_video_args(video_format, quality, fps, services.lanes.export_threads()),
                str(out_path),
            ]
            _run_subprocess(cmd, check_cancelled=check_cancelled)
        else:
            concat_list_file = temp_dir / "concat_list.txt"
            with concat_list_file.open("w", encoding="utf-8") as f:
                for clip_path, _ in slide_clips:
                    escaped = str(clip_path.resolve()).replace("'", "'\\''")
                    f.write(f"file '{escaped}'\n")

            if video_format == "mp4":
                concat_cmd = [
                    ffmpeg_bin(),
                    "-y",
                    "-v",
                    "error",
                    "-nostdin",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list_file),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(out_path),
                ]
            else:
                concat_cmd = [
                    ffmpeg_bin(),
                    "-y",
                    "-v",
                    "error",
                    "-nostdin",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list_file),
                    *_encode_final_video_args(video_format, quality, fps, services.lanes.export_threads()),
                    str(out_path),
                ]
            _run_subprocess(concat_cmd, check_cancelled=check_cancelled)

        if progress_cb:
            progress_cb(1.0)

    return out_path


def ensure_drive_export_folder(services: Services, folder_name: str = DEFAULT_DRIVE_EXPORT_FOLDER) -> str:
    drive = services.drive
    if drive is None:
        raise ExportError("Google Drive is not connected")
    clean_name = folder_name.strip() or DEFAULT_DRIVE_EXPORT_FOLDER
    root_id = drive.root_id()

    conn = services.catalog.conn()
    row = conn.execute(
        "SELECT drive_folder_id FROM folder WHERE source = 'drive' AND drive_parent_id = ? AND name = ?",
        (root_id, clean_name),
    ).fetchone()
    if row is not None and row["drive_folder_id"]:
        fid = str(row["drive_folder_id"])
        try:
            existing = drive.get(fid)
            if existing.is_folder and not existing.trashed and existing.parent == root_id:
                return existing.id
        except DriveNotFoundError:
            pass

    page_token: str | None = None
    while True:
        page = drive.list_files(page_token)
        for f in page.files:
            if f.is_folder and not f.trashed and f.parent == root_id and f.name == clean_name:
                if services.drive_sync is not None:
                    with contextlib.suppress(DriveError):
                        services.drive_sync.refresh_one(f.id)
                return f.id
        if page.next_page_token is None:
            break
        page_token = page.next_page_token

    created = drive.create_folder(clean_name, root_id)
    if services.drive_sync is not None:
        with contextlib.suppress(DriveError):
            services.drive_sync.refresh_one(created.id)
    return created.id


def resolve_local_export_dir(
    raw_dir: str,
    config: Config | None = None,
) -> Path:
    normalized = normalize_host_path(raw_dir)
    target = config.source_root(normalized).path if config is not None else Path(normalized)
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_export_destination(
    services: Services,
    settings: dict[str, Any],
    fallback_dir: Path,
    config: Config | None = None,
) -> tuple[str, str, Path | None]:
    """Return (destination_kind, drive_folder_name, local_dir_or_none)."""
    raw_dest = settings.get("destination")
    if raw_dest is None or str(raw_dest).strip() == "":
        dest = "drive" if services.drive is not None else "local"
    else:
        dest = str(raw_dest).strip().lower()

    if dest not in ("drive", "local"):
        raise ExportError(f"Unsupported export destination: {dest}")

    if dest == "drive":
        if services.drive is None:
            raise ExportError("Google Drive is not connected")
        folder_name = (
            str(
                settings.get("drive_folder")
                or services.settings.get("drive_export_folder")
                or DEFAULT_DRIVE_EXPORT_FOLDER
            ).strip()
            or DEFAULT_DRIVE_EXPORT_FOLDER
        )
        return "drive", folder_name, None

    raw_local = str(settings.get("output_dir") or services.settings.get("local_export_dir") or "").strip()
    if raw_local:
        return "local", "", resolve_local_export_dir(raw_local, config)
    fallback_dir.mkdir(parents=True, exist_ok=True)
    return "local", "", fallback_dir


# Job management in SQLite
def create_export_job(
    conn: Connection,
    project_id: int,
    export_format: str,
    settings: dict[str, Any],
) -> dict[str, Any]:
    now = int(time.time())
    settings_json = json.dumps(settings)
    cur = conn.execute(
        """
        INSERT INTO export_job (
            project_id, format, settings_json, status, progress, origin, created_at, updated_at
        ) VALUES (?, ?, ?, 'pending', 0.0, ?, ?, ?)
        """,
        (project_id, export_format, settings_json, current_origin.get(), now, now),
    )
    if cur.lastrowid is None:
        raise ExportError("Failed to create export job")
    return get_export_job(conn, int(cur.lastrowid))


def get_export_job(conn: Connection, job_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT id, project_id, format, settings_json, status, stage, progress, output_path, error, origin,
               created_at, updated_at
        FROM export_job
        WHERE id = ?
        """,
        (job_id,),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Export job {job_id} not found")

    return {
        "id": int(row["id"]),
        "project_id": int(row["project_id"]),
        "format": str(row["format"]),
        "settings": json.loads(row["settings_json"]),
        "status": str(row["status"]),
        "stage": str(row["stage"]) if row["stage"] else None,
        "progress": float(row["progress"]),
        "output_path": str(row["output_path"]) if row["output_path"] else None,
        "error": str(row["error"]) if row["error"] else None,
        "origin": row["origin"],
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def active_export_jobs(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT j.id, j.status, j.progress, j.origin, j.created_at, j.updated_at, p.name AS project_name
        FROM export_job j JOIN project p ON p.id = j.project_id
        WHERE j.status IN ('pending', 'running') AND j.dismissed = 0
        ORDER BY j.id
        """
    ).fetchall()
    return [
        {
            "id": f"{EXPORT_JOB_PREFIX}{int(r['id'])}",
            "kind": "export",
            "label": f"Exporting {r['project_name']}",
            "status": "running" if r["status"] == "running" else "queued",
            "done": round(float(r["progress"]) * 100),
            "total": 100,
            "batch_id": None,
            "error": None,
            "result": None,
            "origin": r["origin"],
            "created_at": int(r["created_at"]) * 1000,
            "updated_at": int(r["updated_at"]) * 1000,
        }
        for r in rows
    ]


def export_job_id(job_id: str) -> int | None:
    if not job_id.startswith(EXPORT_JOB_PREFIX):
        return None
    raw = job_id.removeprefix(EXPORT_JOB_PREFIX)
    return int(raw) if raw.isdigit() else None


def list_export_jobs(services: Services, limit: int = 100) -> list[dict[str, Any]]:
    conn = services.catalog.conn()
    rows = conn.execute(
        """
        SELECT j.id, j.project_id, p.name AS project_name, j.format, j.status, j.stage, j.progress, j.output_path,
               j.error, j.origin, j.created_at, j.updated_at
        FROM export_job j JOIN project p ON p.id = j.project_id
        WHERE j.dismissed = 0
        ORDER BY j.created_at DESC, j.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [{**dict(r), **_export_location(services, r["output_path"])} for r in rows]


def _export_location(services: Services, output_path: str | None) -> dict[str, Any]:
    if not output_path:
        return {"file_name": None, "destination": None, "folder_id": None, "media_id": None}
    conn = services.catalog.conn()
    drive_ref = parse_drive_output_path(output_path)
    if drive_ref is not None:
        drive_id, name = drive_ref
        row = conn.execute(
            "SELECT m.id, m.folder_id FROM media m WHERE m.drive_file_id = ? AND m.status != 'missing'", (drive_id,)
        ).fetchone()
        return {
            "file_name": name,
            "destination": "drive",
            "folder_id": row["folder_id"] if row else None,
            "media_id": row["id"] if row else None,
        }
    path = Path(output_path)
    for lf_id, root in services.roots.items():
        try:
            rel = path.relative_to(root.path).as_posix()
        except ValueError:
            continue
        parent = str(PurePosixPath(rel).parent)
        media = conn.execute(
            "SELECT id, folder_id FROM media WHERE local_folder_id = ? AND rel_path = ? AND status != 'missing'",
            (lf_id, rel),
        ).fetchone()
        folder = conn.execute(
            "SELECT id FROM folder WHERE local_folder_id = ? AND rel_path = ?", (lf_id, "" if parent == "." else parent)
        ).fetchone()
        return {
            "file_name": path.name,
            "destination": "local",
            "folder_id": media["folder_id"] if media else (folder["id"] if folder else None),
            "media_id": media["id"] if media else None,
        }
    return {"file_name": path.name, "destination": "local", "folder_id": None, "media_id": None}


def update_export_job(
    conn: Connection,
    job_id: int,
    *,
    status: str | None = None,
    stage: str | None = None,
    progress: float | None = None,
    output_path: str | None = None,
    error: str | None = None,
) -> None:
    now = int(time.time())
    clauses: list[str] = ["updated_at = ?"]
    params: list[Any] = [now]

    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if stage is not None:
        clauses.append("stage = ?")
        params.append(stage)
    if progress is not None:
        clauses.append("progress = ?")
        params.append(progress)
    if output_path is not None:
        clauses.append("output_path = ?")
        params.append(output_path)
    if error is not None:
        clauses.append("error = ?")
        params.append(error)

    params.append(job_id)
    conn.execute(f"UPDATE export_job SET {', '.join(clauses)} WHERE id = ?", params)


def cancel_export_job(conn: Connection, job_id: int) -> dict[str, Any]:
    job = get_export_job(conn, job_id)
    if job["status"] in ("pending", "running"):
        update_export_job(conn, job_id, status="cancelled")
    return get_export_job(conn, job_id)


class ExportStillRunningError(ExportError):
    pass


def dismiss_export_job(conn: Connection, job_id: int) -> None:
    job = get_export_job(conn, job_id)
    if job["status"] in ("pending", "running"):
        raise ExportStillRunningError("Cancel the export before dismissing it")
    conn.execute("UPDATE export_job SET dismissed = 1 WHERE id = ?", (job_id,))


def exports_dir(services: Services) -> Path:
    return services.catalog.path.parent / "exports"


def resume_export_jobs(services: Services, config: Config | None) -> list[int]:
    conn = services.catalog.conn()
    with transaction(conn):
        conn.execute("UPDATE export_job SET status = 'pending', stage = NULL, progress = 0.0 WHERE status = 'running'")
        ids = [
            int(r["id"])
            for r in conn.execute("SELECT id FROM export_job WHERE status = 'pending' AND dismissed = 0 ORDER BY id")
        ]
    for job_id in ids:
        submit_export_job(services, job_id, config)
    return ids


def submit_export_job(services: Services, job_id: int, config: Config | None) -> None:
    out_dir = exports_dir(services)
    services.work.submit(
        f"export-{job_id}",
        Priority.USER_JOB,
        lambda: run_export_job(services, job_id, out_dir, config=config),
    )


def _requeue_interrupted(services: Services, job_id: int) -> None:
    with contextlib.suppress(DatabaseError, RuntimeError):
        services.catalog.conn().execute(
            "UPDATE export_job SET status = 'pending', stage = NULL, progress = 0.0 "
            "WHERE id = ? AND status = 'running'",
            (job_id,),
        )


LOG_FOLDER = "Triptych Logs"


def failure_log_text(job: dict[str, Any], project: dict[str, Any] | None, error: BaseException, at: float) -> str:
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(at))
    lines = [
        "Triptych export failure",
        "",
        f"Time: {when}",
        f"Computer: {socket.gethostname()}",
        f"Export job: {job['id']}",
        f"Format: {job['format']}",
        f"Stage: {job.get('stage') or 'starting'}",
        f"Settings: {json.dumps(job.get('settings') or {}, sort_keys=True)}",
    ]
    if project is not None:
        lines += [
            f"Project: {project.get('name')} (id {project.get('id')}, {project.get('kind', 'slides')})",
            f"Sections: {len(project.get('slides', []))}",
            f"Length: {float(project.get('total_duration') or 0):.1f}s",
        ]
    lines += ["", f"Error: {type(error).__name__}: {error}", "", "Traceback:"]
    lines += "".join(traceback.format_exception(error)).rstrip().splitlines()
    return "\n".join(lines) + "\n"


def queue_failure_log(
    conn: Connection, job: dict[str, Any], project: dict[str, Any] | None, error: BaseException
) -> None:
    at = time.time()
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.gmtime(at))
    host = _safe_filename_stem(socket.gethostname(), "computer")
    enqueue(
        conn,
        "log",
        folder=LOG_FOLDER,
        name=f"export-failure_{stamp}Z_{host}_job{job['id']}.txt",
        content=failure_log_text(job, project, error, at),
    )


def _export_filename(project: dict[str, Any], fmt: str, settings: dict[str, Any]) -> tuple[str, str]:
    pid = int(project["id"])
    stem = _safe_filename_stem(str(project.get("name") or ""), f"project_{pid}")
    base = f"{stem}_{int(time.time())}"
    if fmt in ("png", "jpg", "jpeg", "image"):
        img_fmt = str(settings.get("image_format") or ("jpg" if fmt in ("jpg", "jpeg") else "png")).lower()
        ext = "jpg" if img_fmt in ("jpg", "jpeg") else "png"
        return f"{base}.{ext}", ext
    if fmt == "pdf":
        return f"{base}.pdf", "pdf"
    if fmt in ("zip_images", "zip_posters", "zip"):
        return f"{base}.zip", "zip"
    if fmt in ("mp4", "webm"):
        ext = "webm" if fmt == "webm" else "mp4"
        return f"{base}.{ext}", ext
    raise ExportError(f"Unsupported export format: {fmt}")


def project_media_ids(project: dict[str, Any]) -> list[int]:
    found: dict[int, None] = {}
    for slide in project.get("slides", []):
        for panel in slide.get("panels", []):
            mid = panel.get("media_id")
            if mid is not None and not panel.get("source_deleted"):
                found[int(mid)] = None
            clips: list[dict[str, Any]] = panel.get("clips") or []
            for clip in clips:
                if clip.get("media_id") is not None and not clip.get("source_deleted"):
                    found[int(clip["media_id"])] = None
    return list(found)


def prepare_media(
    services: Services,
    media_ids: list[int],
    *,
    on_progress: Callable[[float], None] = lambda _: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> int:
    if not media_ids or services.drive is None or services.blobs is None:
        return 0
    conn = services.catalog.conn()
    placeholders = ",".join("?" for _ in media_ids)
    missing = [
        (int(r["id"]), str(r["name"]))
        for r in conn.execute(
            f"SELECT id, name FROM media WHERE id IN ({placeholders}) AND source = 'drive' AND blob_id IS NULL "
            "AND drive_file_id NOT LIKE 'pending:%'",
            media_ids,
        )
    ]
    if not missing:
        return 0
    drive, blobs, lanes = services.drive, services.blobs, services.lanes
    names = dict(missing)
    done = 0
    on_progress(0.0)
    with ThreadPoolExecutor(max_workers=max(1, lanes.network.limit), thread_name_prefix="export-prefetch") as pool:
        futures = {
            pool.submit(fetch_blob, services.catalog, drive, blobs, mid, lanes=lanes, cancelled=cancelled): mid
            for mid, _ in missing
        }
        for future in as_completed(futures):
            try:
                future.result()
            except FetchCancelledError as exc:
                raise ExportCancelledError("Export cancelled by user") from exc
            except DriveError as exc:
                raise ExportError(f"Could not download {names[futures[future]]} from Google Drive") from exc
            done += 1
            on_progress(done / len(missing))
    return done


def run_export_job(
    services: Services,
    job_id: int,
    exports_dir: Path,
    *,
    config: Config | None = None,
) -> None:
    conn = services.catalog.conn()
    job = get_export_job(conn, job_id)
    if job["status"] != "pending" or services.stopping.is_set():
        return

    update_export_job(conn, job_id, status="running", progress=0.05)
    pid = int(job["project_id"])
    project: dict[str, Any] | None = None
    fmt = str(job["format"]).lower()
    settings = job.get("settings", {})

    floor = 0.05

    def is_cancelled() -> bool:
        if services.stopping.is_set():
            return True
        cur = services.catalog.conn().execute("SELECT status FROM export_job WHERE id = ?", (job_id,)).fetchone()
        return bool(cur and cur["status"] == "cancelled")

    def progress_cb(val: float) -> None:
        if is_cancelled():
            raise ExportCancelledError("Export cancelled by user")
        scaled = floor + (min(0.99, max(0.05, val)) - 0.05) * (0.99 - floor) / 0.94
        update_export_job(conn, job_id, progress=min(0.99, scaled))

    out_file: Path | None = None
    try:
        project = projects.get_project(conn, pid)
        update_export_job(conn, job_id, stage="preparing")
        fetched = prepare_media(
            services,
            project_media_ids(project),
            on_progress=lambda f: update_export_job(conn, job_id, progress=0.05 + 0.15 * f),
            cancelled=is_cancelled,
        )
        if fetched:
            floor = 0.2
        update_export_job(conn, job_id, stage="encoding")
        dest_kind, drive_folder_name, local_dir = resolve_export_destination(services, settings, exports_dir, config)
        filename, ext = _export_filename(project, fmt, settings)

        with contextlib.ExitStack() as stack:
            stack.enter_context(services.lanes.export.slot())
            if dest_kind == "drive":
                tmp_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="triptych_drive_export_")))
                render_path = tmp_dir / filename
            else:
                if local_dir is None:
                    raise ExportError("Local export directory could not be resolved")
                render_path = local_dir / filename
                out_file = render_path

            if fmt in ("png", "jpg", "jpeg", "image"):
                export_single_image(
                    services,
                    project,
                    render_path,
                    slide_index=int(settings.get("slide_index", 0)),
                    image_format=ext,
                    quality=int(settings.get("quality", 90)),
                    scale=float(settings.get("scale", 1.0)),
                    progress_cb=progress_cb,
                )
            elif fmt == "pdf":
                export_pdf(
                    services,
                    project,
                    render_path,
                    quality=int(settings.get("quality", 90)),
                    scale=float(settings.get("scale", 1.0)),
                    progress_cb=progress_cb,
                )
            elif fmt in ("zip_images", "zip_posters", "zip"):
                export_zip(
                    services,
                    project,
                    render_path,
                    image_format=str(settings.get("image_format", "png")),
                    quality=int(settings.get("quality", 90)),
                    scale=float(settings.get("scale", 1.0)),
                    progress_cb=progress_cb,
                )
            elif fmt in ("mp4", "webm"):
                video_quality = str(settings.get("quality_preset") or settings.get("quality") or "high")
                export_video_slideshow(
                    services,
                    project,
                    render_path,
                    video_format=fmt,
                    resolution=str(settings.get("resolution", "canvas")),
                    fps=int(settings.get("fps", 30)),
                    quality=video_quality,
                    crossfade=settings.get("crossfade", False),
                    progress_cb=progress_cb,
                )
            else:
                raise ExportError(f"Unsupported export format: {fmt}")

            cur = conn.execute("SELECT status FROM export_job WHERE id = ?", (job_id,)).fetchone()
            if cur and cur["status"] == "cancelled":
                raise ExportCancelledError("Export cancelled by user")

            if dest_kind == "drive":
                if services.drive is None:
                    raise ExportError("Google Drive is not connected")
                update_export_job(conn, job_id, stage="uploading")
                folder_id = ensure_drive_export_folder(services, drive_folder_name)
                uploaded = services.drive.upload(filename, render_path.read_bytes(), folder_id)
                if services.drive_sync is not None:
                    with contextlib.suppress(DriveError):
                        services.drive_sync.refresh_one(uploaded.id)
                final_output = format_drive_output_path(uploaded.id, uploaded.name)
            else:
                final_output = str(render_path)

        cur = conn.execute("SELECT status FROM export_job WHERE id = ?", (job_id,)).fetchone()
        if cur and cur["status"] == "cancelled":
            raise ExportCancelledError("Export cancelled by user")
        update_export_job(conn, job_id, status="completed", progress=1.0, output_path=final_output)
    except Exception as exc:
        if out_file is not None:
            with contextlib.suppress(OSError):
                out_file.unlink(missing_ok=True)
        if services.stopping.is_set():
            log.info("Export job %d paused until Triptych is next unlocked", job_id)
            _requeue_interrupted(services, job_id)
        elif isinstance(exc, ExportCancelledError):
            update_export_job(conn, job_id, status="cancelled")
        else:
            log.exception("Export job %d failed", job_id)
            with transaction(conn):
                update_export_job(conn, job_id, status="failed", error=str(exc))
                queue_failure_log(conn, get_export_job(conn, job_id), project, exc)
