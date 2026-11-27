from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

REEL_HEIGHT = 180
POSTER_EDGE = 480
SHORT_VIDEO_MS = 10_000
FFMPEG_TIMEOUT_S = 120


class VideoError(Exception):
    pass


@dataclass(frozen=True)
class ReelClip:
    source_ms: int
    clip_ms: int


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise VideoError("ffmpeg is not installed")
    return found


def media_input(path: Path) -> str:
    return "file:" + str(path.absolute())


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


def _run(cmd: list[str]) -> bytes:
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VideoError("ffmpeg timed out") from exc
    if done.returncode != 0 or not done.stdout:
        raise VideoError(f"ffmpeg failed with code {done.returncode}")
    return done.stdout


def poster(path: Path, duration_ms: int | None) -> bytes:
    seek = min(1.0, (duration_ms or 0) / 10000)
    scale = f"scale={POSTER_EDGE}:{POSTER_EDGE}:force_original_aspect_ratio=decrease"
    base = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    tail = ["-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"]
    try:
        return _run([*base, "-ss", f"{seek:.3f}", "-i", media_input(path), *tail])
    except VideoError:
        return _run([*base, "-i", media_input(path), *tail])


def reel(path: Path, clips: list[ReelClip]) -> bytes:
    if not clips:
        raise ValueError("a reel needs at least one clip")
    cmd = [ffmpeg_bin(), "-v", "error", "-nostdin"]
    for clip in clips:
        cmd += ["-ss", f"{clip.source_ms / 1000:.3f}", "-t", f"{clip.clip_ms / 1000:.3f}", "-i", media_input(path)]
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
    return _run(cmd)


def transcode_stream(path: Path) -> Iterator[bytes]:
    cmd = [
        ffmpeg_bin(),
        "-v",
        "error",
        "-nostdin",
        "-i",
        media_input(path),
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
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    stdout = proc.stdout
    if stdout is None:
        raise VideoError("ffmpeg has no output pipe")
    try:
        while chunk := stdout.read(1 << 16):
            yield chunk
    finally:
        proc.kill()
        proc.wait()
