from __future__ import annotations

import shutil
from collections.abc import Generator
from pathlib import Path

import pytest

from triptych.config import Config
from triptych.devtools import fixtures
from triptych.session import AppState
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
    app_state.setup(PASSPHRASE)
    return app_state.add_source(str(library), PASSPHRASE)


def index_all(app_state: AppState) -> None:
    services = app_state.services()
    services.indexer.run_until_idle()
    services.work.drain()
