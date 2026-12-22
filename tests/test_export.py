from __future__ import annotations

import io
import json
import math
import shutil
import struct
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import PASSPHRASE, FakeClock
from triptych.api.app import create_app
from triptych.catalog.db import Connection, natural_key
from triptych.config import Config
from triptych.drive.fake import ROOT_ID, FakeDrive
from triptych.library import exporter, projects
from triptych.session import AppState, Services


def _ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        pytest.skip("ffmpeg not installed")
    return found


def _ffprobe() -> str:
    found = shutil.which("ffprobe")
    if found is None:
        pytest.skip("ffprobe not installed")
    return found


def _make_color_segments_video(
    path: Path,
    segments: list[tuple[str, float]],
    *,
    width: int = 160,
    height: int = 90,
    fps: int = 10,
    tone_hz: int | None = None,
) -> float:
    """Create a short MP4 whose frames change color across segments, optionally with a sine tone."""
    total_dur = sum(dur for _, dur in segments)
    cmd = [_ffmpeg(), "-y", "-v", "error", "-nostdin"]
    for color, dur in segments:
        cmd += ["-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r={fps}:d={dur:.3f}"]
    if tone_hz is not None:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={tone_hz}:sample_rate=44100:duration={total_dur:.3f}"]

    if len(segments) == 1:
        v_map = "0:v"
        filter_args: list[str] = []
    else:
        inputs = "".join(f"[{i}:v]" for i in range(len(segments)))
        filter_args = ["-filter_complex", f"{inputs}concat=n={len(segments)}:v=1:a=0[vout]"]
        v_map = "[vout]"

    cmd += [*filter_args, "-map", v_map]
    if tone_hz is not None:
        cmd += ["-map", f"{len(segments)}:a", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += [
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(path),
    ]
    subprocess.run(cmd, check=True, timeout=60)
    return total_dur


def _probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            _ffprobe(),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=30,
    )
    return float(out.decode().strip())


def _rgb_pixel(img: Image.Image, xy: tuple[int, int]) -> tuple[int, int, int]:
    px = img.getpixel(xy)
    assert isinstance(px, tuple) and len(px) >= 3
    return int(px[0]), int(px[1]), int(px[2])


def _extract_frame_rgb(path: Path, time_s: float) -> Image.Image:
    raw = subprocess.check_output(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{time_s:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-c:v",
            "png",
            "pipe:1",
        ],
        timeout=30,
    )
    with Image.open(io.BytesIO(raw)) as img:
        return img.convert("RGB")


def _audio_tone_power(path: Path, start_s: float, duration_s: float, freq_hz: float) -> float:
    """Measure DFT magnitude at freq_hz over [start_s, start_s + duration_s] of exported mono PCM."""
    sample_rate = 8000
    raw = subprocess.check_output(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{start_s:.3f}",
            "-t",
            f"{duration_s:.3f}",
            "-i",
            str(path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "pipe:1",
        ],
        timeout=30,
    )
    n = len(raw) // 2
    assert n > 100
    samples = struct.unpack(f"<{n}h", raw[: n * 2])
    # Goertzel algorithm for exact energy at freq_hz
    omega = 2.0 * math.pi * freq_hz / sample_rate
    coeff = 2.0 * math.cos(omega)
    s_prev = 0.0
    s_prev2 = 0.0
    for x in samples:
        s = (x / 32768.0) + coeff * s_prev - s_prev2
        s_prev2 = s_prev
        s_prev = s
    power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
    return math.sqrt(max(0.0, power)) / n


def _insert_drive_media(
    services: Services,
    file_path: Path,
    rel_path: str,
    *,
    media_type: str,
    width: int,
    height: int,
    duration_ms: int | None = None,
) -> int:
    assert services.blobs is not None
    data = file_path.read_bytes()
    blob_id = services.blobs.put(data)
    name = Path(rel_path).name
    ext = Path(rel_path).suffix.lstrip(".")
    cur = services.catalog.conn().execute(
        """
        INSERT INTO media (
            source, drive_file_id, blob_id, sync_state, rel_path, name, name_key,
            ext, type, width, height, duration_ms, size_bytes, mtime, status
        ) VALUES ('drive', ?, ?, 'cached', ?, ?, ?, ?, ?, ?, ?, ?, ?, 100, 'ok')
        """,
        (
            f"test-drive-{rel_path}",
            blob_id,
            rel_path,
            name,
            natural_key(name),
            ext,
            media_type,
            width,
            height,
            duration_ms,
            len(data),
        ),
    )
    assert cur.lastrowid is not None
    return int(cur.lastrowid)


@pytest.fixture
def sample_project_with_media(services: Services, tmp_path: Path) -> dict[str, object]:
    conn = services.catalog.conn()
    sub = tmp_path / "ExportTest"
    sub.mkdir(parents=True, exist_ok=True)

    img1_path = sub / "img1.png"
    img2_path = sub / "img2.jpg"

    Image.new("RGB", (800, 600), (255, 0, 0)).save(img1_path, format="PNG")
    Image.new("RGB", (600, 800), (0, 255, 0)).save(img2_path, format="JPEG")

    m1 = _insert_drive_media(
        services,
        img1_path,
        "ExportTest/img1.png",
        media_type="image",
        width=800,
        height=600,
    )
    m2 = _insert_drive_media(
        services,
        img2_path,
        "ExportTest/img2.jpg",
        media_type="image",
        width=600,
        height=800,
    )

    proj = projects.create_project(conn, "Export Project", width=1920, height=1080, kind="slides")
    pid = int(proj["id"])
    sid1 = int(proj["slides"][0]["id"])
    projects.fill_slide(conn, pid, sid1, [m1, m2])

    proj2 = projects.add_slide(conn, pid, layout_preset="row-2")
    sid2 = int(proj2["slides"][1]["id"])
    projects.fill_slide(conn, pid, sid2, [m2, m1])

    return projects.get_project(conn, pid)


