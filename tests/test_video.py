from __future__ import annotations

import http.client
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from conftest import PASSPHRASE, open_library
from triptych.api.app import create_app
from triptych.catalog.db import transaction
from triptych.config import Config
from triptych.contained import OpenedFile, SourceRoot, open_contained, open_contained_fd
from triptych.devtools import fixtures
from triptych.drive.fake import FakeDrive
from triptych.media import convert, video
from triptych.media.probe import probe_video
from triptych.session import AppState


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


def test_cached_video_proxy_serves_ranges_and_invalidates(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "vids"
    folder.mkdir()
    mkv = folder / "movie.mkv"
    mkv.write_bytes(b"fake-mkv-payload")

    calls: list[str] = []
    proxy_bytes = b"\x00\x00\x00\x18ftypmp42" + b"0123456789abcdef" * 4

    def fake_transcode_proxy(opener: video.Opener, _duration_ms: int | None) -> bytes:
        with video.closing_all([opener()]):
            calls.append("local")
            return proxy_bytes

    monkeypatch.setattr(video, "transcode_proxy", fake_transcode_proxy)

    st = AppState(config, start_background=False)
    open_library(st, folder)
    srv = st.services()
    conn = srv.catalog.conn()
    lf_id = next(iter(srv.roots))
    mtime_ms = int(mkv.stat().st_mtime * 1000)
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO media (source, local_folder_id, rel_path, name, name_key, type, ext, "
            "size_bytes, mtime, status) "
            "VALUES ('local', ?, 'movie.mkv', 'movie.mkv', 'movie.mkv', 'video', 'mkv', 16, ?, 'ok')",
            (lf_id, mtime_ms),
        )
    mid = int(cur.lastrowid or 0)

    # Start background work queue thread? WorkQueue has 0 workers with start_background=False,
    # so drive generation synchronously via ensure + drain on a 1-worker AppState or patch.
    st.lock()

    st2 = AppState(config, start_background=True)
    st2.unlock(PASSPHRASE)
    try:
        app = create_app(config, st2)
        client = TestClient(app, cookies={"triptych_session": config.token})

        first = client.get(f"/api/media/{mid}/stream")
        assert first.status_code == 200
        assert first.headers["content-type"] == "video/mp4"
        assert first.headers["accept-ranges"] == "bytes"
        assert first.content == proxy_bytes
        assert calls == ["local"]

        # Second request with Range header hits encrypted cache without re-transcoding.
        partial = client.get(f"/api/media/{mid}/stream", headers={"Range": "bytes=4-11"})
        assert partial.status_code == 206
        assert partial.content == proxy_bytes[4:12]
        assert calls == ["local"]

        # Changing source mtime invalidates cached proxy and triggers a fresh transcode.
        os.utime(mkv, (2.0, 2.0))
        with transaction(st2.services().catalog.conn()) as c2:
            c2.execute("UPDATE media SET mtime = 2000 WHERE id = ?", (mid,))
        refreshed = client.get(f"/api/media/{mid}/stream")
        assert refreshed.status_code == 200
        assert calls == ["local", "local"]
    finally:
        st2.lock()


def test_drive_video_proxy_and_warmer(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    drive = FakeDrive()
    drive.add_file("remote.mkv", b"raw-drive-mkv-bytes")
    drive.add_file("native.mp4", b"raw-drive-mp4-bytes")

    calls: list[bytes] = []
    proxy_bytes = b"\x00\x00\x00\x18ftypmp42drive-proxy"

    def fake_transcode_from_url(url: str, _duration_ms: int | None) -> bytes:
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1" and parts.port is not None
        conn = http.client.HTTPConnection(parts.hostname, parts.port)
        try:
            conn.request("GET", parts.path)
            calls.append(conn.getresponse().read())
        finally:
            conn.close()
        return proxy_bytes

    monkeypatch.setattr(video, "transcode_proxy_from_url", fake_transcode_from_url)

    st = AppState(config, start_background=True, drive=drive)
    st.setup(PASSPHRASE)
    try:
        srv = st.services()
        assert srv.drive_sync is not None and srv.warmer is not None
        srv.drive_sync.run_once()
        conn = srv.catalog.conn()
        mkv_id = int(conn.execute("SELECT id FROM media WHERE name = 'remote.mkv'").fetchone()["id"])
        mp4_id = int(conn.execute("SELECT id FROM media WHERE name = 'native.mp4'").fetchone()["id"])
        with transaction(conn):
            conn.execute("UPDATE media SET important = 1, important_effective = 1 WHERE id IN (?, ?)", (mkv_id, mp4_id))

        stats_before = srv.warmer.stats()
        assert stats_before.missing_displays == 1  # only remote.mkv needs a proxy, not native.mp4

        app = create_app(config, st)
        client = TestClient(app, cookies={"triptych_session": config.token})
        resp = client.get(f"/api/media/{mkv_id}/stream", headers={"Range": "bytes=0-11"})
        assert resp.status_code == 206
        assert resp.content == proxy_bytes[:12]
        assert calls == [b"raw-drive-mkv-bytes"]

        # Cached now: warmer sees 0 missing previews/proxies and second request doesn't re-transcode.
        assert srv.warmer.stats().missing_displays == 0
        resp2 = client.get(f"/api/media/{mkv_id}/stream")
        assert resp2.status_code == 200
        assert resp2.content == proxy_bytes
        assert len(calls) == 1
    finally:
        st.lock()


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


@pytest.mark.slow
def test_transcode_proxy_from_real_mkv(tmp_path: Path) -> None:
    mkv = tmp_path / "clip.mkv"
    fixtures.write_video(mkv, 2, ["-c:v", "mpeg4", "-pix_fmt", "yuv420p"], 0)
    proxy = video.transcode_proxy(lambda: open_contained_fd(SourceRoot.at(tmp_path), "clip.mkv"), None)
    assert proxy[4:8] == b"ftyp"
    assert len(proxy) > 1000


def test_warming_many_videos_transcodes_one_at_a_time(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    drive = FakeDrive()
    for i in range(6):
        drive.add_file(f"clip{i}.mkv", f"raw-{i}".encode())
    running = 0
    most = 0
    guard = threading.Lock()

    def slow_transcode(_url: str, _duration_ms: int | None) -> bytes:
        nonlocal running, most
        with guard:
            running += 1
            most = max(most, running)
        time.sleep(0.05)
        with guard:
            running -= 1
        return b"\x00\x00\x00\x18ftypmp42proxy"

    monkeypatch.setattr(video, "transcode_proxy_from_url", slow_transcode)
    st = AppState(config, start_background=True, drive=drive)
    st.setup(PASSPHRASE)
    try:
        srv = st.services()
        assert srv.drive_sync is not None and srv.warmer is not None
        srv.drive_sync.run_once()
        conn = srv.catalog.conn()
        with transaction(conn):
            conn.execute("UPDATE media SET important = 1, important_effective = 1 WHERE source = 'drive'")
        srv.warmer.warm_all()
        srv.work.drain()
        assert srv.warmer.stats().missing_displays == 0
        assert srv.work.workers > 1
        assert most == srv.lanes.transcode.limit == 1
    finally:
        st.lock()


def _stream(index: int, kind: str, codec: str, pixels: str = "", cover: bool = False) -> video.Stream:
    return video.Stream(index=index, kind=kind, codec=codec, pixels=pixels, cover=cover)


def test_browser_ready_streams_are_copied_and_others_are_reencoded() -> None:
    ready = [_stream(0, "video", "h264", "yuv420p"), _stream(1, "audio", "aac")]
    assert video.copy_map(ready) == ["-map", "0:0", "-map", "0:1"]
    with_cover = [_stream(0, "video", "mjpeg", "yuvj420p", cover=True), _stream(1, "video", "h264", "yuv420p")]
    assert video.copy_map(with_cover) == ["-map", "0:1"]
    assert video.copy_map([_stream(0, "video", "hevc", "yuv420p")]) is None
    assert video.copy_map([_stream(0, "video", "h264", "yuv420p10le")]) is None
    assert video.copy_map([_stream(0, "video", "h264", "yuv420p"), _stream(1, "audio", "opus")]) is None
    assert video.copy_map([]) is None


def test_a_long_video_gets_enough_time_to_make_its_proxy() -> None:
    assert video.proxy_timeout_s(10 * 60 * 1000) > 10 * 60
    assert video.proxy_timeout_s(None) >= 3600


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "codec", "expected"),
    [
        ("old.mkv", ["-c:v", "mpeg4", "-pix_fmt", "yuv420p"], "old.mp4"),
        ("ready.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"], "ready.mp4"),
        ("ready.mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p"], "ready.mp4"),
    ],
)
def test_uploads_become_browser_playable_mp4s(tmp_path: Path, name: str, codec: list[str], expected: str) -> None:
    source = tmp_path / name
    fixtures.write_video(source, 2, codec, 0)
    data = source.read_bytes()
    converted_name, converted = convert.browser_ready(name, data)
    assert converted_name == expected
    if name == expected:
        assert converted == data
        return
    out = tmp_path / "out.mp4"
    out.write_bytes(converted)
    probed = video.probe_media(f"file:{out}", ())
    assert video.plays_in_browser("mp4", probed.streams)
