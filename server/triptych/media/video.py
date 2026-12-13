from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from triptych.contained import OpenedFile

REEL_HEIGHT = 180
POSTER_EDGE = 480
SHORT_VIDEO_MS = 10_000
FFMPEG_TIMEOUT_S = 120
PROBE_TIMEOUT_S = 30
UNKNOWN_DURATION_TIMEOUT_S = 3600
COPYABLE_VIDEO = frozenset({"h264"})
COPYABLE_PIXELS = frozenset({"yuv420p", "yuvj420p"})
COPYABLE_AUDIO = frozenset({"aac", "mp3"})
WEBM_VIDEO = frozenset({"vp8", "vp9", "av1"})
WEBM_AUDIO = frozenset({"opus", "vorbis"})
PROXY_ENCODE = (
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-crf",
    "23",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "128k",
)


class VideoError(Exception):
    pass


@contextmanager
def closing_all(files: list[OpenedFile]) -> Generator[list[OpenedFile]]:
    try:
        yield files
    finally:
        for opened in files:
            os.close(opened.fd)


@dataclass(frozen=True)
class ReelClip:
    source_ms: int
    clip_ms: int


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise VideoError("ffmpeg is not installed")
    return found


Opener = Callable[[], OpenedFile]


def fd_input(opened: OpenedFile) -> str:
    return "file:" + opened.proc_path


def reel_plan(duration_ms: int, clip_ms: int = 1500, max_clips: int = 10) -> list[ReelClip]:
    if duration_ms < SHORT_VIDEO_MS:
        return []
    count = 4 + max(0, (duration_ms - 120_000) // 30_000)
    count = max(1, min(count, max_clips, 10))
    first, last = duration_ms * 0.05, duration_ms * 0.95
    span = last - first
    clips: list[ReelClip] = []
    for i in range(count):
        point = first + (span * i / (count - 1) if count > 1 else span / 2)
        start = int(min(point, duration_ms - clip_ms))
        clips.append(ReelClip(source_ms=max(0, start), clip_ms=clip_ms))
    return clips


def _run(cmd: list[str], fds: tuple[int, ...]) -> bytes:
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S, check=False, pass_fds=fds)
    except subprocess.TimeoutExpired as exc:
        raise VideoError("ffmpeg timed out") from exc
    if done.returncode != 0 or not done.stdout:
        raise VideoError(f"ffmpeg failed with code {done.returncode}")
    return done.stdout


def _poster_cmd(input_arg: str, duration_ms: int | None, fds: tuple[int, ...]) -> bytes:
    seek = min(1.0, (duration_ms or 0) / 10000)
    scale = f"scale={POSTER_EDGE}:{POSTER_EDGE}:force_original_aspect_ratio=decrease"
    base = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    tail = ["-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    try:
        return _run([*base, "-ss", f"{seek:.3f}", "-i", input_arg, *tail], fds)
    except VideoError:
        return _run([*base, "-i", input_arg, *tail], fds)


def poster(opener: Opener, duration_ms: int | None) -> bytes:
    with closing_all([opener()]) as (source,):
        return _poster_cmd(fd_input(source), duration_ms, (source.fd,))


def poster_from_url(url: str, duration_ms: int | None) -> bytes:
    return _poster_cmd(url, duration_ms, ())


def reel(opener: Opener, clips: list[ReelClip]) -> bytes:
    if not clips:
        raise ValueError("a reel needs at least one clip")
    cmd = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    sources: list[OpenedFile] = []
    with closing_all(sources):
        for clip in clips:
            source = opener()
            sources.append(source)
            cmd += ["-ss", f"{clip.source_ms / 1000:.3f}", "-t", f"{clip.clip_ms / 1000:.3f}", "-i", fd_input(source)]
        return _reel_run(cmd, clips, tuple(s.fd for s in sources))


def reel_from_url(url: str, clips: list[ReelClip]) -> bytes:
    if not clips:
        raise ValueError("a reel needs at least one clip")
    cmd = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    for clip in clips:
        cmd += ["-ss", f"{clip.source_ms / 1000:.3f}", "-t", f"{clip.clip_ms / 1000:.3f}", "-i", url]
    return _reel_run(cmd, clips, ())


def _reel_run(cmd: list[str], clips: list[ReelClip], fds: tuple[int, ...]) -> bytes:
    chains = [f"[{i}:v:0]scale=-2:{REEL_HEIGHT},fps=24,setsar=1,format=yuv420p[v{i}]" for i in range(len(clips))]
    joined = "".join(f"[v{i}]" for i in range(len(clips)))
    graph = ";".join([*chains, f"{joined}concat=n={len(clips)}:v=1:a=0[out]"])
    cmd += [
        "-filter_complex",
        graph,
        "-map",
        "[out]",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "32",
        "-movflags",
        "frag_keyframe+empty_moov+default_base_moof",
        "-f",
        "mp4",
        "pipe:1",
    ]
    return _run(cmd, fds)


def proxy_timeout_s(duration_ms: int | None) -> float:
    if not duration_ms:
        return UNKNOWN_DURATION_TIMEOUT_S
    return FFMPEG_TIMEOUT_S + 3 * duration_ms / 1000


@dataclass(frozen=True)
class Stream:
    index: int
    kind: str
    codec: str
    pixels: str
    cover: bool


def _stream(raw: object) -> Stream | None:
    if not isinstance(raw, dict):
        return None
    fields: dict[str, Any] = cast("dict[str, Any]", raw)
    disposition = fields.get("disposition")
    cover = isinstance(disposition, dict) and cast("dict[str, Any]", disposition).get("attached_pic") == 1
    index = fields.get("index")
    if not isinstance(index, int):
        return None
    return Stream(
        index=index,
        kind=str(fields.get("codec_type", "")),
        codec=str(fields.get("codec_name", "")),
        pixels=str(fields.get("pix_fmt", "")),
        cover=cover,
    )


@dataclass(frozen=True)
class Probed:
    streams: list[Stream]
    duration_ms: int | None


def _duration_ms(doc: dict[str, Any]) -> int | None:
    fmt = doc.get("format")
    raw = cast("dict[str, Any]", fmt).get("duration") if isinstance(fmt, dict) else None
    try:
        return int(float(raw) * 1000) if raw is not None else None
    except (TypeError, ValueError):
        return None


def probe_media(input_arg: str, fds: tuple[int, ...]) -> Probed:
    nothing = Probed([], None)
    found = shutil.which("ffprobe")
    if found is None:
        return nothing
    cmd = [
        found,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=index,codec_type,codec_name,pix_fmt:stream_disposition=attached_pic",
        "-of",
        "json",
        input_arg,
    ]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=PROBE_TIMEOUT_S, check=True, pass_fds=fds)
        doc: object = json.loads(done.stdout)
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return nothing
    if not isinstance(doc, dict):
        return nothing
    fields = cast("dict[str, Any]", doc)
    raw = fields.get("streams")
    if not isinstance(raw, list):
        return nothing
    streams = [st for item in cast("list[object]", raw) if (st := _stream(item)) is not None]
    return Probed(streams, _duration_ms(fields))