def _seed_legacy_video(conn: Connection, panel_id: int, media_id: int) -> None:
    conn.execute("UPDATE panel SET media_id = ?, manual_pick = 1 WHERE id = ?", (media_id, panel_id))


def test_suggest_export_formats(services: Services) -> None:
    p1 = {"slides": [{"panels": [{"media": {"type": "image"}}]}]}
    s1 = exporter.suggest_export_formats(p1)
    assert s1["suggested"] == "image"
    assert "pdf" in s1["available"]

    p2 = {
        "slides": [
            {"panels": [{"media": {"type": "image"}}]},
            {"panels": [{"media": {"type": "image"}}]},
        ]
    }
    s2 = exporter.suggest_export_formats(p2)
    assert s2["suggested"] == "pdf"
    assert "mp4" in s2["available"]

    p3 = {"slides": [{"panels": [{"media": {"type": "image"}}, {"media": {"type": "video"}}]}]}
    s3 = exporter.suggest_export_formats(p3)
    assert s3["suggested"] == "mp4"
    assert "webm" in s3["available"]


def test_panel_geometry_matches_shared_fixture() -> None:
    fixture = json.loads((Path(__file__).parent / "fixtures" / "panel_geometry.json").read_text())
    for case in fixture["cases"]:
        canvas = case["canvas"]
        for panel, expected in zip(case["panels"], case["expected"], strict=True):
            rect = exporter.compute_panel_rect(canvas["width"], canvas["height"], case["gap"], case["margin"], panel)
            assert rect.left == expected["left"], case["name"]
            assert rect.top == expected["top"], case["name"]
            assert rect.width == expected["width"], case["name"]
            assert rect.height == expected["height"], case["name"]


def test_fit_cover_focal_point_matches_css_object_position() -> None:
    src = Image.new("RGB", (400, 100), (0, 0, 0))
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    for idx, color in enumerate(colors):
        src.paste(color, (idx * 100, 0, (idx + 1) * 100, 100))

    # CSS object-fit: cover + object-position: (fx*100)% 50% crops at left = (400 - 100) * fx
    at_0 = exporter.fit_image_to_panel(src, 100, 100, framing=exporter.Framing(focal_x=0.0))
    assert at_0.getpixel((50, 50)) == (255, 0, 0)

    # At fx=0.25, CSS left = 75 -> crop covers x=[75..175], so center pixel (50) maps to source x=125 (green)
    at_25 = exporter.fit_image_to_panel(src, 100, 100, framing=exporter.Framing(focal_x=0.25))
    assert at_25.getpixel((10, 50)) == (255, 0, 0)
    assert at_25.getpixel((50, 50)) == (0, 255, 0)

    at_100 = exporter.fit_image_to_panel(src, 100, 100, framing=exporter.Framing(focal_x=1.0))
    assert at_100.getpixel((50, 50)) == (255, 255, 0)


_QUADRANTS = {(0, 0): (255, 0, 0), (1, 0): (0, 255, 0), (0, 1): (0, 0, 255), (1, 1): (255, 255, 0)}


def _quadrant_image(width: int, height: int) -> Image.Image:
    img = Image.new("RGB", (width, height))
    for (qx, qy), color in _QUADRANTS.items():
        img.paste(color, (qx * width // 2, qy * height // 2, (qx + 1) * width // 2, (qy + 1) * height // 2))
    return img


def test_rotation_and_mirror_match_shared_fixture() -> None:
    fixture = json.loads((Path(__file__).parent / "fixtures" / "panel_orientation.json").read_text())
    src = _quadrant_image(200, 100)
    for case in fixture["cases"]:
        framing = exporter.Framing(rotation=case["rotation"], mirror=case["mirror"])
        out_w, out_h = framing.unrotated_size(200, 100)
        out = exporter.fit_image_to_panel(src, out_w, out_h, framing=framing)
        assert out.size == (out_w, out_h)
        for point in case["points"]:
            sx, sy = point["source"]
            dx, dy = point["display"]
            expected = _QUADRANTS[(int(sx * 2), int(sy * 2))]
            assert out.getpixel((int(dx * out_w), int(dy * out_h))) == expected, case


def test_zoom_scales_around_the_focal_point() -> None:
    src = _quadrant_image(200, 200)
    top_left = exporter.fit_image_to_panel(src, 100, 100, framing=exporter.Framing(zoom=2.0, focal_x=0.0, focal_y=0.0))
    assert {top_left.getpixel((x, y)) for x in (5, 95) for y in (5, 95)} == {(255, 0, 0)}
    bottom_right = exporter.fit_image_to_panel(
        src, 100, 100, framing=exporter.Framing(zoom=2.0, focal_x=1.0, focal_y=1.0)
    )
    assert {bottom_right.getpixel((x, y)) for x in (5, 95) for y in (5, 95)} == {(255, 255, 0)}
    centered = exporter.fit_image_to_panel(src, 100, 100, framing=exporter.Framing(zoom=4.0))
    assert centered.getpixel((10, 10)) == (255, 0, 0)
    assert centered.getpixel((90, 90)) == (255, 255, 0)


def test_contain_zoom_keeps_letterbox_proportional() -> None:
    src = Image.new("RGB", (200, 100), (255, 0, 0))
    framing = exporter.Framing(fit="contain", zoom=1.5)
    out = exporter.fit_image_to_panel(src, 100, 100, framing=framing, bg_color=(0, 0, 255))
    # contained 100x50 grows to 150x75 centered: rows 12..87 are media, the rest letterbox
    assert out.getpixel((50, 5)) == (0, 0, 255)
    assert out.getpixel((50, 50)) == (255, 0, 0)
    assert out.getpixel((50, 95)) == (0, 0, 255)


def test_fit_contain_letterbox_uses_project_bg_color_and_focal_point(
    services: Services,
    tmp_path: Path,
) -> None:
    sub = tmp_path / "LetterboxTest"
    sub.mkdir(parents=True, exist_ok=True)
    wide_path = sub / "wide.png"
    Image.new("RGB", (400, 100), (220, 40, 40)).save(wide_path, format="PNG")
    mid = _insert_drive_media(
        services,
        wide_path,
        "LetterboxTest/wide.png",
        media_type="image",
        width=400,
        height=100,
    )

    conn = services.catalog.conn()
    proj = projects.create_project(
        conn,
        "BgColor Project",
        width=200,
        height=200,
        bg_color="#224466",
        gap=0,
        margin=0,
        default_fit="contain",
        kind="slides",
    )
    pid = int(proj["id"])
    sid = int(proj["slides"][0]["id"])
    projects.change_slide_layout(conn, pid, sid, "custom", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}])
    proj = projects.get_project(conn, pid)
    panel_id = int(proj["slides"][0]["panels"][0]["id"])

    # focal_y = 0.0 -> image aligned to top [0..50], letterbox [50..200] in #224466 (NOT black)
    projects.update_panel(conn, pid, panel_id, {"media_id": mid, "fit": "contain", "focal_y": 0.0})
    out_top = tmp_path / "top.png"
    exporter.export_single_image(services, projects.get_project(conn, pid), out_top)
    with Image.open(out_top) as img:
        assert img.getpixel((100, 20)) == (220, 40, 40)
        assert img.getpixel((100, 150)) == (0x22, 0x44, 0x66)

    # focal_y = 1.0 -> letterbox [0..150] in #224466, image aligned to bottom [150..200]
    projects.update_panel(conn, pid, panel_id, {"focal_y": 1.0})
    out_bottom = tmp_path / "bottom.png"
    exporter.export_single_image(services, projects.get_project(conn, pid), out_bottom)
    with Image.open(out_bottom) as img:
        assert img.getpixel((100, 20)) == (0x22, 0x44, 0x66)
        assert img.getpixel((100, 175)) == (220, 40, 40)


