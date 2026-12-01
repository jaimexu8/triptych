from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from triptych.contained import OpenedFile

REEL_HEIGHT = 180
POSTER_EDGE = 480
SHORT_VIDEO_MS = 10_000
FFMPEG_TIMEOUT_S = 120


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


def poster(opener: Opener, duration_ms: int | None) -> bytes:
    seek = min(1.0, (duration_ms or 0) / 10000)
    scale = f"scale={POSTER_EDGE}:{POSTER_EDGE}:force_original_aspect_ratio=decrease"
    base = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    tail = ["-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    with closing_all([opener()]) as (source,):
        try:
            return _run([*base, "-ss", f"{seek:.3f}", "-i", fd_input(source), *tail], (source.fd,))
        except VideoError:
            return _run([*base, "-i", fd_input(source), *tail], (source.fd,))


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


def _transcode_to_file(input_arg: str, fds: tuple[int, ...]) -> bytes:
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
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(out_path),
        ]
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S, check=False, pass_fds=fds)
        except subprocess.TimeoutExpired as exc:
            raise VideoError("ffmpeg timed out") from exc
        if done.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            raise VideoError(f"ffmpeg failed with code {done.returncode}")
        return out_path.read_bytes()
    finally:
        out_path.unlink(missing_ok=True)


def transcode_proxy(opener: Opener) -> bytes:
    with closing_all([opener()]) as (source,):
        return _transcode_to_file(fd_input(source), (source.fd,))


def transcode_proxy_bytes(data: bytes, ext: str = "mkv") -> bytes:
    suffix = f".{ext.lstrip('.')}" if ext else ".bin"
    with tempfile.NamedTemporaryFile(prefix="triptych-src-", suffix=suffix, delete=False) as src:
        src.write(data)
        src_path = Path(src.name)
    try:
        return _transcode_to_file(str(src_path), ())
    finally:
        src_path.unlink(missing_ok=True)


def transcode_stream(opener: Opener) -> Iterator[bytes]:
    source = opener()
    cmd = [
        ffmpeg_bin(),
        "-v",
        "error",
        "-nostdin",
        "-i",
        fd_input(source),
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
        "-movflags",
        "frag_keyframe+empty_moov+default_base_moof",
        "-f",
        "mp4",
        "pipe:1",
    ]
    with closing_all([source]):
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pass_fds=(source.fd,))
        stdout = proc.stdout
        if stdout is None:
            raise VideoError("ffmpeg has no output pipe")
        try:
            while chunk := stdout.read(1 << 16):
                yield chunk
        finally:
            proc.kill()
            proc.wait()