def copy_map(streams: list[Stream]) -> list[str] | None:
    video = next((st for st in streams if st.kind == "video" and not st.cover), None)
    if video is None or video.codec not in COPYABLE_VIDEO or video.pixels not in COPYABLE_PIXELS:
        return None
    mapping = ["-map", f"0:{video.index}"]
    audio = next((st for st in streams if st.kind == "audio"), None)
    if audio is not None:
        if audio.codec not in COPYABLE_AUDIO:
            return None
        mapping += ["-map", f"0:{audio.index}"]
    return mapping


def plays_in_browser(ext: str, streams: list[Stream]) -> bool:
    if ext in ("mp4", "m4v", "mov"):
        return copy_map(streams) is not None
    if ext == "webm":
        video = next((st for st in streams if st.kind == "video" and not st.cover), None)
        audio = next((st for st in streams if st.kind == "audio"), None)
        return video is not None and video.codec in WEBM_VIDEO and (audio is None or audio.codec in WEBM_AUDIO)
    return False


def browser_mp4(path: Path, probed: Probed) -> bytes:
    return _proxy_to_file(f"file:{path}", (), probed.duration_ms, probed)


def _proxy_to_file(
    input_arg: str, fds: tuple[int, ...], duration_ms: int | None, probed: Probed | None = None
) -> bytes:
    mapping = copy_map((probed or probe_media(input_arg, fds)).streams)
    if mapping is not None:
        try:
            return _ffmpeg_to_file(input_arg, [*mapping, "-c", "copy"], fds, duration_ms)
        except VideoError:
            pass
    return _ffmpeg_to_file(input_arg, PROXY_ENCODE, fds, duration_ms)


def _ffmpeg_to_file(input_arg: str, codec_args: Sequence[str], fds: tuple[int, ...], duration_ms: int | None) -> bytes:
    with tempfile.NamedTemporaryFile(prefix="triptych-proxy-", suffix=".mp4", delete=False) as out:
        out_path = Path(out.name)
    try:
        cmd = [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-nostdin",
            "-i",
            input_arg,
            *codec_args,
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(out_path),
        ]
        try:
            done = subprocess.run(
                cmd, capture_output=True, timeout=proxy_timeout_s(duration_ms), check=False, pass_fds=fds
            )
        except subprocess.TimeoutExpired as exc:
            raise VideoError("ffmpeg timed out") from exc
        if done.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            raise VideoError(f"ffmpeg failed with code {done.returncode}")
        return out_path.read_bytes()
    finally:
        out_path.unlink(missing_ok=True)


def transcode_proxy(opener: Opener, duration_ms: int | None) -> bytes:
    with closing_all([opener()]) as (source,):
        return _proxy_to_file(fd_input(source), (source.fd,), duration_ms)


def transcode_proxy_from_url(url: str, duration_ms: int | None) -> bytes:
    return _proxy_to_file(url, (), duration_ms)
