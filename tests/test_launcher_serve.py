from __future__ import annotations

import re
import socket
import subprocess
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).resolve().parent.parent / "triptych"
ORIGIN = "https://triptych.example"
STUB_DOCKER = """#!/bin/sh
state="$STUB_STATE"
echo "$*" >>"$state/calls"
case "$1" in
  info) exit 0 ;;
  ps)
    for arg in "$@"; do
      case "$arg" in
        name=^triptych-serve\\$) [ -f "$state/serve-running" ] && echo abc123 ;;
      esac
    done
    exit 0 ;;
  image) [ -f "$state/image" ]; exit $? ;;
  images) exit 0 ;;
  stop) rm -f "$state/serve-running"; exit 0 ;;
  logs) exit 0 ;;
  exec) cat "$state/setup-code" 2>/dev/null; exit 0 ;;
  compose)
    [ -n "$TRIPTYCH_MOUNTS" ] || { echo "TRIPTYCH_MOUNTS is missing" >&2; exit 1; }
    printf '%s' "$TRIPTYCH_SETUP_CODE" >"$state/setup-code"
    printf '%s' "$TRIPTYCH_PUBLIC_ORIGIN" >"$state/origin"
    printf '%s' "$TRIPTYCH_SERVE_PORT" >"$state/port"
    for file in $(echo "$*" | tr ' ' '\n' | grep '\\.yaml$'); do
      [ -f "$file" ] || { echo "missing compose file $file" >&2; exit 1; }
    done
    case " $* " in
      *" build "*) touch "$state/image" ;;
      *" up "*) touch "$state/serve-running" ;;
    esac
    exit 0 ;;
esac
echo "unexpected docker call: $*" >&2
exit 1
"""
STUB_CURL = """#!/bin/sh
printf 200
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    return home


@pytest.fixture
def stub_state(tmp_path: Path) -> Path:
    state = tmp_path / "stub"
    state.mkdir()
    return state


def run(home: Path, tmp_path: Path, stub_state: Path, *args: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in (("docker", STUB_DOCKER), ("curl", STUB_CURL)):
        stub = bin_dir / name
        stub.write_text(body)
        stub.chmod(0o755)
    env = {
        "HOME": str(home),
        "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin",
        "STUB_STATE": str(stub_state),
        "TRIPTYCH_SERVE_PORT": str(_free_port()),
    }
    return subprocess.run(
        [str(LAUNCHER), *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, check=False
    )


def _compose_calls(stub_state: Path) -> list[str]:
    return [line for line in (stub_state / "calls").read_text().splitlines() if line.startswith("compose")]


def test_serve_needs_an_address_the_first_time(home: Path, tmp_path: Path, stub_state: Path) -> None:
    result = run(home, tmp_path, stub_state, "serve")
    assert result.returncode == 1
    assert "--origin https://" in result.stderr


@pytest.mark.parametrize("origin", ["https://triptych.example/app", "ftp://triptych.example", "triptych.example"])
def test_serve_refuses_addresses_with_a_path_or_odd_scheme(
    home: Path, tmp_path: Path, stub_state: Path, origin: str
) -> None:
    result = run(home, tmp_path, stub_state, "serve", "--origin", origin)
    assert result.returncode == 1
    assert "no path" in result.stderr


def test_serve_starts_an_always_on_container_with_a_setup_code(home: Path, tmp_path: Path, stub_state: Path) -> None:
    result = run(home, tmp_path, stub_state, "serve", "--origin", f"{ORIGIN}/")

    assert result.returncode == 0, result.stderr
    code = (stub_state / "setup-code").read_text()
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)
    assert f"Setup code for the first device: {code}" in result.stdout
    assert (stub_state / "origin").read_text() == ORIGIN
    assert f"public_origin={ORIGIN}" in (home / "Triptych" / "launcher.conf").read_text()
    [build, up] = _compose_calls(stub_state)
    assert build.endswith("build app")
    assert "serve-mounts.yaml" not in build
    assert "compose.serve.yaml" in up
    assert "serve-mounts.yaml" in up
    assert "up -d --force-recreate --no-build app" in up
    mounts = (home / "Triptych" / "serve-mounts.yaml").read_text()
    assert f"'{home / 'Downloads'}:/host/0'" in mounts


def test_serve_remembers_the_address_and_skips_the_code_once_set_up(
    home: Path, tmp_path: Path, stub_state: Path
) -> None:
    assert run(home, tmp_path, stub_state, "serve", "--origin", ORIGIN).returncode == 0
    (home / "Triptych" / "vault.json").write_text("{}")

    again = run(home, tmp_path, stub_state, "serve")

    assert again.returncode == 0, again.stderr
    assert (stub_state / "setup-code").read_text() == ""
    assert "Setup code" not in again.stdout
    assert (stub_state / "origin").read_text() == ORIGIN
    assert "stop -t 20 triptych-serve" in (stub_state / "calls").read_text()


def test_setup_code_shows_the_running_servers_code(home: Path, tmp_path: Path, stub_state: Path) -> None:
    assert run(home, tmp_path, stub_state, "serve", "--origin", ORIGIN).returncode == 0
    shown = run(home, tmp_path, stub_state, "setup-code")
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.strip() == (stub_state / "setup-code").read_text()

    (home / "Triptych" / "vault.json").write_text("{}")
    done = run(home, tmp_path, stub_state, "setup-code")
    assert done.returncode == 1
    assert "already set up" in done.stderr


def test_the_foreground_app_refuses_to_share_data_with_the_server(home: Path, tmp_path: Path, stub_state: Path) -> None:
    assert run(home, tmp_path, stub_state, "serve", "--origin", ORIGIN).returncode == 0
    result = run(home, tmp_path, stub_state)
    assert result.returncode == 1
    assert "already running as a server" in result.stderr


def test_adding_a_mount_root_recreates_the_running_server(home: Path, tmp_path: Path, stub_state: Path) -> None:
    card = tmp_path / "card"
    card.mkdir()
    assert run(home, tmp_path, stub_state, "serve", "--origin", ORIGIN).returncode == 0

    added = run(home, tmp_path, stub_state, "mount-root", "add", str(card))

    assert added.returncode == 0, added.stderr
    calls = _compose_calls(stub_state)
    assert [call.split()[-1] for call in calls] == ["app", "app", "app"], calls
    assert f"'{card.resolve()}:/host/1'" in (home / "Triptych" / "serve-mounts.yaml").read_text()


def test_stop_serve_stops_the_server(home: Path, tmp_path: Path, stub_state: Path) -> None:
    assert run(home, tmp_path, stub_state, "serve", "--origin", ORIGIN).returncode == 0
    assert run(home, tmp_path, stub_state, "stop", "serve").returncode == 0
    assert not (stub_state / "serve-running").exists()
