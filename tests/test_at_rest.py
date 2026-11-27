from __future__ import annotations

from pathlib import Path

from conftest import PASSPHRASE, index_all
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.library.folder_store import STORE_DIR
from triptych.media.formats import IMAGE_EXTS, VIDEO_EXTS
from triptych.session import AppState

HEADERS_AT_START = [
    b"\xff\xd8\xff",
    b"\x89PNG",
    b"GIF8",
    b"RIFF",
    b"\x1aE\xdf\xa3",
    b"SQLite format 3",
    b"ftypheic",
]
ALLOWED_PLAIN = {"vault.json", "sources.list"}


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def test_nothing_readable_at_rest(state: AppState, config: Config, library: Path) -> None:
    state.setup(PASSPHRASE)
    index_all(state)
    conn = state.services().catalog.conn()
    assert conn.execute("SELECT count(*) FROM asset WHERE kind = 'thumb'").fetchone()[0] > 0
    state.update_settings({"sort_field": "taken"})
    state.lock()

    names = {Path(spec.rel).stem.encode() for spec in fixtures.image_specs()}
    names |= {part.encode() for spec in fixtures.image_specs() for part in Path(spec.rel).parts[:-1]}
    extensions = {f".{ext}".encode() for ext in IMAGE_EXTS | VIDEO_EXTS}
    scanned = _files(config.data_dir) + _files(library / STORE_DIR)
    assert any(p.parent.parent.name == "thumbs" for p in scanned)
    hits: list[str] = []
    for path in scanned:
        if path.name in ALLOWED_PLAIN:
            text = path.read_bytes()
            leaked = [n for n in names | extensions if n in text and n not in str(library).encode()]
            if leaked:
                hits.append(f"{path.name}: {leaked}")
            continue
        data = path.read_bytes()
        hits += [f"{path.name}: header {h!r}" for h in HEADERS_AT_START if data.startswith(h)]
        if data[4:8] == b"ftyp":
            hits.append(f"{path.name}: ftyp box")
        hits += [f"{path.name}: contains {n!r}" for n in names | extensions if n in data]
        if path.is_relative_to(config.thumbs_dir) and (path.suffix or len(path.name) != 32):
            hits.append(f"{path.name}: blob name is not a bare random id")
    assert hits == []
