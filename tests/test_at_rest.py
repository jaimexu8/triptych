from __future__ import annotations

from pathlib import Path

import pytest

from conftest import PASSPHRASE, index_all, open_library
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.library.folder_store import STORE_DIR
from triptych.media.formats import IMAGE_EXTS, VIDEO_EXTS
from triptych.session import AppState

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


def test_nothing_readable_at_rest(state: AppState, config: Config, library: Path, tmp_path: Path) -> None:
    second = tmp_path / "second-source"
    second.mkdir()
    fixtures.write_image(second / "harbour_view.jpg", fixtures.ImageSpec("harbour_view.jpg", (640, 480)), 2)
    open_library(state, library)
    state.add_source(str(second), PASSPHRASE)
    index_all(state)
    conn = state.services().catalog.conn()
    assert conn.execute("SELECT count(*) FROM asset WHERE kind = 'thumb'").fetchone()[0] > 0
    state.update_settings({"sort_field": "taken"})
    state.lock()

    names = {Path(spec.rel).stem.encode() for spec in fixtures.image_specs()} | {b"harbour_view"}
    names |= {part.encode() for spec in fixtures.image_specs() for part in Path(spec.rel).parts[:-1]}
    extensions = {f".{ext}".encode() for ext in IMAGE_EXTS | VIDEO_EXTS}
    source_paths = {str(library).encode(), str(second).encode(), b"second-source"}
    scanned = _files(config.data_dir) + _files(library / STORE_DIR) + _files(second / STORE_DIR)
    assert any(p.parent.parent.name == "thumbs" for p in scanned)
    assert not config.legacy_sources_file.exists()
    assert _leaks(scanned, names | extensions | source_paths, config.thumbs_dir) == []


def test_legacy_sources_list_is_imported_then_deleted(state: AppState, config: Config, library: Path) -> None:
    config.data_dir.mkdir(parents=True)
    config.legacy_sources_file.write_text(f"{library}\n# comment\nrelative/ignored\n")
    state.setup(PASSPHRASE)
    assert not config.legacy_sources_file.exists()
    rows = state.services().catalog.conn().execute("SELECT host_path FROM local_folder").fetchall()
    assert [r["host_path"] for r in rows] == [str(library)]
    state.lock()
    state.unlock(PASSPHRASE)
    assert len(state.services().roots) == 1


def test_unremovable_legacy_sources_list_does_not_block_startup(
    state: AppState, config: Config, library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config.data_dir.mkdir(parents=True)
    config.legacy_sources_file.write_text(f"{library}\n")

    real_unlink = Path.unlink

    def refuse(self: Path, missing_ok: bool = False) -> None:
        if self.name == "sources.list":
            raise PermissionError("read-only")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse)
    state.setup(PASSPHRASE)
    assert len(state.services().roots) == 1
    assert config.legacy_sources_file.exists()
