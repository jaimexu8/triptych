from __future__ import annotations

import re
import shutil
from pathlib import Path

from triptych.catalog.migrations import latest_version

_VERSIONED = re.compile(r"^catalog\.v(\d{4})\.db$")


def catalog_path(data_dir: Path, versioned: bool) -> Path:
    if not versioned:
        return data_dir / "catalog.db"
    latest = latest_version()
    target = data_dir / f"catalog.v{latest:04d}.db"
    if target.exists():
        return target
    older = sorted(
        (int(m.group(1)), p)
        for p in data_dir.glob("catalog.v*.db")
        if (m := _VERSIONED.match(p.name)) and int(m.group(1)) < latest
    )
    if older:
        source = older[-1][1]
        shutil.copy2(source, target)
        for suffix in ("-wal", "-shm"):
            side = source.with_name(source.name + suffix)
            if side.exists():
                shutil.copy2(side, target.with_name(target.name + suffix))
    return target
