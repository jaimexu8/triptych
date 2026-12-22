from __future__ import annotations

import os
import re
import types
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from triptych.catalog.db import Connection, DatabaseError
from triptych.vault import FIXED_MTIME, SecretKey

_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.(sql|py)$")
KEEP_BACKUPS = 5


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str | None = None
    run: Callable[[Connection], None] | None = None


class SchemaTooNewError(Exception):
    pass


def _load_py(entry: Traversable, version: int) -> Callable[[Connection], None]:
    source = entry.read_text(encoding="utf-8")
    module = types.ModuleType(f"triptych_migration_{version}")
    exec(  # noqa: S102 — load trusted migration modules packaged with the app
        compile(source, entry.name, "exec"),
        module.__dict__,
    )
    apply = getattr(module, "apply", None)
    if not callable(apply):
        raise RuntimeError(f"migration {entry.name} must define apply(conn)")

    def run(conn: Connection) -> None:
        apply(conn)

    return run


def load_migrations() -> list[Migration]:
    found: list[Migration] = []
    for entry in resources.files(__package__).iterdir():
        match = _NAME.match(entry.name)
        if not match:
            continue
        version = int(match.group(1))
        if entry.name.endswith(".py"):
            found.append(Migration(version, entry.name, run=_load_py(entry, version)))
        else:
            found.append(Migration(version, entry.name, sql=entry.read_text("utf-8")))
    found.sort(key=lambda m: m.version)
    for expected, migration in enumerate(found, start=1):
        if migration.version != expected:
            raise RuntimeError(f"migration {migration.name} is out of sequence")
    return found


def latest_version() -> int:
    return len(load_migrations())


def schema_version(conn: Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def pending_migrations(conn: Connection) -> list[Migration]:
    migrations = load_migrations()
    current = schema_version(conn)
    if current > len(migrations):
        raise SchemaTooNewError(f"catalog schema {current} is newer than this build ({len(migrations)})")
    return [m for m in migrations if m.version > current]


def backup(conn: Connection, key: SecretKey, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    version = schema_version(conn)
    conn.execute("ATTACH DATABASE ? AS backup KEY ?", (str(dest), f"x'{key.raw().hex()}'"))
    try:
        conn.execute("SELECT sqlcipher_export('backup')").fetchone()
        conn.execute(f"PRAGMA backup.user_version = {version}")
    finally:
        conn.execute("DETACH DATABASE backup")
    os.utime(dest, (FIXED_MTIME, FIXED_MTIME))


_BACKUP = re.compile(r"^catalog-v\d{4}-(\d{6})\.db$")


def next_backup_path(backups_dir: Path, version: int) -> Path:
    used = [int(m.group(1)) for p in backups_dir.glob("catalog-v*.db") if (m := _BACKUP.match(p.name))]
    return backups_dir / f"catalog-v{version:04d}-{max(used, default=0) + 1:06d}.db"


def _prune(backups_dir: Path) -> None:
    olds = sorted(backups_dir.glob("catalog-v*.db"), key=lambda p: p.name)
    for stale in olds[:-KEEP_BACKUPS]:
        stale.unlink()


def _apply(conn: Connection, migration: Migration) -> None:
    if migration.run is not None:
        conn.execute("BEGIN IMMEDIATE")
        try:
            migration.run(conn)
            conn.execute(f"PRAGMA user_version = {migration.version}")
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return
    if migration.sql is None:
        raise RuntimeError(f"migration {migration.name} has no sql or run")
    conn.executescript(f"BEGIN IMMEDIATE;\n{migration.sql}\nPRAGMA user_version = {migration.version};\nCOMMIT;")


def migrate(conn: Connection, key: SecretKey, backups_dir: Path) -> list[int]:
    pending = pending_migrations(conn)
    if not pending:
        return []
    current = schema_version(conn)
    if current > 0:
        backup(conn, key, next_backup_path(backups_dir, current))
        _prune(backups_dir)
    applied: list[int] = []
    for m in pending:
        try:
            _apply(conn, m)
        except DatabaseError:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        applied.append(m.version)
    return applied
