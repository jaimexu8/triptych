from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from triptych.api.app import create_app
from triptych.catalog.db import natural_key
from triptych.library import exporter, projects
from triptych.session import AppState, Services


@pytest.fixture
def sample_project_with_media(services: Services, library: Path) -> dict[str, object]:
    conn = services.catalog.conn()
    # Create sample media files on disk in library root
    sub = library / "ExportTest"
    sub.mkdir(parents=True, exist_ok=True)

    img1_path = sub / "img1.png"
    img2_path = sub / "img2.jpg"

    Image.new("RGB", (800, 600), (255, 0, 0)).save(img1_path, format="PNG")
    Image.new("RGB", (600, 800), (0, 255, 0)).save(img2_path, format="JPEG")

    cur1 = conn.execute(
        """
        INSERT INTO media (
            source, local_folder_id, rel_path, name, name_key,
            ext, type, width, height, size_bytes, mtime, status
        ) VALUES ('local', 1, 'ExportTest/img1.png', 'img1.png', ?, '.png', 'image', 800, 600, 1000, 100, 'ok')
        """,
        (natural_key("img1.png"),),
    )
    assert cur1.lastrowid is not None
    m1 = int(cur1.lastrowid)

    cur2 = conn.execute(
        """
        INSERT INTO media (
            source, local_folder_id, rel_path, name, name_key,
            ext, type, width, height, size_bytes, mtime, status
        ) VALUES ('local', 1, 'ExportTest/img2.jpg', 'img2.jpg', ?, '.jpg', 'image', 600, 800, 1000, 100, 'ok')
        """,
        (natural_key("img2.jpg"),),
    )
    assert cur2.lastrowid is not None
    m2 = int(cur2.lastrowid)

    # Create project with 2 slides
    proj = projects.create_project(conn, "Export Project", width=1920, height=1080)
    pid = int(proj["id"])
    sid1 = int(proj["slides"][0]["id"])
    projects.fill_slide(conn, pid, sid1, [m1, m2])

    proj2 = projects.add_slide(conn, pid, layout_preset="row-2")
    sid2 = int(proj2["slides"][1]["id"])
    projects.fill_slide(conn, pid, sid2, [m2, m1])

    return projects.get_project(conn, pid)


def test_suggest_export_formats(services: Services) -> None:
    # 1. Single slide, images only
    p1 = {"slides": [{"panels": [{"media": {"type": "image"}}]}]}
    s1 = exporter.suggest_export_formats(p1)
    assert s1["suggested"] == "image"
    assert "pdf" in s1["available"]

    # 2. Multi-slide, images only
    p2 = {
        "slides": [
            {"panels": [{"media": {"type": "image"}}]},
            {"panels": [{"media": {"type": "image"}}]},
        ]
    }
    s2 = exporter.suggest_export_formats(p2)
    assert s2["suggested"] == "pdf"
    assert "mp4" in s2["available"]

    # 3. Video present
    p3 = {"slides": [{"panels": [{"media": {"type": "image"}}, {"media": {"type": "video"}}]}]}
    s3 = exporter.suggest_export_formats(p3)
    assert s3["suggested"] == "mp4"
    assert "webm" in s3["available"]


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
    # PDF
    out_pdf = tmp_path / "deck.pdf"
    exporter.export_pdf(services, sample_project_with_media, out_pdf)
    assert out_pdf.exists()
    assert out_pdf.stat().st_size > 1000

    # ZIP
    out_zip = tmp_path / "slides.zip"
    exporter.export_zip(services, sample_project_with_media, out_zip, image_format="png")
    assert out_zip.exists()
    assert out_zip.stat().st_size > 100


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


def test_export_api_endpoints(
    state: AppState,
    library: Path,
    sample_project_with_media: dict[str, object],
) -> None:
    app = create_app(state.config, state)
    client = TestClient(app, base_url="http://127.0.0.1", cookies={"triptych_session": state.config.token})
    pid = int(sample_project_with_media["id"])  # type: ignore[call-overload]

    # 1. Get formats
    res = client.get(f"/api/projects/{pid}/export/formats")
    assert res.status_code == 200
    formats = res.json()
    assert formats["suggested"] == "pdf"

    # 2. Start export
    res = client.post(
        f"/api/projects/{pid}/export",
        json={"format": "png", "settings": {"slide_index": 0, "quality": 90}},
    )
    assert res.status_code == 200
    job = res.json()
    job_id = int(job["id"])

    # Wait for work queue to process
    state.services().work.drain()

    # 3. Check status
    res = client.get(f"/api/projects/exports/{job_id}")
    assert res.status_code == 200
    status_data = res.json()
    assert status_data["status"] == "completed"
    assert status_data["progress"] == 1.0
    assert status_data["output_path"] is not None

    # 4. Download
    res = client.get(f"/api/projects/exports/{job_id}/download")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert len(res.content) > 500

    # 5. Cancel endpoint
    res = client.delete(f"/api/projects/exports/{job_id}")
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"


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