def test_export_single_image(services: Services, sample_project_with_media: dict[str, object], tmp_path: Path) -> None:
    out_png = tmp_path / "slide_export.png"
    exporter.export_single_image(services, sample_project_with_media, out_png, slide_index=0, image_format="png")
    assert out_png.exists()

    with Image.open(out_png) as img:
        assert img.size == (1920, 1080)
        assert img.format == "PNG"

    out_jpg = tmp_path / "slide_export.jpg"
    exporter.export_single_image(
        services, sample_project_with_media, out_jpg, slide_index=0, image_format="jpg", quality=85
    )
    assert out_jpg.exists()
    with Image.open(out_jpg) as img:
        assert img.size == (1920, 1080)
        assert img.format == "JPEG"


def test_export_pdf_and_zip(services: Services, sample_project_with_media: dict[str, object], tmp_path: Path) -> None:
    out_pdf = tmp_path / "deck.pdf"
    exporter.export_pdf(services, sample_project_with_media, out_pdf)
    assert out_pdf.exists()
    assert out_pdf.stat().st_size > 1000

    out_zip = tmp_path / "slides.zip"
    exporter.export_zip(services, sample_project_with_media, out_zip, image_format="png")
    assert out_zip.exists()
    assert out_zip.stat().st_size > 100


def test_compute_slide_audio_schedule_matches_player_rules() -> None:
    # Left-to-right tie-break when started together; handoff when left freezes (loop=False)
    panels_handoff = [
        exporter.AudioPanelSpec(panel_id=20, panel_index=1, x=0.5, y=0.0, clip_duration=5.0, loop=False, unmuted=False),
        exporter.AudioPanelSpec(panel_id=10, panel_index=0, x=0.0, y=0.0, clip_duration=2.0, loop=False, unmuted=False),
    ]
    sched = exporter.compute_slide_audio_schedule(panels_handoff, 5.0)
    assert sched == {10: [(0.0, 2.0)], 20: [(2.0, 5.0)]}

    # Looping primary keeps its place for the entire slide
    panels_loop = [
        exporter.AudioPanelSpec(panel_id=10, panel_index=0, x=0.0, y=0.0, clip_duration=2.0, loop=True, unmuted=False),
        exporter.AudioPanelSpec(panel_id=20, panel_index=1, x=0.5, y=0.0, clip_duration=5.0, loop=False, unmuted=False),
    ]
    assert exporter.compute_slide_audio_schedule(panels_loop, 5.0) == {10: [(0.0, 5.0)]}

    # Unmuted panel plays simultaneously alongside primary
    panels_unmuted = [
        exporter.AudioPanelSpec(panel_id=10, panel_index=0, x=0.0, y=0.0, clip_duration=5.0, loop=True, unmuted=False),
        exporter.AudioPanelSpec(panel_id=20, panel_index=1, x=0.5, y=0.0, clip_duration=3.0, loop=False, unmuted=True),
    ]
    assert exporter.compute_slide_audio_schedule(panels_unmuted, 5.0) == {
        10: [(0.0, 5.0)],
        20: [(0.0, 3.0)],
    }


