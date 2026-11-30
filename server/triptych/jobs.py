from __future__ import annotations

import heapq
import itertools
import logging
import threading
from collections.abc import Callable, Hashable
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import IntEnum

log = logging.getLogger(__name__)


class Priority(IntEnum):
    INTERACTIVE = 1
    USER_JOB = 2
    WARM = 3
    UPKEEP = 4


class ExpectedJobError(Exception):
    pass


@dataclass(order=True)
class _Entry:
    priority: int
    seq: int
    key: Hashable = field(compare=False)
    fn: Callable[[], object] = field(compare=False)
    future: Future[object] = field(compare=False)


class WorkQueue:
    def __init__(self, workers: int) -> None:
        self._heap: list[_Entry] = []
        self._by_key: dict[Hashable, _Entry] = {}
        self._cond = threading.Condition()
        self._seq = itertools.count()
        self._stopping = False
        self._threads = [threading.Thread(target=self._run, name=f"work-{i}", daemon=True) for i in range(workers)]
        for t in self._threads:
            t.start()

    def submit(self, key: Hashable, priority: Priority, fn: Callable[[], object]) -> Future[object]:
        with self._cond:
            if self._stopping:
                cancelled: Future[object] = Future()
                cancelled.cancel()
                return cancelled
            existing = self._by_key.get(key)
            if existing is not None:
                if priority < existing.priority and not existing.future.running():
                    replacement = _Entry(int(priority), next(self._seq), key, existing.fn, existing.future)
                    existing.key = None
                    self._by_key[key] = replacement
                    heapq.heappush(self._heap, replacement)
                    self._cond.notify()
                return existing.future
            entry = _Entry(int(priority), next(self._seq), key, fn, Future())
            self._by_key[key] = entry
            heapq.heappush(self._heap, entry)
            self._cond.notify()
            return entry.future

    def pending(self) -> int:
        with self._cond:
            return len(self._by_key)

    def drain(self) -> None:
        while True:
            with self._cond:
                if not self._heap:
                    return
                entry = heapq.heappop(self._heap)
                if entry.key is None or self._by_key.get(entry.key) is not entry:
                    continue
                if not entry.future.set_running_or_notify_cancel():
                    del self._by_key[entry.key]
                    continue
            self._execute(entry)

    def _execute(self, entry: _Entry) -> None:
        try:
            entry.future.set_result(entry.fn())
        except BaseException as exc:
            if not isinstance(exc, ExpectedJobError):
                log.warning("background job failed: %s", type(exc).__name__)
            else:
                log.debug("background job skipped (expected): %s", exc)
            entry.future.set_exception(exc)
        finally:
            with self._cond:
                if self._by_key.get(entry.key) is entry:
                    del self._by_key[entry.key]

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stopping and not self._heap:
                    self._cond.wait()
                if self._stopping:
                    return
                entry = heapq.heappop(self._heap)
                if entry.key is None or self._by_key.get(entry.key) is not entry:
                    continue
                if not entry.future.set_running_or_notify_cancel():
                    del self._by_key[entry.key]
                    continue
            self._execute(entry)

    def stop(self) -> None:
        with self._cond:
            self._stopping = True
            for entry in self._heap:
                entry.future.cancel()
            self._heap.clear()
            self._by_key.clear()
            self._cond.notify_all()
        for t in self._threads:
            t.join(timeout=30)
