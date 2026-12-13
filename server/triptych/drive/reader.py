from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterator

from triptych.drive.client import DriveClient

CHUNK_BYTES = 8 * 1024 * 1024
CACHE_BYTES = 64 * 1024 * 1024


class DriveReader:
    """Serves small range reads from large aligned Drive downloads kept in a bounded memory cache."""

    def __init__(self, client: DriveClient, *, chunk_size: int = CHUNK_BYTES, cache_bytes: int = CACHE_BYTES) -> None:
        self._client = client
        self._chunk = chunk_size
        self._budget = cache_bytes
        self._cache: OrderedDict[tuple[str, int], bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._fetching: dict[tuple[str, int], threading.Lock] = {}
        self._generation: dict[str, int] = {}

    @property
    def cached_bytes(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._cache.values())

    def _cached(self, key: tuple[str, int]) -> bytes | None:
        with self._lock:
            data = self._cache.get(key)
            if data is not None:
                self._cache.move_to_end(key)
            return data

    def _chunk_at(self, file_id: str, index: int) -> bytes:
        key = (file_id, index)
        found = self._cached(key)
        if found is not None:
            return found
        with self._lock:
            gate = self._fetching.setdefault(key, threading.Lock())
            gen = self._generation.get(file_id, 0)
        with gate:
            found = self._cached(key)
            if found is not None:
                return found
            start = index * self._chunk
            data = self._client.download(file_id, start, start + self._chunk - 1)
            with self._lock:
                if self._generation.get(file_id, 0) == gen:
                    self._cache[key] = data
                    total = sum(len(v) for v in self._cache.values())
                    while total > self._budget and len(self._cache) > 1:
                        _, evicted = self._cache.popitem(last=False)
                        total -= len(evicted)
                    if self._fetching.get(key) is gate:
                        self._fetching.pop(key, None)
                    return data
                if self._fetching.get(key) is gate:
                    self._fetching.pop(key, None)
            return self._chunk_at(file_id, index)

    def read(self, file_id: str, start: int, end: int) -> Iterator[bytes]:
        offset = start
        while offset <= end:
            index = offset // self._chunk
            chunk = self._chunk_at(file_id, index)
            local = offset - index * self._chunk
            piece = chunk[local : local + (end - offset + 1)]
            if not piece:
                return
            yield piece
            offset += len(piece)

    def read_all(self, file_id: str, size: int) -> bytes:
        return b"".join(self.read(file_id, 0, size - 1)) if size > 0 else b""

    def invalidate(self, file_id: str) -> None:
        with self._lock:
            self._generation[file_id] = self._generation.get(file_id, 0) + 1
            for key in [k for k in self._cache if k[0] == file_id]:
                del self._cache[key]

    def invalidate_all(self) -> None:
        with self._lock:
            ids = {k[0] for k in self._cache} | set(self._generation)
            for file_id in ids:
                self._generation[file_id] = self._generation.get(file_id, 0) + 1
            self._cache.clear()
