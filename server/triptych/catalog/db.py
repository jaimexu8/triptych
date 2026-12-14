from __future__ import annotations

import contextlib
import re
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import sqlcipher3
from sqlcipher3 import dbapi2

from triptych.vault import SecretKey

Connection = dbapi2.Connection
Row = dbapi2.Row
DatabaseError = dbapi2.DatabaseError
IntegrityError = dbapi2.IntegrityError
OperationalError = dbapi2.OperationalError

_DIGITS = re.compile(r"(\d+)")
_BUSY_TIMEOUT_MS = 30_000
_LOCK_RETRY_S = (0.05, 0.1, 0.2, 0.5, 1.0, 2.0)


def now_ms() -> int:
    return int(time.time() * 1000)


def natural_key(name: str) -> str:
    return _DIGITS.sub(
        lambda m: m.group(1).lstrip("0").rjust(20, "0") if len(m.group(1)) <= 20 else m.group(1), name.casefold()
    )


_RANK_PRIME = 2_147_483_647


def seeded_rank(row_id: int, seed: int) -> int:
    x = (row_id * 48271 + seed * 69621) % _RANK_PRIME
    return (x * x % _RANK_PRIME * 16807 + x) % _RANK_PRIME


def seeded_rank_sql(id_column: str, seed: int) -> tuple[str, tuple[int, int, int]]:
    x = f"(({id_column} * 48271 + ? * 69621) % {_RANK_PRIME})"
    return f"(({x} * {x} % {_RANK_PRIME} * 16807 + {x}) % {_RANK_PRIME})", (seed, seed, seed)


class WrongKeyError(Exception):
    pass


def connect(path: Path, key: SecretKey) -> Connection:
    conn = sqlcipher3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=_BUSY_TIMEOUT_MS / 1000)
    conn.execute(f"PRAGMA key = \"x'{key.raw().hex()}'\"")
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except DatabaseError as exc:
        conn.close()
        if isinstance(exc, OperationalError):
            raise
        raise WrongKeyError from exc
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    conn.row_factory = Row
    conn.create_function("natural_key", 1, natural_key, deterministic=True)
    return conn


def _locked(exc: BaseException) -> bool:
    return isinstance(exc, OperationalError) and "locked" in str(exc).lower()


@contextmanager
def transaction(conn: Connection) -> Generator[Connection]:
    for delay in (*_LOCK_RETRY_S, None):
        try:
            conn.execute("BEGIN IMMEDIATE")
            break
        except OperationalError as exc:
            if not _locked(exc) or delay is None:
                raise
            time.sleep(delay)
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


class Catalog:
    def __init__(self, path: Path, key: SecretKey) -> None:
        self.path = path
        self._key = key
        self._local = threading.local()
        self._all: list[tuple[threading.Thread, Connection]] = []
        self._lock = threading.Lock()
        self._closed = False

    def conn(self) -> Connection:
        if self._closed:
            raise RuntimeError("catalog is closed")
        existing: Connection | None = getattr(self._local, "conn", None)
        if existing is not None:
            return existing
        self._close_dead_threads()
        new = connect(self.path, self._key)
        self._local.conn = new
        with self._lock:
            self._all.append((threading.current_thread(), new))
        return new

    @property
    def open_connections(self) -> int:
        with self._lock:
            return len(self._all)

    def _close_dead_threads(self) -> None:
        with self._lock:
            dead = [c for t, c in self._all if not t.is_alive()]
            self._all = [(t, c) for t, c in self._all if t.is_alive()]
        for c in dead:
            c.close()

    def close(self) -> None:
        self._closed = True
        with self._lock:
            for _, c in self._all:
                with contextlib.suppress(DatabaseError):
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                c.close()
            self._all.clear()
        self._key.wipe()

    @property
    def key_wiped(self) -> bool:
        return self._key.wiped
