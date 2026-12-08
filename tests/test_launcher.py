from __future__ import annotations

import contextlib
import os
import platform
import socket
import stat
import subprocess
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).resolve().parent.parent / "triptych"
STUB_DOCKER = """#!/bin/sh
case "$1" in
  info) exit 0 ;;
  ps) exit 0 ;;
  *) echo "unexpected docker call: $*" >&2; exit 1 ;;
esac
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    return home


def run(
    home: Path, tmp_path: Path, *args: str, env_extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(STUB_DOCKER)
    docker.chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin"}
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [str(LAUNCHER), *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, check=False
    )


def test_usage_lists_add_remove_and_mount_roots(home: Path, tmp_path: Path) -> None:
    out = run(home, tmp_path, "help").stdout
    for command in ("dev [--drive]", "mount-root list", "mount-root add", "mount-root remove"):
        assert command in out


def test_default_mount_roots(home: Path, tmp_path: Path) -> None:
    roots = run(home, tmp_path, "mount-root", "list").stdout.split()
    assert roots[0] == str(home / "Downloads")
    assert not (home / "Triptych").exists()


def test_mount_root_add_and_remove_write_a_private_conf(home: Path, tmp_path: Path) -> None:
    card = tmp_path / "card"
    card.mkdir()
    added = run(home, tmp_path, "mount-root", "add", str(card))
    assert added.returncode == 0, added.stderr
    data = home / "Triptych"
    conf = data / "launcher.conf"
    assert stat.S_IMODE(data.stat().st_mode) == 0o700
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    lines = conf.read_text().splitlines()
    assert lines[0] == f"mount_root={home / 'Downloads'}"
    assert lines[-1] == f"mount_root={card.resolve()}"
    assert not list(data.glob(".launcher.conf.*"))
    assert run(home, tmp_path, "mount-root", "add", str(card)).returncode == 1
    removed = run(home, tmp_path, "mount-root", "remove", str(card))
    assert removed.returncode == 0, removed.stderr
    assert str(card.resolve()) not in conf.read_text()


def test_mount_root_refuses_slash_and_keeps_one_root(home: Path, tmp_path: Path) -> None:
    assert "can't be /" in run(home, tmp_path, "mount-root", "add", "/").stderr
    conf = home / "Triptych" / "launcher.conf"
    conf.parent.mkdir(mode=0o700)
    conf.write_text(f"mount_root={home / 'Downloads'}\n")
    result = run(home, tmp_path, "mount-root", "remove", str(home / "Downloads"))
    assert result.returncode == 1
    assert "at least one" in result.stderr


def test_dev_flag_uses_the_worktree_dev_data(home: Path, tmp_path: Path) -> None:
    card = tmp_path / "card2"
    card.mkdir()
    assert run(home, tmp_path, "mount-root", "add", str(card), "--dev").returncode == 0
    confs = list((home / "Triptych-dev").glob("*/data/launcher.conf"))
    assert len(confs) == 1
    assert not (home / "Triptych").exists()


def test_dev_tr_ranges_survive_non_c_locale(home: Path, tmp_path: Path) -> None:
    card = tmp_path / "card-locale"
    card.mkdir()
    result = run(
        home,
        tmp_path,
        "mount-root",
        "add",
        str(card),
        "--dev",
        env_extra={"LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert "range-endpoints" not in result.stderr
    assert list((home / "Triptych-dev").glob("*/data/launcher.conf"))


def test_add_needs_a_running_instance_and_writes_nothing(home: Path, tmp_path: Path) -> None:
    folder = tmp_path / "Holiday Photos"
    folder.mkdir()
    result = run(home, tmp_path, "add", str(folder))
    assert result.returncode == 1
    assert "isn't running" in result.stderr
    written = [p for p in home.rglob("*") if p.is_file()]
    assert all(b"Holiday" not in p.read_bytes() for p in written)


def test_add_rejects_missing_folders(home: Path, tmp_path: Path) -> None:
    result = run(home, tmp_path, "add", str(tmp_path / "nope"))
    assert result.returncode == 1
    assert "no such folder" in result.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_launcher_is_executable() -> None:
    assert os.access(LAUNCHER, os.X_OK)


@pytest.mark.parametrize(
    "args",
    [
        ("mount-root", "--dev", "add", "{card}"),
        ("mount-root", "add", "--dev", "{card}"),
        ("mount-root", "add", "{card}", "--dev"),
    ],
)
def test_dev_flag_position_does_not_matter(home: Path, tmp_path: Path, args: tuple[str, ...]) -> None:
    card = tmp_path / "card3"
    card.mkdir()
    result = run(home, tmp_path, *(a.format(card=card) for a in args))
    assert result.returncode == 0, result.stderr
    confs = list((home / "Triptych-dev").glob("*/data/launcher.conf"))
    assert len(confs) == 1
    assert f"mount_root={card.resolve()}" in confs[0].read_text()
    assert not (home / "Triptych").exists()


def test_add_refuses_symlinked_folders(home: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    for path in (tmp_path / "link", tmp_path / "link" / "."):
        result = run(home, tmp_path, "add", "--dev", str(path))
        assert result.returncode == 1
        assert "symbolic link" in result.stderr
        assert str(real.resolve()) in result.stderr


@pytest.mark.skipif(platform.system() != "Darwin", reason="macOS /private/tmp check")
def test_mount_root_under_private_tmp_does_not_warn(home: Path, tmp_path: Path) -> None:
    scratch = Path("/private/tmp") / f"triptych-test-{os.getpid()}"
    scratch.mkdir()
    try:
        result = run(home, tmp_path, "mount-root", "add", str(scratch))
        assert result.returncode == 0
        assert "Docker Desktop file sharing has hung" not in result.stderr
    finally:
        scratch.rmdir()


def test_launcher_drain_trash_moves_valid_entries_and_removes_handoff(home: Path, tmp_path: Path) -> None:
    album = tmp_path / "My Album"
    trash_dir = album / ".triptych" / "trash"
    trash_dir.mkdir(parents=True)
    trashed = trash_dir / "1234_photo with spaces.jpg"
    trashed.write_bytes(b"img-bytes")
    untouched = tmp_path / "outside.jpg"
    untouched.write_bytes(b"keep-me")

    data_dir = home / "Triptych"
    data_dir.mkdir(mode=0o700)
    handoff = data_dir / ".quit-trash"
    handoff.write_bytes(f"{trashed}\x00{untouched}\x00".encode())

    os_trash = tmp_path / "os-trash"
    result = run(home, tmp_path, "_drain-trash", env_extra={"TRIPTYCH_TRASH_DIR": str(os_trash)})
    assert result.returncode == 0, result.stderr
    assert not handoff.exists()
    assert not trashed.exists()
    assert (os_trash / trashed.name).read_bytes() == b"img-bytes"
    # Safety check: paths outside .triptych/trash/ are never touched.
    assert untouched.read_bytes() == b"keep-me"


def test_normal_instance_moves_to_the_next_free_port_when_8010_is_taken(home: Path, tmp_path: Path) -> None:
    with contextlib.ExitStack() as held:
        for port in (8010, 8011):
            sock = held.enter_context(socket.socket())
            with contextlib.suppress(OSError):
                sock.bind(("127.0.0.1", port))
                sock.listen()

        result = run(home, tmp_path, "_pick-port")

        assert result.returncode == 0, result.stderr
        lines = result.stdout.splitlines()
        assert lines[0] == f"Port 8010 is in use; using {lines[-1]} instead."
        chosen = int(lines[-1])
        assert chosen >= 8012
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", chosen))


ON_WSL = Path("/proc/version").exists() and "microsoft" in Path("/proc/version").read_text().lower()


@pytest.mark.skipif(not ON_WSL, reason="WSL only")
def test_the_launcher_finds_the_windows_drive_behind_the_wsl_disk(home: Path, tmp_path: Path) -> None:
    local_app = tmp_path / "localappdata"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    base = r"C:\\Users\\me\\AppData\\Local\\wsl\\{x}"
    app = r"C:\\Users\\me\\AppData\\Local"
    (bin_dir / "powershell.exe").write_text(f"#!/bin/sh\nprintf '{base}\\r\\n{app}\\r\\n'\n")
    (bin_dir / "wslpath").write_text(f"#!/bin/sh\nprintf '%s' '{local_app}'\n")
    for name in ("powershell.exe", "wslpath"):
        (bin_dir / name).chmod(0o755)

    result = run(home, tmp_path, "_blob-backing")

    assert result.returncode == 0, result.stderr
    probe, label = result.stdout.splitlines()
    assert probe == f"{local_app}/Triptych/space-probe"
    assert label == "C:"
    assert Path(probe).is_dir()
