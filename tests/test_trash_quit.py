from __future__ import annotations

import stat
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import FAST_KDF, PASSPHRASE, index_all, open_library
from triptych.api.app import create_app
from triptych.config import Config
from triptych.devtools import fixtures
from triptych.library import actions
from triptych.library.folder_store import STORE_DIR, TRASH_DIR
from triptych.session import AppState


def _make_folder(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    fixtures.write_image(root / "alpha.jpg", fixtures.ImageSpec("alpha.jpg", (64, 48)), 0)
    fixtures.write_image(root / "beta.jpg", fixtures.ImageSpec("beta.jpg", (64, 48)), 1)
    return root


def test_local_trash_summary_lock_preserves_and_direct_quit_empties(config: Config, tmp_path: Path) -> None:
    folder = _make_folder(tmp_path / "photos")
    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    app = create_app(config, st)
    client = TestClient(app, cookies={"triptych_session": config.token})

    assert client.get("/api/trash/local").json() == {"count": 0, "bytes": 0, "host_trash": False}

    conn = st.services().catalog.conn()
    alpha_id = int(conn.execute("SELECT id FROM media WHERE name = 'alpha.jpg'").fetchone()["id"])
    assert client.post("/api/actions/trash", json={"media_ids": [alpha_id]}).status_code == 200

    summary = client.get("/api/trash/local").json()
    assert summary["count"] == 1
    assert summary["bytes"] > 0
    assert summary["host_trash"] is False

    trash_dir = folder / STORE_DIR / TRASH_DIR
    assert len(list(trash_dir.iterdir())) == 1

    # Locking (e.g. auto-lock) preserves local trash and undo history.
    assert client.post("/api/lock").status_code == 204
    assert len(list(trash_dir.iterdir())) == 1
    st.unlock(PASSPHRASE)
    assert client.get("/api/trash/local").json()["count"] == 1

    # Quitting with empty_trash=True closes the connection, empties .triptych/trash/, clears history, and triggers exit.
    exited: list[bool] = []
    app.state.request_exit = lambda: exited.append(True)
    quit_resp = client.post("/api/quit", json={"empty_trash": True})
    assert quit_resp.status_code == 204
    assert quit_resp.headers.get("connection") == "close"
    assert exited == [True]
    assert list(trash_dir.iterdir()) == []
    assert not config.quit_trash_file.exists()

    st.unlock(PASSPHRASE)
    assert actions.get_history(st.services().catalog.conn()) == []
    st.lock()


def test_quit_with_empty_trash_false_leaves_local_trash(config: Config, tmp_path: Path) -> None:
    folder = _make_folder(tmp_path / "photos")
    st = AppState(config, start_background=False)
    open_library(st, folder)
    index_all(st)
    app = create_app(config, st)
    client = TestClient(app, cookies={"triptych_session": config.token})

    alpha_id = int(
        st.services().catalog.conn().execute("SELECT id FROM media WHERE name = 'alpha.jpg'").fetchone()["id"]
    )
    client.post("/api/actions/trash", json={"media_ids": [alpha_id]})
    trash_dir = folder / STORE_DIR / TRASH_DIR
    assert len(list(trash_dir.iterdir())) == 1

    assert client.post("/api/quit", json={"empty_trash": False}).status_code == 204
    assert len(list(trash_dir.iterdir())) == 1


def test_quit_in_launcher_mode_writes_host_path_handoff(tmp_path: Path) -> None:
    container_mount = tmp_path / "container_mount"
    folder = _make_folder(container_mount / "albums")
    host_root = "/Users/example/Downloads"

    cfg = Config(
        data_dir=tmp_path / "data",
        token="tok",
        kdf=FAST_KDF,
        mounts=((host_root, str(container_mount)),),
        launcher_trash=True,
    )
    st = AppState(cfg, start_background=False)
    st.setup(PASSPHRASE)
    st.add_source(f"{host_root}/albums", PASSPHRASE)
    index_all(st)

    app = create_app(cfg, st)
    client = TestClient(app, cookies={"triptych_session": cfg.token})
    alpha_id = int(
        st.services().catalog.conn().execute("SELECT id FROM media WHERE name = 'alpha.jpg'").fetchone()["id"]
    )
    client.post("/api/actions/trash", json={"media_ids": [alpha_id]})

    summary = client.get("/api/trash/local").json()
    assert summary["count"] == 1
    assert summary["host_trash"] is True

    assert client.post("/api/quit").status_code == 204
    assert cfg.quit_trash_file.is_file()
    assert stat.S_IMODE(cfg.quit_trash_file.stat().st_mode) == 0o600
    entries = [p for p in cfg.quit_trash_file.read_bytes().split(b"\x00") if p]
    assert len(entries) == 1
    mapped = entries[0].decode("utf-8")
    assert mapped.startswith(f"{host_root}/albums/{STORE_DIR}/{TRASH_DIR}/")
    # File itself stays in .triptych/trash/ until host launcher moves it to OS trash.
    assert len(list((folder / STORE_DIR / TRASH_DIR).iterdir())) == 1