def test_open_media_stream_uses_range_reads_for_drive_and_blobs(
    config: Config,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_drive = FakeDrive()
    buf_cloud = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 200, 30)).save(buf_cloud, format="PNG")
    cloud_bytes = buf_cloud.getvalue()
    cloud_file = fake_drive.add_file("cloud.png", cloud_bytes)

    buf_blob = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 30, 180)).save(buf_blob, format="PNG")
    blob_bytes = buf_blob.getvalue()
    blob_file = fake_drive.add_file("cached.png", blob_bytes)

    ranges_seen: list[tuple[int, int]] = []
    orig_download = fake_drive.download

    def tracking_download(file_id: str, start: int, end: int) -> bytes:
        ranges_seen.append((start, end))
        return orig_download(file_id, start, end)

    monkeypatch.setattr(fake_drive, "download", tracking_download)

    st = AppState(config, clock=clock, start_background=False, drive=fake_drive)
    try:
        st.setup(PASSPHRASE)
        svc = st.services()
        assert svc.drive_sync is not None
        assert svc.blobs is not None
        svc.drive_sync.run_once()

        blob_id = svc.blobs.put(blob_bytes)
        conn = svc.catalog.conn()
        conn.execute(
            "UPDATE media SET blob_id = ?, sync_state = 'cached' WHERE drive_file_id = ?",
            (blob_id, blob_file.id),
        )

        # Ensure full-blob decryption (blobs.get) is never called during export
        def forbid_full_get(_blob_id: str) -> bytes:
            raise AssertionError("blobs.get() must not be called; use blobs.read_range()")

        monkeypatch.setattr(svc.blobs, "get", forbid_full_get)

        cloud_mid = int(conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (cloud_file.id,)).fetchone()["id"])
        blob_mid = int(conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (blob_file.id,)).fetchone()["id"])

        proj = projects.create_project(conn, "Drive Stream Test", width=128, height=64, gap=0, margin=0, kind="slides")
        pid = int(proj["id"])
        sid = int(proj["slides"][0]["id"])
        projects.change_slide_layout(conn, pid, sid, "row-2")
        projects.fill_slide(conn, pid, sid, [cloud_mid, blob_mid])

        rendered = exporter.render_slide_image(
            svc, projects.get_project(conn, pid), projects.get_project(conn, pid)["slides"][0]
        )
        assert rendered.getpixel((32, 32)) == (10, 200, 30)
        assert rendered.getpixel((96, 32)) == (200, 30, 180)
        assert ranges_seen, "expected DriveClient.download range calls"
    finally:
        st.lock()


def test_export_defaults_to_drive_triptych_exports_folder(config: Config, clock: FakeClock) -> None:
    fake_drive = FakeDrive()
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), (40, 120, 220)).save(buf, format="PNG")
    drive_img = fake_drive.add_file("photo.png", buf.getvalue())

    st = AppState(config, clock=clock, start_background=False, drive=fake_drive)
    try:
        st.setup(PASSPHRASE)
        svc = st.services()
        assert svc.drive_sync is not None
        svc.drive_sync.run_once()

        conn = svc.catalog.conn()
        mid = int(conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (drive_img.id,)).fetchone()["id"])
        proj = projects.create_project(conn, "My Holiday", width=320, height=180, kind="slides")
        pid = int(proj["id"])
        projects.fill_slide(conn, pid, int(proj["slides"][0]["id"]), [mid])

        app = create_app(config, st)
        client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": config.token})

        # Default export with Drive connected uploads to "Triptych Exports" (auto-created)
        res = client.post(f"/api/projects/{pid}/export", json={"format": "png", "settings": {"slide_index": 0}})
        assert res.status_code == 200
        job_id = int(res.json()["id"])
        svc.work.drain()

        status = client.get(f"/api/projects/exports/{job_id}").json()
        assert status["status"] == "completed"
        parsed = exporter.parse_drive_output_path(str(status["output_path"]))
        assert parsed is not None
        uploaded_id, uploaded_name = parsed
        assert uploaded_name.endswith(".png")

        export_folders = [
            f for f in fake_drive.list_all() if f.is_folder and f.name == "Triptych Exports" and f.parent == ROOT_ID
        ]
        assert len(export_folders) == 1
        uploaded_file = fake_drive.peek(uploaded_id)
        assert uploaded_file.parent == export_folders[0].id

        # No plain file left next to catalog
        catalog_exports = config.data_dir / "exports"
        assert not list(catalog_exports.glob("*.png")) if catalog_exports.exists() else True

        # Download endpoint streams directly from Drive
        dl = client.get(f"/api/projects/exports/{job_id}/download")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(dl.content)) as img:
            assert img.size == (320, 180)

        listed = client.get("/api/projects/exports").json()
        assert listed[0]["id"] == job_id
        assert listed[0]["project_name"] == "My Holiday"
        assert listed[0]["destination"] == "drive"
        assert listed[0]["file_name"] == uploaded_name
        exports_folder = conn.execute("SELECT id FROM folder WHERE name = 'Triptych Exports'").fetchone()
        assert listed[0]["folder_id"] == exports_folder["id"]
        assert listed[0]["media_id"] is not None

        # Second export reuses existing "Triptych Exports" folder without duplicating it
        res2 = client.post(f"/api/projects/{pid}/export", json={"format": "png", "settings": {"slide_index": 0}})
        assert res2.status_code == 200
        svc.work.drain()
        export_folders_after = [
            f for f in fake_drive.list_all() if f.is_folder and f.name == "Triptych Exports" and f.parent == ROOT_ID
        ]
        assert len(export_folders_after) == 1
    finally:
        st.lock()


def test_export_local_uses_chosen_or_settings_folder_unencrypted(
    state: AppState,
    sample_project_with_media: dict[str, object],
    tmp_path: Path,
) -> None:
    app = create_app(state.config, state)
    client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token})
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]

    # 1. Explicit chosen output_dir
    chosen_dir = tmp_path / "chosen_exports"
    res = client.post(
        f"/api/projects/{pid}/export",
        json={
            "format": "png",
            "settings": {"destination": "local", "output_dir": str(chosen_dir), "slide_index": 0},
        },
    )
    assert res.status_code == 200
    job_id = int(res.json()["id"])
    state.services().work.drain()

    job = client.get(f"/api/projects/exports/{job_id}").json()
    assert job["status"] == "completed"
    out_path = Path(str(job["output_path"]))
    assert out_path.parent == chosen_dir
    assert out_path.is_file()
    with Image.open(out_path) as img:
        assert img.format == "PNG"
        assert img.size == (1920, 1080)

    # 2. Configured Settings local_export_dir
    settings_dir = tmp_path / "settings_exports"
    put_res = client.put("/api/settings", json={"local_export_dir": str(settings_dir)})
    assert put_res.status_code == 200
    assert put_res.json()["local_export_dir"] == str(settings_dir)

    res2 = client.post(
        f"/api/projects/{pid}/export",
        json={"format": "png", "settings": {"destination": "local", "slide_index": 0}},
    )
    assert res2.status_code == 200
    job2_id = int(res2.json()["id"])
    state.services().work.drain()

    job2 = client.get(f"/api/projects/exports/{job2_id}").json()
    assert job2["status"] == "completed"
    out_path2 = Path(str(job2["output_path"]))
    assert out_path2.parent == settings_dir
    with Image.open(out_path2) as img:
        assert img.format == "PNG"


