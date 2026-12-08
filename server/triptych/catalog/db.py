from __future__ import annotations

import contextlib
import hashlib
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


def natural_key(name: str) -> str:
    return _DIGITS.sub(
        lambda m: m.group(1).lstrip("0").rjust(20, "0") if len(m.group(1)) <= 20 else m.group(1), name.casefold()
    )


def seeded_rank(row_id: int, seed: int) -> int:
    digest = hashlib.blake2b(f"{seed}:{row_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


class WrongKeyError(Exception):
    pass


def connect(path: Path, key: SecretKey) -> Connection:
    conn = sqlcipher3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=_BUSY_TIMEOUT_MS / 1000)
    conn.execute(f"PRAGMA key = \"x'{key.raw().hex()}'\"")
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except DatabaseError as exc:
        conn.close()
        raise WrongKeyError from exc
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    conn.row_factory = Row
    conn.create_function("natural_key", 1, natural_key, deterministic=True)
    conn.create_function("seeded_rank", 2, seeded_rank, deterministic=True)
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
        self._all: list[Connection] = []
        self._lock = threading.Lock()
        self._closed = False

    def conn(self) -> Connection:
        if self._closed:
            raise RuntimeError("catalog is closed")
        existing: Connection | None = getattr(self._local, "conn", None)
        if existing is not None:
            return existing
        new = connect(self.path, self._key)
        self._local.conn = new
        with self._lock:
            self._all.append(new)
        return new

    def close(self) -> None:
        self._closed = True
        with self._lock:
            for c in self._all:
                with contextlib.suppress(DatabaseError):
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                c.close()
            self._all.clear()
        self._key.wipe()

    @property
    def key_wiped(self) -> bool:
        return self._key.wiped
