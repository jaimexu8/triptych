from __future__ import annotations

import io
import json
import logging
import os
import shutil
import subprocess
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from triptych.catalog.db import Connection
from triptych.contained import open_contained_fd
from triptych.library import projects
from triptych.media import imaging
from triptych.session import Services

log = logging.getLogger(__name__)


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


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise ExportError("ffmpeg is not installed")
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


def read_media_bytes(services: Services, media_id: int) -> bytes:
    row = services.catalog.conn().execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"Media {media_id} not found")

    if row["source"] == "drive":
        if row["blob_id"] is not None and services.blobs is not None:
            return services.blobs.get(str(row["blob_id"]))
        if services.drive_reader is not None:
            pieces = services.drive_reader.read(str(row["drive_file_id"]), 0, int(row["size_bytes"]))
            return b"".join(pieces)
        raise RuntimeError("Drive reader not available")

    root_obj = services.roots.get(int(row["local_folder_id"]))
    if root_obj is None:
        raise FileNotFoundError("Local root not available")
    opened = open_contained_fd(root_obj, str(row["rel_path"]))
    try:
        with os.fdopen(opened.fd, "rb", closefd=False) as f:
            return f.read()
    finally:
        os.close(opened.fd)


def extract_video_frame(video_bytes: bytes, time_s: float = 0.0) -> bytes | None:
    cmd = [
        ffmpeg_bin(),
        "-v",
        "error",
        "-nostdin",
        "-ss",
        f"{time_s:.3f}",
        "-i",
        "pipe:0",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-c:v",
        "png",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, input=video_bytes, capture_output=True, timeout=30, check=False)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except (subprocess.TimeoutExpired, OSError, ExportError):
        pass
    return None


def fit_image_to_panel(
    img: Image.Image,
    target_w: int,
    target_h: int,
    *,
    fit: str = "cover",
    focal_x: float = 0.5,
    focal_y: float = 0.5,
) -> Image.Image:
    iw, ih = img.size
    if iw <= 0 or ih <= 0:
        return Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))

    if fit == "contain":
        scale = min(target_w / iw, target_h / ih)
        sw = max(1, round(iw * scale))
        sh = max(1, round(ih * scale))
        resized = img.resize((sw, sh), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]
        panel_img = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        ox = round((target_w - sw) / 2.0)
        oy = round((target_h - sh) / 2.0)
        panel_img.paste(resized, (ox, oy))
        return panel_img

    scale = max(target_w / iw, target_h / ih)
    sw = max(target_w, round(iw * scale))
    sh = max(target_h, round(ih * scale))
    resized = img.resize((sw, sh), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]

    cx = sw * focal_x
    cy = sh * focal_y
    left = round(cx - target_w / 2.0)
    top = round(cy - target_h / 2.0)
    left = max(0, min(left, sw - target_w))
    top = max(0, min(top, sh - target_h))
    return resized.crop((left, top, left + target_w, top + target_h))


def render_slide_image(
    services: Services,
    project: dict[str, Any],
    slide: dict[str, Any],
    scale: float = 1.0,
) -> Image.Image:
    imaging.register_openers()
    canvas_w = max(1, round(int(project["width"]) * scale))
    canvas_h = max(1, round(int(project["height"]) * scale))
    gap = max(0, round(int(project["gap"]) * scale))
    margin = max(0, round(int(project["margin"]) * scale))
    bg_color = str(project.get("bg_color", "#000000"))
    default_fit = str(project.get("default_fit", "cover"))

    bg_rgb = parse_hex_color(bg_color)
    slide_img = Image.new("RGB", (canvas_w, canvas_h), bg_rgb)

    for pa in slide.get("panels", []):
        geom = pa.get("geometry", {})
        rect = compute_panel_rect(canvas_w, canvas_h, gap, margin, geom)
        mid = pa.get("media_id")
        fit = pa.get("fit") or default_fit
        focal_x = float(pa.get("focal_x", 0.5))
        focal_y = float(pa.get("focal_y", 0.5))

        if mid is None or pa.get("source_deleted"):
            continue

        try:
            raw_bytes = read_media_bytes(services, int(mid))
        except (FileNotFoundError, RuntimeError, OSError):
            continue

        if not raw_bytes:
            continue

        med = pa.get("media")
        is_video = med and med.get("type") == "video"
        if is_video:
            in_pt = float(pa.get("in_point") or 0.0)
            frame_bytes = extract_video_frame(raw_bytes, in_pt)
            if frame_bytes:
                try:
                    with Image.open(io.BytesIO(frame_bytes)) as pil_img:
                        oriented_img = ImageOps.exif_transpose(pil_img)
                        panel_img = fit_image_to_panel(
                            oriented_img, rect.width, rect.height, fit=fit, focal_x=focal_x, focal_y=focal_y
                        )
                        slide_img.paste(panel_img, (rect.left, rect.top))
                except (OSError, SyntaxError, ValueError):
                    pass
        else:
            try:
                with Image.open(io.BytesIO(raw_bytes)) as pil_img:
                    oriented_img = ImageOps.exif_transpose(pil_img)
                    panel_img = fit_image_to_panel(
                        oriented_img, rect.width, rect.height, fit=fit, focal_x=focal_x, focal_y=focal_y
                    )
                    slide_img.paste(panel_img, (rect.left, rect.top))
            except (OSError, SyntaxError, ValueError):
                pass

    return slide_img