def test_export_api_endpoints(
    state: AppState,
    library: Path,
    sample_project_with_media: dict[str, object],
) -> None:
    app = create_app(state.config, state)
    client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token})
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]

    res = client.get(f"/api/projects/{pid}/export/formats")
    assert res.status_code == 200
    formats = res.json()
    assert formats["suggested"] == "pdf"

    res = client.post(
        f"/api/projects/{pid}/export",
        json={"format": "png", "settings": {"slide_index": 0, "quality": 90}},
    )
    assert res.status_code == 200
    job = res.json()
    job_id = int(job["id"])

    state.services().work.drain()

    res = client.get(f"/api/projects/exports/{job_id}")
    assert res.status_code == 200
    status_data = res.json()
    assert status_data["status"] == "completed"
    assert status_data["progress"] == 1.0
    assert status_data["output_path"] is not None

    res = client.get(f"/api/projects/exports/{job_id}/download")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert len(res.content) > 500

    res = client.delete(f"/api/projects/exports/{job_id}")
    assert res.status_code == 200
    assert res.json()["status"] == "completed"

    assert job_id in [e["id"] for e in client.get("/api/projects/exports").json()]
    assert client.post(f"/api/projects/exports/{job_id}/dismiss").status_code == 200
    assert job_id not in [e["id"] for e in client.get("/api/projects/exports").json()]


def test_cancel_during_run_stays_cancelled(
    services: Services, sample_project_with_media: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = services.catalog.conn()
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]
    job = exporter.create_export_job(conn, pid, "pdf", {"quality": 90})
    job_id = int(job["id"])

    original = exporter.export_pdf

    def canceling_pdf(
        services: Services,
        project: dict[str, Any],
        out_path: Path,
        *,
        quality: int = 90,
        scale: float = 1.0,
        progress_cb: Callable[[float], None] | None = None,
    ) -> Path:
        exporter.cancel_export_job(conn, job_id)
        assert progress_cb is not None
        progress_cb(0.2)
        return original(services, project, out_path, quality=quality, scale=scale, progress_cb=progress_cb)

    monkeypatch.setattr(exporter, "export_pdf", canceling_pdf)
    exporter.run_export_job(services, job_id, tmp_path)
    row = exporter.get_export_job(conn, job_id)
    assert row["status"] == "cancelled"
    assert row["error"] is None
    assert not list(tmp_path.glob("*.pdf"))


def test_video_export_real_clip_playback_in_out_and_bg_letterbox(
    services: Services,
    tmp_path: Path,
) -> None:
    sub = tmp_path / "VidExport"
    sub.mkdir(parents=True, exist_ok=True)
    vid_path = sub / "colors.mp4"
    # 4s clip: [0..1] red, [1..2] green, [2..3] blue, [3..4] yellow
    _make_color_segments_video(
        vid_path,
        [("0xdd2020", 1.0), ("0x20dd20", 1.0), ("0x2020dd", 1.0), ("0xdddd20", 1.0)],
        width=160,
        height=40,
        fps=10,
    )
    mid = _insert_drive_media(
        services,
        vid_path,
        "VidExport/colors.mp4",
        media_type="video",
        width=160,
        height=40,
        duration_ms=4000,
    )

    conn = services.catalog.conn()
    proj = projects.create_project(
        conn,
        "Video Clip Test",
        width=160,
        height=160,
        bg_color="#224466",
        gap=0,
        margin=0,
        default_fit="contain",
        kind="slides",
    )
    pid = int(proj["id"])
    sid = int(proj["slides"][0]["id"])
    projects.change_slide_layout(conn, pid, sid, "custom", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}])
    proj = projects.get_project(conn, pid)
    panel_id = int(proj["slides"][0]["panels"][0]["id"])
    # Trim to [1.0, 3.0] -> green then blue, 2.0s total
    _seed_legacy_video(conn, panel_id, mid)
    projects.update_panel(conn, pid, panel_id, {"in_point": 1.0, "out_point": 3.0, "fit": "contain", "focal_y": 0.0})

    out_mp4 = tmp_path / "clip_export.mp4"
    exporter.export_video_slideshow(
        services,
        projects.get_project(conn, pid),
        out_mp4,
        video_format="mp4",
        resolution="canvas",
        fps=10,
        quality="high",
    )
    assert out_mp4.exists()

    dur = _probe_duration(out_mp4)
    assert 1.8 <= dur <= 2.3, f"expected ~2.0s clip duration, got {dur}"

    # Frame at t=0.4s must be GREEN (from source t=1.4s), NOT red!
    f1 = _extract_frame_rgb(out_mp4, 0.4)
    r1, g1, b1 = _rgb_pixel(f1, (80, 20))
    assert g1 > 160 and r1 < 80 and b1 < 80, f"expected green at t=0.4s, got {(r1, g1, b1)}"

    # Letterbox at y=120 must match project bg_color #224466, NOT black!
    lr, lg, lb = _rgb_pixel(f1, (80, 120))
    assert abs(lr - 0x22) <= 15 and abs(lg - 0x44) <= 15 and abs(lb - 0x66) <= 15, f"letterbox was {(lr, lg, lb)}"

    # Frame at t=1.5s must be BLUE (from source t=2.5s) -> real video playback, not a still frame!
    f2 = _extract_frame_rgb(out_mp4, 1.5)
    r2, g2, b2 = _rgb_pixel(f2, (80, 20))
    assert b2 > 160 and r2 < 80 and g2 < 80, f"expected blue at t=1.5s, got {(r2, g2, b2)}"


