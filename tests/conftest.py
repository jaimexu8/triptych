from __future__ import annotations

import itertools
import shutil
from collections.abc import Generator
from pathlib import Path, PurePosixPath

import pytest

from triptych.catalog.db import Connection, natural_key
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.drive.fake import FakeDrive
from triptych.session import AppState, Services
from triptych.vault import KdfParams

FAST_KDF = KdfParams(time_cost=1, memory_kib=8, parallelism=1)
PASSPHRASE = "correct horse battery"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(scope="session")
def image_library_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return fixtures.build(tmp_path_factory.mktemp("template") / "library", videos=False)


@pytest.fixture
def library(tmp_path: Path, image_library_template: Path) -> Path:
    dest = tmp_path / "library"
    shutil.copytree(image_library_template, dest)
    return dest


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(data_dir=tmp_path / "data", token="test-token", kdf=FAST_KDF)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def state(config: Config, clock: FakeClock) -> Generator[AppState]:
    app_state = AppState(config, clock=clock, start_background=False)
    yield app_state
    app_state.lock()


def open_library(app_state: AppState, library: Path) -> int:
    if not app_state.has_drive:
        fake = FakeDrive()
        fake.seed(library)
        app_state.set_drive(fake)
    if app_state.state == "setup":
        app_state.setup(PASSPHRASE)
    elif app_state.state == "locked":
        app_state.unlock(PASSPHRASE)
    services = app_state.services()
    assert services.drive_sync is not None
    services.drive_sync.run_once()
    row = (
        services.catalog.conn()
        .execute("SELECT id FROM folder WHERE source = 'drive' AND parent_id IS NULL LIMIT 1")
        .fetchone()
    )
    assert row is not None
    return int(row["id"])


def index_all(app_state: AppState) -> None:
    services = app_state.services()
    if services.drive_outbox is not None:
        services.drive_outbox.flush()
    if services.drive_sync is not None:
        services.drive_sync.run_once()
    services.work.drain()


@pytest.fixture
def services(state: AppState, library: Path) -> Services:
    open_library(state, library)
    return state.services()


_made = itertools.count(1)


def make_media(conn: Connection, **cols: object) -> int:
    n = next(_made)
    name = str(cols.get("name", f"media_{n}.jpg"))
    row: dict[str, object] = {
        "source": "drive",
        "drive_file_id": f"made-drive-{n}",
        "rel_path": f"made/{n}/{name}",
        "name": name,
        "name_key": natural_key(name),
        "ext": PurePosixPath(name).suffix.lstrip(".") or "jpg",
        "type": "image",
        "size_bytes": 1000,
        "mtime": 100,
        "status": "ok",
        **cols,
    }
    cur = conn.execute(
        f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values())
    )
    assert cur.lastrowid is not None
    return int(cur.lastrowid)