def export_single_image(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    slide_index: int = 0,
    image_format: str = "png",
    quality: int = 90,
    scale: float = 1.0,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")
    idx = max(0, min(slide_index, len(slides) - 1))
    slide = slides[idx]

    img = render_slide_image(services, project, slide, scale=scale)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fmt = image_format.upper()
    if fmt in ("JPG", "JPEG"):
        img.save(out_path, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(out_path, format="PNG", optimize=True)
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
    for i, s in enumerate(slides):
        img = render_slide_image(services, project, s, scale=scale)
        # Ensure RGB mode for PDF export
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

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i, s in enumerate(slides):
            img = render_slide_image(services, project, s, scale=scale)
            buf = io.BytesIO()
            if ext == "jpg":
                img.save(buf, format="JPEG", quality=quality, optimize=True)
            else:
                img.save(buf, format="PNG", optimize=True)
            zf.writestr(f"slide_{i + 1:02d}.{ext}", buf.getvalue())
            if progress_cb:
                progress_cb((i + 1) / total)

    return out_path


def export_video_slideshow(
    services: Services,
    project: dict[str, Any],
    out_path: Path,
    *,
    video_format: str = "mp4",
    resolution: str = "1080p",
    fps: int = 30,
    quality: str = "high",
    crossfade: bool = False,
    progress_cb: Callable[[float], None] | None = None,
) -> Path:
    slides = project.get("slides", [])
    if not slides:
        raise ExportError("Project has no slides to export")

    # Determine canvas dimensions based on resolution
    orig_w = int(project["width"])
    orig_h = int(project["height"])
    aspect = orig_w / orig_h if orig_h > 0 else 16.0 / 9.0

    if resolution == "4k":
        target_h = 2160
    elif resolution == "720p":
        target_h = 720
    elif resolution == "1080p":
        target_h = 1080
    else:  # "canvas"
        target_h = orig_h

    target_w = round(target_h * aspect)
    # Ensure even dimensions for ffmpeg encoders
    target_w = target_w if target_w % 2 == 0 else target_w + 1
    target_h = target_h if target_h % 2 == 0 else target_h + 1
    scale = target_h / orig_h if orig_h > 0 else 1.0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = out_path.parent / f"tmp_render_{int(time.time() * 1000)}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    try:
        slide_clips: list[Path] = []
        total_slides = len(slides)

        for i, s in enumerate(slides):
            slide_img = render_slide_image(services, project, s, scale=scale)
            img_path = temp_dir / f"slide_{i:03d}.png"
            slide_img.save(img_path, format="PNG")

            duration = float(s.get("effective_duration") or project.get("default_image_duration") or 5.0)
            duration = max(0.5, duration)

            clip_path = temp_dir / f"clip_{i:03d}.mp4"
            cmd = [
                ffmpeg_bin(),
                "-y",
                "-v",
                "error",
                "-nostdin",
                "-loop",
                "1",
                "-t",
                f"{duration:.3f}",
                "-i",
                str(img_path),
                "-f",
                "lavfi",
                "-t",
                f"{duration:.3f}",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20" if quality == "high" else "26",
                "-pix_fmt",
                "yuv420p",
                "-r",
                str(fps),
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-shortest",
                str(clip_path),
            ]
            subprocess.run(cmd, check=True, timeout=120)
            slide_clips.append(clip_path)

            if progress_cb:
                progress_cb(((i + 1) / total_slides) * 0.8)

        # Concatenate slide clips
        concat_list_file = temp_dir / "concat_list.txt"
        with concat_list_file.open("w", encoding="utf-8") as f:
            for cp in slide_clips:
                f.write(f"file '{cp.resolve()}'\n")

        vcodec = "libx264" if video_format == "mp4" else "libvpx-vp9"
        acodec = "aac" if video_format == "mp4" else "libopus"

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
            "-c:v",
            vcodec,
            "-preset",
            "veryfast" if video_format == "mp4" else "default",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            acodec,
            "-b:a",
            "128k",
            str(out_path),
        ]
        if video_format != "mp4":
            # WebM specific flags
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
                "-c:v",
                "libvpx",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "libvorbis",
                str(out_path),
            ]
        subprocess.run(concat_cmd, check=True, timeout=180)

        if progress_cb:
            progress_cb(1.0)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    return out_path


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
            project_id, format, settings_json, status, progress, created_at, updated_at
        ) VALUES (?, ?, ?, 'pending', 0.0, ?, ?)
        """,
        (project_id, export_format, settings_json, now, now),
    )
    if cur.lastrowid is None:
        raise ExportError("Failed to create export job")
    return get_export_job(conn, int(cur.lastrowid))


def get_export_job(conn: Connection, job_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT id, project_id, format, settings_json, status, progress, output_path, error, created_at, updated_at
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
        "progress": float(row["progress"]),
        "output_path": str(row["output_path"]) if row["output_path"] else None,
        "error": str(row["error"]) if row["error"] else None,
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def update_export_job(
    conn: Connection,
    job_id: int,
    *,
    status: str | None = None,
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
    update_export_job(conn, job_id, status="cancelled")
    return get_export_job(conn, job_id)


def run_export_job(services: Services, job_id: int, exports_dir: Path) -> None:
    conn = services.catalog.conn()
    job = get_export_job(conn, job_id)
    if job["status"] == "cancelled":
        return

    update_export_job(conn, job_id, status="running", progress=0.05)
    pid = int(job["project_id"])
    project = projects.get_project(conn, pid)
    fmt = str(job["format"]).lower()
    settings = job.get("settings", {})

    exports_dir.mkdir(parents=True, exist_ok=True)
    filename_base = f"project_{pid}_{int(time.time())}"

    def progress_cb(val: float) -> None:
        cur = conn.execute("SELECT status FROM export_job WHERE id = ?", (job_id,)).fetchone()
        if cur and cur["status"] == "cancelled":
            raise ExportCancelledError("Export cancelled by user")
        update_export_job(conn, job_id, progress=min(0.99, max(0.05, val)))

    try:
        if fmt in ("png", "jpg", "jpeg", "image"):
            ext = "jpg" if fmt in ("jpg", "jpeg") else "png"
            out_file = exports_dir / f"{filename_base}.{ext}"
            export_single_image(
                services,
                project,
                out_file,
                slide_index=int(settings.get("slide_index", 0)),
                image_format=ext,
                quality=int(settings.get("quality", 90)),
                scale=float(settings.get("scale", 1.0)),
            )
        elif fmt == "pdf":
            out_file = exports_dir / f"{filename_base}.pdf"
            export_pdf(
                services,
                project,
                out_file,
                quality=int(settings.get("quality", 90)),
                scale=float(settings.get("scale", 1.0)),
                progress_cb=progress_cb,
            )
        elif fmt in ("zip_images", "zip_posters", "zip"):
            out_file = exports_dir / f"{filename_base}.zip"
            export_zip(
                services,
                project,
                out_file,
                image_format=str(settings.get("image_format", "png")),
                quality=int(settings.get("quality", 90)),
                scale=float(settings.get("scale", 1.0)),
                progress_cb=progress_cb,
            )
        elif fmt in ("mp4", "webm"):
            ext = "webm" if fmt == "webm" else "mp4"
            out_file = exports_dir / f"{filename_base}.{ext}"
            export_video_slideshow(
                services,
                project,
                out_file,
                video_format=fmt,
                resolution=str(settings.get("resolution", "1080p")),
                fps=int(settings.get("fps", 30)),
                quality=str(settings.get("quality", "high")),
                crossfade=bool(settings.get("crossfade", False)),
                progress_cb=progress_cb,
            )
        else:
            raise ExportError(f"Unsupported export format: {fmt}")

        cur = conn.execute("SELECT status FROM export_job WHERE id = ?", (job_id,)).fetchone()
        if cur and cur["status"] == "cancelled":
            return
        update_export_job(conn, job_id, status="completed", progress=1.0, output_path=str(out_file))
    except ExportCancelledError:
        update_export_job(conn, job_id, status="cancelled")
    except Exception as exc:
        log.exception("Export job %d failed", job_id)
        update_export_job(conn, job_id, status="failed", error=str(exc))