def test_video_export_rotates_mirrors_and_zooms_like_the_player(services: Services, tmp_path: Path) -> None:
    sub = tmp_path / "Rotate"
    sub.mkdir(parents=True, exist_ok=True)
    vid_path = sub / "halves.mp4"
    subprocess.run(
        [
            *(_ffmpeg(), "-y", "-v", "error", "-nostdin"),
            *("-f", "lavfi", "-i", "color=c=0xdd2020:s=80x80:r=10:d=1"),
            *("-f", "lavfi", "-i", "color=c=0x20dd20:s=80x80:r=10:d=1"),
            *("-filter_complex", "[0:v][1:v]hstack[v]", "-map", "[v]", "-an"),
            *("-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid_path)),
        ],
        check=True,
    )
    mid = _insert_drive_media(
        services, vid_path, "Rotate/halves.mp4", media_type="video", width=160, height=80, duration_ms=1000
    )
    conn = services.catalog.conn()
    proj = projects.create_project(conn, "Turned", width=80, height=160, gap=0, margin=0)
    pid = int(proj["id"])
    track = int(proj["slides"][0]["panels"][0]["id"])
    projects.add_clips(conn, pid, track, [mid])

    def render(updates: dict[str, object], name: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        project = projects.update_panel(conn, pid, track, updates)
        out = tmp_path / name
        exporter.export_video_slideshow(services, project, out, resolution="canvas", fps=10)
        frame = _extract_frame_rgb(out, 0.5)
        return _rgb_pixel(frame, (40, 20)), _rgb_pixel(frame, (40, 140))

    def is_red(px: tuple[int, int, int]) -> bool:
        return px[0] > 160 and px[1] < 100

    def is_green(px: tuple[int, int, int]) -> bool:
        return px[1] > 160 and px[0] < 100

    top, bottom = render({"rotation": 90}, "cw.mp4")
    assert is_red(top) and is_green(bottom), (top, bottom)
    top, bottom = render({"rotation": 90, "mirror": True}, "cw_mirror.mp4")
    assert is_green(top) and is_red(bottom), (top, bottom)
    top, bottom = render({"rotation": 270, "mirror": False, "zoom": 2.0, "focal_x": 1.0, "focal_y": 0.5}, "zoom.mp4")
    assert is_green(top) and is_green(bottom), (top, bottom)


def test_video_export_audio_arbitration_handoff_loop_and_unmute(
    services: Services,
    tmp_path: Path,
) -> None:
    sub = tmp_path / "AudioExport"
    sub.mkdir(parents=True, exist_ok=True)
    left_vid = sub / "left_440.mp4"
    right_vid = sub / "right_1200.mp4"

    _make_color_segments_video(left_vid, [("0xcc2020", 1.5)], width=80, height=80, fps=10, tone_hz=440)
    _make_color_segments_video(right_vid, [("0x2020cc", 3.2)], width=80, height=80, fps=10, tone_hz=1200)

    m_left = _insert_drive_media(
        services,
        left_vid,
        "AudioExport/left_440.mp4",
        media_type="video",
        width=80,
        height=80,
        duration_ms=1500,
    )
    m_right = _insert_drive_media(
        services,
        right_vid,
        "AudioExport/right_1200.mp4",
        media_type="video",
        width=80,
        height=80,
        duration_ms=3200,
    )

    conn = services.catalog.conn()
    proj = projects.create_project(conn, "Audio Arbitration", width=160, height=90, gap=0, margin=0, kind="slides")
    pid = int(proj["id"])
    sid = int(proj["slides"][0]["id"])
    projects.change_slide_layout(conn, pid, sid, "row-2")
    proj = projects.get_project(conn, pid)
    p0 = int(proj["slides"][0]["panels"][0]["id"])
    p1 = int(proj["slides"][0]["panels"][1]["id"])

    # Case 1: Left freezes at 1.5s (loop=False), neither explicitly unmuted -> 440Hz in [0.2..1.2], 1200Hz in [2.0..3.0]
    _seed_legacy_video(conn, p0, m_left)
    _seed_legacy_video(conn, p1, m_right)
    projects.update_panel(conn, pid, p0, {"loop": False, "unmuted": False})
    projects.update_panel(conn, pid, p1, {"loop": False, "unmuted": False})
    out_handoff = tmp_path / "handoff.mp4"
    exporter.export_video_slideshow(services, projects.get_project(conn, pid), out_handoff, resolution="canvas", fps=10)

    early_440 = _audio_tone_power(out_handoff, 0.2, 0.9, 440.0)
    early_1200 = _audio_tone_power(out_handoff, 0.2, 0.9, 1200.0)
    late_440 = _audio_tone_power(out_handoff, 2.0, 0.9, 440.0)
    late_1200 = _audio_tone_power(out_handoff, 2.0, 0.9, 1200.0)
    assert early_440 > 0.025 and early_1200 < 0.005, (early_440, early_1200)
    assert late_1200 > 0.025 and late_440 < 0.005, (late_440, late_1200)

    # Case 2: Left loops (loop=True), right muted -> left keeps primary audio even at t=2.0..2.9!
    projects.update_panel(conn, pid, p0, {"loop": True, "unmuted": False})
    projects.update_panel(conn, pid, p1, {"loop": False, "unmuted": False})
    out_loop = tmp_path / "loop_primary.mp4"
    exporter.export_video_slideshow(services, projects.get_project(conn, pid), out_loop, resolution="canvas", fps=10)

    loop_late_440 = _audio_tone_power(out_loop, 2.0, 0.9, 440.0)
    loop_late_1200 = _audio_tone_power(out_loop, 2.0, 0.9, 1200.0)
    assert loop_late_440 > 0.025 and loop_late_1200 < 0.005, (loop_late_440, loop_late_1200)

    # Case 3: Right unmuted=True alongside looping primary -> BOTH 440Hz and 1200Hz audible!
    projects.update_panel(conn, pid, p1, {"unmuted": True})
    out_both = tmp_path / "both_unmuted.mp4"
    exporter.export_video_slideshow(services, projects.get_project(conn, pid), out_both, resolution="canvas", fps=10)

    both_440 = _audio_tone_power(out_both, 0.2, 0.9, 440.0)
    both_1200 = _audio_tone_power(out_both, 0.2, 0.9, 1200.0)
    assert both_440 > 0.02 and both_1200 > 0.02, (both_440, both_1200)


def test_video_export_crossfade_between_slides(
    services: Services,
    tmp_path: Path,
) -> None:
    _ffmpeg()
    _ffprobe()
    sub = tmp_path / "CrossfadeExport"
    sub.mkdir(parents=True, exist_ok=True)
    red_path = sub / "red.png"
    blue_path = sub / "blue.png"
    Image.new("RGB", (160, 90), (240, 20, 20)).save(red_path, format="PNG")
    Image.new("RGB", (160, 90), (20, 20, 240)).save(blue_path, format="PNG")

    m_red = _insert_drive_media(
        services,
        red_path,
        "CrossfadeExport/red.png",
        media_type="image",
        width=160,
        height=90,
    )
    m_blue = _insert_drive_media(
        services,
        blue_path,
        "CrossfadeExport/blue.png",
        media_type="image",
        width=160,
        height=90,
    )

    conn = services.catalog.conn()
    proj = projects.create_project(
        conn,
        "Crossfade Deck",
        width=160,
        height=90,
        gap=0,
        margin=0,
        default_image_duration=2.0,
        crossfade=0.8,
        kind="slides",
    )
    pid = int(proj["id"])
    sid1 = int(proj["slides"][0]["id"])
    projects.change_slide_layout(conn, pid, sid1, "custom", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}])
    projects.fill_slide(conn, pid, sid1, [m_red])

    proj2 = projects.add_slide(
        conn, pid, layout_preset="custom", custom_layout=[{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}]
    )
    sid2 = int(proj2["slides"][1]["id"])
    projects.fill_slide(conn, pid, sid2, [m_blue])

    full_proj = projects.get_project(conn, pid)

    out_no_xf = tmp_path / "no_xf.mp4"
    exporter.export_video_slideshow(services, full_proj, out_no_xf, resolution="canvas", fps=10, crossfade=False)
    dur_no_xf = _probe_duration(out_no_xf)
    assert 3.8 <= dur_no_xf <= 4.3, dur_no_xf

    out_xf = tmp_path / "with_xf.mp4"
    exporter.export_video_slideshow(services, full_proj, out_xf, resolution="canvas", fps=10, crossfade=True)
    dur_xf = _probe_duration(out_xf)
    # 2.0 + 2.0 - 0.8 = 3.2s
    assert 3.0 <= dur_xf <= 3.45, dur_xf

    # Midpoint of crossfade (offset = 1.2s, midpoint = 1.6s) blends red and blue into purple
    mid_frame = _extract_frame_rgb(out_xf, 1.6)
    mr, mg, mb = _rgb_pixel(mid_frame, (80, 45))
    assert mr > 80 and mb > 80 and mg < 60, f"expected red+blue crossfade blend at t=1.6s, got {(mr, mg, mb)}"


