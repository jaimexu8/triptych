from __future__ import annotations

from pathlib import Path

import pytest

from triptych.contained import OpenedFile, SourceRoot, open_contained, open_contained_fd
from triptych.devtools import fixtures
from triptych.media import video
from triptych.media.probe import probe_video


def test_reel_plan_follows_clip_rules() -> None:
    assert video.reel_plan(9_999) == []
    assert len(video.reel_plan(10_000)) == 4
    assert len(video.reel_plan(120_000)) == 4
    assert len(video.reel_plan(150_000)) == 5
    assert len(video.reel_plan(180_000)) == 6
    assert len(video.reel_plan(3_600_000)) == 10
    assert len(video.reel_plan(3_600_000, max_clips=6)) == 6
    clips = video.reel_plan(200_000)
    assert clips[0].source_ms == 10_000
    assert clips[-1].source_ms == 190_000
    starts = [c.source_ms for c in clips]
    assert starts == sorted(starts)
    assert all(c.clip_ms == 1500 for c in clips)


def test_ffmpeg_input_is_an_fd_path_not_the_file_name(tmp_path: Path) -> None:
    (tmp_path / "-evil.mp4").write_bytes(b"x")
    with open_contained(SourceRoot.at(tmp_path), "-evil.mp4") as opened:
        arg = video.fd_input(opened)
    assert arg == f"file:/dev/fd/{opened.fd}"
    assert "evil" not in arg


def test_reel_plan_keeps_clips_inside_video() -> None:
    for clip in video.reel_plan(10_500, clip_ms=1500):
        assert clip.source_ms + clip.clip_ms <= 10_500


@pytest.mark.slow
def test_poster_and_reel_from_real_video(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    fixtures.write_video(path, 24, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"], 0)

    def opener() -> OpenedFile:
        return open_contained_fd(SourceRoot.at(tmp_path), "v.mp4")

    with open_contained(SourceRoot.at(tmp_path), "v.mp4") as opened:
        info = probe_video(opened)
    assert (info.width, info.height) == (480, 270)
    assert info.duration_ms is not None and 23_000 <= info.duration_ms <= 25_000
    poster = video.poster(opener, info.duration_ms)
    assert poster[:3] == b"\xff\xd8\xff"
    clips = video.reel_plan(info.duration_ms)
    reel = video.reel(opener, clips)
    assert reel[4:8] == b"ftyp"
    assert len(reel) < 1_000_000
