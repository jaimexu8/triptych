from __future__ import annotations

from pathlib import Path

from triptych.vault import write_private


def read_sources(path: Path) -> list[str]:
    if not path.is_file():
        return []
    seen: list[str] = []
    for line in path.read_text("utf-8").splitlines():
        entry = line.strip()
        if entry and not entry.startswith("#") and entry not in seen:
            seen.append(entry)
    return seen


def write_sources(path: Path, entries: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, "".join(f"{e}\n" for e in entries).encode("utf-8"))


def normalize(host_path: str) -> str:
    cleaned = host_path.strip()
    if not cleaned.startswith("/"):
        raise ValueError("local folders must be absolute paths")
    return cleaned.rstrip("/") or "/"