def test_video_export_streams_drive_and_encrypted_blob_video(
    config: Config,
    clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vid_file = tmp_path / "drive_src.mp4"
    _make_color_segments_video(vid_file, [("0xee2020", 1.0), ("0x20ee20", 1.0)], width=160, height=90, fps=10)
    vid_bytes = vid_file.read_bytes()

    fake_drive = FakeDrive()
    drive_vid = fake_drive.add_file("drive_src.mp4", vid_bytes)

    st = AppState(config, clock=clock, start_background=False, drive=fake_drive)
    try:
        st.setup(PASSPHRASE)
        svc = st.services()
        assert svc.drive_sync is not None
        assert svc.blobs is not None
        svc.drive_sync.run_once()

        # Store as encrypted blob and ensure blobs.get() is never used
        blob_id = svc.blobs.put(vid_bytes)
        conn = svc.catalog.conn()
        conn.execute(
            "UPDATE media SET blob_id = ?, sync_state = 'cached', duration_ms = 2000 WHERE drive_file_id = ?",
            (blob_id, drive_vid.id),
        )

        def forbid_full_get(_blob_id: str) -> bytes:
            raise AssertionError("blobs.get() must not be called; stream via blobs.read_range()")

        monkeypatch.setattr(svc.blobs, "get", forbid_full_get)

        mid = int(conn.execute("SELECT id FROM media WHERE drive_file_id = ?", (drive_vid.id,)).fetchone()["id"])
        proj = projects.create_project(conn, "Blob Video", width=160, height=90, gap=0, margin=0, kind="slides")
        pid = int(proj["id"])
        sid = int(proj["slides"][0]["id"])
        projects.change_slide_layout(conn, pid, sid, "custom", [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}])
        _seed_legacy_video(conn, int(projects.get_project(conn, pid)["slides"][0]["panels"][0]["id"]), mid)

        out_mp4 = tmp_path / "blob_out.mp4"
        exporter.export_video_slideshow(svc, projects.get_project(conn, pid), out_mp4, resolution="canvas", fps=10)
        assert out_mp4.exists()
        f1 = _extract_frame_rgb(out_mp4, 0.3)
        f2 = _extract_frame_rgb(out_mp4, 1.5)
        assert _rgb_pixel(f1, (80, 45))[0] > 160
        assert _rgb_pixel(f2, (80, 45))[1] > 160
    finally:
        st.lock()


@pytest.mark.slow
def test_export_video_slideshow(
    services: Services,
    sample_project_with_media: dict[str, object],
    tmp_path: Path,
) -> None:
    out_mp4 = tmp_path / "slideshow.mp4"
    exporter.export_video_slideshow(
        services,
        sample_project_with_media,
        out_mp4,
        video_format="mp4",
        resolution="720p",
        fps=24,
    )
    assert out_mp4.exists()
    assert out_mp4.stat().st_size > 2000


