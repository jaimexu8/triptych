from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from triptych.media import imaging

FIXTURE_VERSION = "2"
MARKER = ".fixture-version"

PALETTE = [
    (230, 120, 80),
    (70, 150, 220),
    (120, 200, 140),
    (240, 200, 90),
    (180, 110, 200),
    (90, 200, 210),
    (220, 90, 130),
    (150, 150, 160),
    (250, 160, 60),
    (60, 110, 90),
]


@dataclass(frozen=True)
class ImageSpec:
    rel: str
    size: tuple[int, int]
    taken: str | None = None
    camera: tuple[str, str] | None = None


def image_specs() -> list[ImageSpec]:
    specs: list[ImageSpec] = []
    shapes = [(1600, 1067), (1067, 1600), (1200, 1200), (1920, 1080), (900, 1600), (2000, 800)]
    for i in range(1, 13):
        specs.append(
            ImageSpec(
                f"Trips/2023/beach_{i}.jpg",
                shapes[i % len(shapes)],
                taken=f"2023:07:{i:02d} 1{i % 10}:30:00",
                camera=("SONY", "ILCE-7M3") if i % 2 else ("Apple", "iPhone 13"),
            )
        )
    for n in (1, 2, 10, 11, 20):
        specs.append(ImageSpec(f"Trips/2024/img{n}.jpg", shapes[n % len(shapes)], taken=f"2024:03:{n:02d} 09:00:00"))
    specs += [
        ImageSpec("Paris/eiffel.png", (1080, 1920)),
        ImageSpec("Paris/louvre.webp", (1600, 900)),
        ImageSpec("Paris/cafe.gif", (480, 320)),
        ImageSpec("Paris/night.heic", (1512, 2016)),
        ImageSpec("Family/Alice/birthday.jpg", (1600, 1200), taken="2021:05:04 18:00:00"),
        ImageSpec("Family/Alice/garden.jpg", (1200, 1600)),
        ImageSpec("Family/Bob/graduation.png", (1400, 1000)),
        ImageSpec("Family/Bob/hike.jpg", (2400, 1000)),
        ImageSpec("wide_panorama.jpg", (3000, 700)),
        ImageSpec("square.png", (800, 800)),
    ]
    return specs


def _draw(spec: ImageSpec, index: int) -> Image.Image:
    w, h = spec.size
    base = PALETTE[index % len(PALETTE)]
    img = Image.new("RGB", (w, h), base)
    draw = ImageDraw.Draw(img)
    for band in range(0, h, max(1, h // 24)):
        shade = tuple(max(0, min(255, c - band * 90 // h)) for c in base)
        draw.rectangle((0, band, w, band + h // 24), fill=(shade[0], shade[1], shade[2]))
    accent = PALETTE[(index + 3) % len(PALETTE)]
    r = min(w, h) // 4
    cx, cy = w // 2 + (index * 37) % (w // 4), h // 2 - (index * 53) % (h // 4)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=accent)
    draw.rectangle((w // 10, h - h // 5, w // 10 + w // 3, h - h // 10), fill=(20, 18, 30))
    label = Path(spec.rel).stem
    draw.text((w // 10 + 12, h - h // 5 + 8), label, fill=(240, 240, 240), font_size=max(16, h // 18))
    return img


def _exif(spec: ImageSpec) -> Image.Exif:
    exif = Image.Exif()
    if spec.camera:
        exif[0x010F], exif[0x0110] = spec.camera
    if spec.taken:
        exif.get_ifd(0x8769)[0x9003] = spec.taken
    return exif


def write_image(path: Path, spec: ImageSpec, index: int) -> None:
    imaging.register_openers()
    path.parent.mkdir(parents=True, exist_ok=True)
    img = _draw(spec, index)
    ext = path.suffix.lower()
    if ext == ".gif":
        frames = [img.rotate(angle) for angle in (0, 8, 16, 8)]
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=200, loop=0)
    elif ext == ".heic":
        img.save(path, format="HEIF", quality=70)
    elif ext == ".webp":
        img.save(path, format="WEBP", quality=80)
    elif ext == ".png":
        img.save(path, format="PNG")
    else:
        img.save(path, format="JPEG", quality=85, exif=_exif(spec))


VIDEOS: list[tuple[str, int, list[str]]] = [
    ("sunset.mp4", 30, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]),
    ("Trips/2024/long_walk.mp4", 200, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]),
    ("Trips/2023/wave.mov", 6, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]),
    ("Paris/street.webm", 12, ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "300k"]),
    ("Family/old_tape.avi", 12, ["-c:v", "mpeg4", "-q:v", "6"]),
    ("Family/concert.mkv", 15, ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]),
]


def write_video(path: Path, seconds: int, codec: list[str], index: int) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is required for video fixtures")
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f"testsrc2=size=480x270:rate=15,hue=h={index * 50}"
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", source, "-t", str(seconds), *codec, str(path)]
    subprocess.run(cmd, check=True, timeout=300)


def write_zip(path: Path, photo: str = "photo_001.jpg") -> None:
    buf = io.BytesIO()
    _draw(ImageSpec("inside.jpg", (640, 480)), 4).save(buf, format="JPEG")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"inside/{photo}", buf.getvalue())
        zf.writestr("inside/readme.txt", "zip fixture")


def build(root: Path, videos: bool = True) -> Path:
    marker = root / MARKER
    want = f"{FIXTURE_VERSION}:{'videos' if videos else 'images'}"
    if marker.is_file() and marker.read_text().strip() == want:
        return root
    root.mkdir(parents=True, exist_ok=True)
    for index, spec in enumerate(image_specs()):
        write_image(root / spec.rel, spec, index)
    (root / "broken.jpg").write_bytes(b"\xff\xd8\xff\xe0 this is not really a jpeg")
    (root / "notes.txt").write_text("not media")
    write_zip(root / "Trips/2019.zip")
    write_zip(root / "Trips/2018.zip", photo="photo_2018.jpg")
    if videos:
        for index, (rel, seconds, codec) in enumerate(VIDEOS):
            write_video(root / rel, seconds, codec, index)
    marker.write_text(want)
    return root


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Triptych fixture library")
    parser.add_argument("root", type=Path)
    parser.add_argument("--no-videos", action="store_true")
    args = parser.parse_args()
    build(args.root, videos=not args.no_videos)


if __name__ == "__main__":
    main()
