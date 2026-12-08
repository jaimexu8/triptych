from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from triptych.catalog.db import Connection
from triptych.config import Config, OutsideMountError, normalize_host_path
from triptych.vault import write_private

MOVE_KEY = "blob_move_from"
DEFAULT_SOURCE = "default"


class BlobDirError(Exception):
    pass


class BlobDirBusyError(BlobDirError):
    pass


def _volume_usage(path: Path) -> tuple[int, int] | None:
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return None
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
    except OSError:
        return None
    return usage.free, usage.total


def blob_volume(config: Config) -> tuple[int, int] | None:
    usage = _volume_usage(config.blobs_dir)
    if config.blob_backing is None or usage is None:
        return usage
    backing = _volume_usage(config.blob_backing)
    if backing is None:
        return usage
    return min(usage[0], backing[0]), backing[1]


def stored_blobs(conn: Connection) -> tuple[int, int]:
    row = conn.execute(
        "SELECT count(*) AS n, COALESCE(sum(size_bytes), 0) AS bytes FROM media WHERE blob_id IS NOT NULL"
    ).fetchone()
    return int(row["n"]), int(row["bytes"])


def describe(config: Config, conn: Connection) -> dict[str, Any]:
    count, size = stored_blobs(conn)
    usage = blob_volume(config)
    return {
        "path": config.blob_dir_host,
        "default": config.blob_dir_host is None,
        "suggestion": config.blob_dir_suggestion,
        "drive_label": config.blob_backing_label,
        "free_bytes": usage[0] if usage else None,
        "total_bytes": usage[1] if usage else None,
        "stored_files": count,
        "stored_bytes": size,
        "can_change": config.launcher and pending_move(config) is None,
        "pending_move": pending_move(config),
        "mount_roots": config.mount_roots,
    }


def _conf_lines(config: Config) -> list[str]:
    if not config.launcher_conf.is_file():
        return []
    return [line for line in config.launcher_conf.read_text("utf-8").splitlines() if line.strip()]


def pending_move(config: Config) -> str | None:
    for line in _conf_lines(config):
        if line.startswith(f"{MOVE_KEY}="):
            return line.removeprefix(f"{MOVE_KEY}=")
    return None


def _holds_blobs(config: Config) -> bool:
    root = config.blobs_dir
    return root.is_dir() and any(p.is_file() for shard in root.iterdir() if shard.is_dir() for p in shard.iterdir())


def _used_bytes(root: Path) -> int:
    return sum(p.stat().st_size for shard in root.iterdir() if shard.is_dir() for p in shard.iterdir() if p.is_file())


def _check_room(config: Config, chosen: str | None) -> None:
    if chosen is None or not config.blobs_dir.is_dir():
        return
    try:
        target = config.container_path(chosen)
    except OutsideMountError:
        return
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        same_volume = probe.stat().st_dev == config.blobs_dir.stat().st_dev
        free = shutil.disk_usage(probe).free
    except OSError:
        return
    needed = _used_bytes(config.blobs_dir)
    if not same_volume and needed > free:
        raise BlobDirError(
            f"That drive has {_gb(free)} free, but the local copies take {_gb(needed)}. Free up space there first."
        )


def _gb(count: int) -> str:
    return f"{count / 1e9:.1f} GB"


def choose(config: Config, conn: Connection, raw: str | None, sources: list[str]) -> str | None:
    if not config.launcher:
        raise BlobDirError("Start Triptych with ./triptych to change the blob directory.")
    if pending_move(config) is not None:
        raise BlobDirBusyError("A move of the blob directory is already waiting for a restart.")
    chosen: str | None = None
    if raw is not None and raw.strip():
        try:
            chosen = normalize_host_path(raw)
        except ValueError as exc:
            raise BlobDirError(str(exc)) from exc
        if ";" in chosen or "=" in chosen:
            raise BlobDirError("The blob directory can't contain ';' or '='.")
        if not any(PurePosixPath(chosen).is_relative_to(root) for root in config.mount_roots):
            roots = ", ".join(config.mount_roots)
            raise BlobDirError(
                f"That folder is outside the folders Triptych can see ({roots}). "
                "Add a parent with ./triptych mount-root add <path> first."
            )
        for source in sources:
            if PurePosixPath(chosen).is_relative_to(source) or PurePosixPath(source).is_relative_to(chosen):
                raise BlobDirError(f"That folder overlaps the local folder {source}.")
    if chosen == config.blob_dir_host:
        return chosen
    lines = [
        line
        for line in _conf_lines(config)
        if not line.startswith("blob_dir=") and not line.startswith(f"{MOVE_KEY}=")
    ]
    if chosen is not None:
        lines.append(f"blob_dir={chosen}")
    moving = stored_blobs(conn)[0] > 0 or _holds_blobs(config)
    if moving:
        _check_room(config, chosen)
        lines.append(f"{MOVE_KEY}={config.blob_dir_host or DEFAULT_SOURCE}")
    write_private(config.launcher_conf, ("\n".join(lines) + "\n").encode())
    config.restart_flag.touch()
    return chosen