def _fake_image_export(
    behavior: Callable[[Callable[[float], None]], None],
) -> Callable[..., Path]:
    def run(_services: Services, _project: dict[str, Any], out_path: Path, **kwargs: Any) -> Path:
        behavior(kwargs["progress_cb"])
        out_path.write_bytes(b"png")
        return out_path

    return run


def test_export_interrupted_by_shutdown_waits_and_resumes(
    services: Services, sample_project_with_media: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = services.catalog.conn()
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]
    job_id = int(exporter.create_export_job(conn, pid, "png", {"destination": "local"})["id"])

    def shut_down_midway(progress: Callable[[float], None]) -> None:
        services.stopping.set()
        progress(0.5)

    monkeypatch.setattr(exporter, "export_single_image", _fake_image_export(shut_down_midway))
    exporter.run_export_job(services, job_id, tmp_path)
    interrupted = exporter.get_export_job(conn, job_id)
    assert (interrupted["status"], interrupted["error"], interrupted["stage"]) == ("pending", None, None)
    assert conn.execute("SELECT count(*) FROM sync_queue WHERE op = 'log'").fetchone()[0] == 0

    services.stopping.clear()
    monkeypatch.setattr(exporter, "export_single_image", _fake_image_export(lambda progress: progress(0.5)))
    assert exporter.resume_export_jobs(services, None) == [job_id]
    services.work.drain()
    assert exporter.get_export_job(conn, job_id)["status"] == "completed"


def test_jobs_left_running_by_a_crash_restart_on_unlock(
    services: Services, sample_project_with_media: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = services.catalog.conn()
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]
    crashed = int(exporter.create_export_job(conn, pid, "png", {"destination": "local"})["id"])
    exporter.update_export_job(conn, crashed, status="running", stage="encoding", progress=0.6)
    dismissed = int(exporter.create_export_job(conn, pid, "png", {"destination": "local"})["id"])
    conn.execute("UPDATE export_job SET dismissed = 1 WHERE id = ?", (dismissed,))

    monkeypatch.setattr(exporter, "export_single_image", _fake_image_export(lambda progress: progress(0.5)))
    assert exporter.resume_export_jobs(services, None) == [crashed]
    services.work.drain()
    assert exporter.get_export_job(conn, crashed)["status"] == "completed"


def test_failed_export_queues_a_readable_drive_log_and_can_be_dismissed(
    state: AppState, services: Services, sample_project_with_media: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(
        create_app(state.config, state), base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token}
    )
    conn = services.catalog.conn()
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]

    def explode(_progress: Callable[[float], None]) -> None:
        raise exporter.ExportError("ffmpeg failed (1): moov atom not found")

    monkeypatch.setattr(exporter, "export_single_image", _fake_image_export(explode))
    job_id = int(client.post(f"/api/projects/{pid}/export", json={"format": "png", "settings": {}}).json()["id"])
    services.work.drain()
    assert exporter.get_export_job(conn, job_id)["status"] == "failed"

    (payload,) = [json.loads(r["payload"]) for r in conn.execute("SELECT payload FROM sync_queue WHERE op = 'log'")]
    assert payload["folder"] == exporter.LOG_FOLDER
    assert payload["name"].endswith(f"_job{job_id}.txt")
    assert "moov atom not found" in payload["content"]
    assert "Format: png" in payload["content"]

    assert client.post(f"/api/projects/exports/{job_id}/dismiss").status_code == 200
    assert client.get("/api/projects/exports").json() == []

    pending = int(exporter.create_export_job(conn, pid, "png", {})["id"])
    assert client.post(f"/api/projects/exports/{pending}/dismiss").status_code == 409


def test_video_project_export_plays_trimmed_clips_and_images_back_to_back(services: Services, tmp_path: Path) -> None:
    sub = tmp_path / "TrackExport"
    sub.mkdir(parents=True, exist_ok=True)
    _make_color_segments_video(sub / "a.mp4", [("0xdd2020", 1.0), ("0x20dd20", 1.0), ("0x2020dd", 1.0)], tone_hz=440)
    _make_color_segments_video(sub / "b.mp4", [("0xdddd20", 2.0)])
    Image.new("RGB", (160, 90), (240, 240, 240)).save(sub / "still.png")
    a = _insert_drive_media(
        services,
        sub / "a.mp4",
        "TrackExport/a.mp4",
        media_type="video",
        width=160,
        height=90,
        duration_ms=3000,
    )
    b = _insert_drive_media(
        services,
        sub / "b.mp4",
        "TrackExport/b.mp4",
        media_type="video",
        width=160,
        height=90,
        duration_ms=2000,
    )
    still = _insert_drive_media(
        services,
        sub / "still.png",
        "TrackExport/still.png",
        media_type="image",
        width=160,
        height=90,
    )

    conn = services.catalog.conn()
    proj = projects.create_project(conn, "Cut", width=160, height=90, gap=0, margin=0)
    track = int(proj["slides"][0]["panels"][0]["id"])
    proj = projects.add_clips(conn, int(proj["id"]), track, [a, still, b])
    first, image, _last = (int(c["id"]) for c in proj["slides"][0]["panels"][0]["clips"])
    projects.update_clip(conn, int(proj["id"]), first, {"in_point": 1.0, "out_point": 2.0})
    proj = projects.update_clip(conn, int(proj["id"]), image, {"duration": 1.0})
    assert proj["total_duration"] == 4.0

    out = tmp_path / "cut.mp4"
    exporter.export_video_slideshow(services, proj, out, resolution="canvas", fps=10)
    assert abs(_probe_duration(out) - 4.0) < 0.25
    green, white, yellow = (_rgb_pixel(_extract_frame_rgb(out, t), (80, 45)) for t in (0.5, 1.5, 3.0))
    assert green[1] > 160 and green[0] < 100, green
    assert min(white) > 200, white
    assert yellow[0] > 160 and yellow[1] > 160 and yellow[2] < 100, yellow
    assert _audio_tone_power(out, 0.1, 0.8, 440.0) > 0.025
    assert _audio_tone_power(out, 2.2, 0.6, 440.0) < 0.005
