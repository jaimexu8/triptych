from __future__ import annotations

from pathlib import Path

from conftest import index_all, open_library
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.session import AppState

MIN_NEEDLE = 8
PLANTED_EXTS = ("jpg", "jpeg", "png", "webp", "gif", "heic")
HEADERS_AT_START = [b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF", b"\x1aE\xdf\xa3", b"SQLite format 3", b"ftypheic"]


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def _leaks(paths: list[Path], needles: set[bytes], thumbs_dir: Path) -> list[str]:
    hits: list[str] = []
    for path in paths:
        data = path.read_bytes()
        hits += [f"{path.name}: header {h!r}" for h in HEADERS_AT_START if data.startswith(h)]
        if data[4:8] == b"ftyp":
            hits.append(f"{path.name}: ftyp box")
        hits += [f"{path.name}: contains {n!r}" for n in needles if n in data]
        if path.is_relative_to(thumbs_dir) and (path.suffix or len(path.name) != 32):
            hits.append(f"{path.name}: blob name is not a bare random id")
    return hits


def test_nothing_readable_at_rest(state: AppState, config: Config, library: Path) -> None:
    planted_dir = library / "qx7sentinel_album"
    planted = [planted_dir / f"qx7sentinel_{ext}_photo.{ext}" for ext in PLANTED_EXTS]
    for i, path in enumerate(planted):
        fixtures.write_image(path, fixtures.ImageSpec(path.name, (320, 240)), i)
    open_library(state, library)
    index_all(state)
    conn = state.services().catalog.conn()
    for row in conn.execute("SELECT id FROM media WHERE status = 'ok' LIMIT 10").fetchall():
        state.services().assets.queue(int(row["id"]), "thumb")
    state.services().work.drain()
    assert conn.execute("SELECT count(*) FROM asset WHERE kind = 'thumb'").fetchone()[0] > 0
    indexed = {r["name"] for r in conn.execute("SELECT name FROM media WHERE name LIKE 'qx7sentinel%'")}
    assert indexed == {p.name for p in planted}
    state.update_settings({"sort_field": "taken"})
    state.lock()

    fixture_names = {Path(spec.rel).stem.encode() for spec in fixtures.image_specs()}
    fixture_names |= {part.encode() for spec in fixtures.image_specs() for part in Path(spec.rel).parts[:-1]}
    planted_names = {planted_dir.name.encode()}
    planted_names |= {n.encode() for p in planted for n in (p.name, p.stem)}
    needles = {n for n in fixture_names if len(n) >= MIN_NEEDLE} | planted_names
    assert all(len(n) >= MIN_NEEDLE for n in needles)
    scanned = _files(config.data_dir)
    assert any(p.parent.parent.name == "thumbs" for p in scanned)
    assert _leaks(scanned, needles, config.thumbs_dir) == []
