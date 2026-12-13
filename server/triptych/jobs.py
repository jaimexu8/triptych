from __future__ import annotations

import heapq
import itertools
import logging
import threading
from collections.abc import Callable, Hashable
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Literal

log = logging.getLogger(__name__)

Pool = Literal["general", "transcode"]
POOLS: tuple[Pool, ...] = ("general", "transcode")


class Priority(IntEnum):
    INTERACTIVE = 1
    USER_JOB = 2
    THUMB = 3
    PREVIEW = 4
    TRANSCODE = 5


class ExpectedJobError(Exception):
    pass


@dataclass(order=True)
class _Entry:
    priority: int
    seq: int
    key: Hashable = field(compare=False)
    fn: Callable[[], object] = field(compare=False)
    future: Future[object] = field(compare=False)
    pool: Pool = field(compare=False)


class WorkQueue:
    def __init__(self, workers: int, *, interactive_workers: int = 0, transcode_workers: int = 0) -> None:
        self._heaps: dict[Pool, list[_Entry]] = {pool: [] for pool in POOLS}
        self._by_key: dict[Hashable, _Entry] = {}
        self._cond = threading.Condition()
        self._seq = itertools.count()
        self._stopping = False
        self._threads: list[threading.Thread] = []
        self._target: dict[Pool, int] = dict.fromkeys(POOLS, 0)
        self._live: dict[Pool, int] = dict.fromkeys(POOLS, 0)
        self._names = itertools.count()
        with self._cond:
            for _ in range(interactive_workers):
                self._spawn("general", interactive=True)
        self.resize(workers)
        self.resize_pool("transcode", transcode_workers)

    @property
    def workers(self) -> int:
        return self._target["general"]

    def pool_workers(self, pool: Pool) -> int:
        return self._target[pool]

    def _spawn(self, pool: Pool, *, interactive: bool = False) -> None:
        kind = "interactive" if interactive else "work" if pool == "general" else pool
        thread = threading.Thread(
            target=self._run, args=(pool, interactive), name=f"{kind}-{next(self._names)}", daemon=True
        )
        if not interactive:
            self._live[pool] += 1
        self._threads.append(thread)
        thread.start()

    def resize(self, workers: int) -> None:
        self.resize_pool("general", workers)

    def resize_pool(self, pool: Pool, workers: int) -> None:
        with self._cond:
            if self._stopping:
                return
            self._threads = [t for t in self._threads if t.is_alive() or t.ident is None]
            self._target[pool] = max(0, workers)
            while self._live[pool] < self._target[pool]:
                self._spawn(pool)
            self._cond.notify_all()

    def submit(
        self, key: Hashable, priority: Priority, fn: Callable[[], object], *, pool: Pool = "general"
    ) -> Future[object]:
        with self._cond:
            if self._stopping:
                cancelled: Future[object] = Future()
                cancelled.cancel()
                return cancelled
            existing = self._by_key.get(key)
            if existing is not None:
                promote = priority < existing.priority or priority == existing.priority == Priority.INTERACTIVE
                if promote and not existing.future.running():
                    replacement = _Entry(
                        int(priority), self._order(priority), key, existing.fn, existing.future, existing.pool
                    )
                    existing.key = None
                    self._by_key[key] = replacement
                    heapq.heappush(self._heaps[replacement.pool], replacement)
                    self._cond.notify_all()
                return existing.future
            entry = _Entry(int(priority), self._order(priority), key, fn, Future(), pool)
            self._by_key[key] = entry
            heapq.heappush(self._heaps[pool], entry)
            self._cond.notify_all()
            return entry.future

    def _order(self, priority: Priority) -> int:
        seq = next(self._seq)
        return -seq if priority == Priority.INTERACTIVE else seq

    def pending(self) -> int:
        with self._cond:
            return len(self._by_key)

    def _next(self, pool: Pool, *, interactive_only: bool) -> _Entry | None:
        heap = self._heaps[pool]
        while heap:
            top = heap[0]
            if top.key is None or self._by_key.get(top.key) is not top:
                heapq.heappop(heap)
                continue
            if interactive_only and top.priority > Priority.INTERACTIVE:
                return None
            heapq.heappop(heap)
            if not top.future.set_running_or_notify_cancel():
                del self._by_key[top.key]
                continue
            return top
        return None

    def drain(self) -> None:
        while True:
            with self._cond:
                entry = next((e for pool in POOLS if (e := self._next(pool, interactive_only=False)) is not None), None)
                if entry is None:
                    return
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

    def _run(self, pool: Pool, interactive: bool) -> None:
        while True:
            with self._cond:
                while True:
                    if self._stopping:
                        return
                    if not interactive and self._live[pool] > self._target[pool]:
                        self._live[pool] -= 1
                        return
                    entry = self._next(pool, interactive_only=interactive)
                    if entry is not None:
                        break
                    self._cond.wait()
            self._execute(entry)

    def stop(self) -> None:
        with self._cond:
            self._stopping = True
            for heap in self._heaps.values():
                for entry in heap:
                    entry.future.cancel()
                heap.clear()
            self._by_key.clear()
            self._cond.notify_all()
            threads = list(self._threads)
        for t in threads:
            t.join(timeout=30)
