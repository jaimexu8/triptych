from __future__ import annotations

from pathlib import Path

import pytest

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


def test_media_input_never_looks_like_an_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    arg = video.media_input(Path("-evil.mp4"))
    assert arg == f"file:{tmp_path / '-evil.mp4'}"
    assert not arg.startswith("-")


def test_reel_plan_keeps_clips_inside_video() -> None:
    for clip in video.reel_plan(10_500, clip_ms=1500):
        assert clip.source_ms + clip.clip_ms <= 10_500


@pytest.mark.slow
def test_poster_and_reel_from_real_video(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    fixtures.write_video(path, 24, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"], 0)
    info = probe_video(path)
    assert (info.width, info.height) == (480, 270)
    assert info.duration_ms is not None and 23_000 <= info.duration_ms <= 25_000
    poster = video.poster(path, info.duration_ms)
    assert poster[:3] == b"\xff\xd8\xff"
    clips = video.reel_plan(info.duration_ms)
    reel = video.reel(path, clips)
    assert reel[4:8] == b"ftyp"
    assert len(reel) < 1_000_000
