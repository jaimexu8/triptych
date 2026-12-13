from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

Performance = Literal["reserve", "throughput"]
PERFORMANCE_MODES: tuple[Performance, ...] = ("reserve", "throughput")
TICK_S = 5.0
BACKOFF_S = 30.0


@dataclass(frozen=True)
class Bounds:
    floor: int
    ceiling: int


@dataclass(frozen=True)
class Load:
    cpu: float
    free_memory: float


def lane_bounds(policy: Performance, cpus: int) -> dict[str, Bounds]:
    if policy == "throughput":
        return {
            "cpu": Bounds(1, max(1, cpus - 1)),
            "network": Bounds(2, 12),
            "disk": Bounds(1, 6),
            "export": Bounds(1, 2),
            "transcode": Bounds(1, 2),
        }
    return {
        "cpu": Bounds(1, max(1, cpus // 2)),
        "network": Bounds(1, 4),
        "disk": Bounds(1, 2),
        "export": Bounds(1, 1),
        "transcode": Bounds(1, 1),
    }


def sample_load() -> Load:
    cpus = os.cpu_count() or 1
    try:
        cpu = os.getloadavg()[0] / cpus
    except OSError:
        cpu = 0.0
    free = 1.0
    with contextlib.suppress(OSError, ValueError, KeyError, ZeroDivisionError):
        fields = {line.split(":")[0]: int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()}
        free = fields["MemAvailable"] / fields["MemTotal"]
    return Load(cpu=cpu, free_memory=free)


class Lane:
    def __init__(self, name: str, bounds: Bounds, clock: Callable[[], float] = time.monotonic) -> None:
        self.name = name
        self._clock = clock
        self._cond = threading.Condition()
        self._bounds = bounds
        self._limit = bounds.ceiling
        self._active = 0
        self._waiting = 0
        self._cooldown_until = 0.0
        self._latency: float | None = None

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def active(self) -> int:
        return self._active

    @property
    def waiting(self) -> int:
        return self._waiting

    @property
    def latency(self) -> float | None:
        return self._latency

    def cooling(self) -> bool:
        return self._clock() < self._cooldown_until

    @contextlib.contextmanager
    def slot(self) -> Generator[None]:
        with self._cond:
            self._waiting += 1
            try:
                while self._active >= self._limit:
                    self._cond.wait()
            finally:
                self._waiting -= 1
            self._active += 1
        try:
            yield
        finally:
            with self._cond:
                self._active -= 1
                self._cond.notify()

    def set_bounds(self, bounds: Bounds) -> None:
        with self._cond:
            self._bounds = bounds
            self._limit = min(max(self._limit, bounds.floor), bounds.ceiling)
            if not self.cooling():
                self._limit = bounds.ceiling
            self._cond.notify_all()

    def grow(self) -> None:
        with self._cond:
            if self._limit < self._bounds.ceiling and not self.cooling():
                self._limit += 1
                self._cond.notify()

    def shrink(self) -> None:
        with self._cond:
            self._limit = max(self._bounds.floor, self._limit - 1)

    def backoff(self) -> None:
        with self._cond:
            self._limit = max(self._bounds.floor, self._limit // 2)
            self._cooldown_until = self._clock() + BACKOFF_S

    def observe(self, seconds: float, nbytes: int) -> None:
        if nbytes <= 0:
            return
        per_mb = seconds / (nbytes / (1 << 20))
        with self._cond:
            self._latency = per_mb if self._latency is None else 0.8 * self._latency + 0.2 * per_mb

    def snapshot(self) -> dict[str, object]:
        return {
            "limit": self._limit,
            "active": self._active,
            "waiting": self._waiting,
            "floor": self._bounds.floor,
            "ceiling": self._bounds.ceiling,
            "backing_off": self.cooling(),
        }


class Lanes:
    def __init__(
        self,
        policy: Performance = "reserve",
        *,
        cpus: int | None = None,
        sampler: Callable[[], Load] = sample_load,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cpus = cpus or os.cpu_count() or 1
        self._sampler = sampler
        self.policy: Performance = policy
        bounds = lane_bounds(policy, self._cpus)
        self.cpu = Lane("cpu", bounds["cpu"], clock)
        self.network = Lane("network", bounds["network"], clock)
        self.disk = Lane("disk", bounds["disk"], clock)
        self.export = Lane("export", bounds["export"], clock)
        self.transcode = Lane("transcode", bounds["transcode"], clock)
        self.cpu_demand: Callable[[], int] = lambda: 0
        self.on_cpu_limit: Callable[[int], None] = lambda _limit: None
        self.on_transcode_limit: Callable[[int], None] = lambda _limit: None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set_policy(self, policy: Performance) -> None:
        self.policy = policy
        bounds = lane_bounds(policy, self._cpus)
        for lane in (self.cpu, self.network, self.disk, self.export, self.transcode):
            lane.set_bounds(bounds[lane.name])
        self.on_cpu_limit(self.cpu.limit)
        self.on_transcode_limit(self.transcode.limit)

    def export_threads(self) -> int:
        share = self._cpus if self.policy == "throughput" else self._cpus // 2
        return max(1, share)

    def overloaded(self, load: Load) -> bool:
        ceiling = 1.25 if self.policy == "throughput" else 0.75
        return load.cpu > ceiling or load.free_memory < 0.1

    def tune(self) -> None:
        load = self._sampler()
        busy = self.overloaded(load)
        before = self.cpu.limit
        if busy:
            self.cpu.shrink()
        elif self.cpu_demand() > self.cpu.limit:
            self.cpu.grow()
        if self.cpu.limit != before:
            self.on_cpu_limit(self.cpu.limit)
        if self.network.waiting > 0:
            self.network.grow()
        slow_disk = 0.5 if self.policy == "throughput" else 0.25
        latency = self.disk.latency
        if (latency is not None and latency > slow_disk) or (busy and self.policy == "reserve"):
            self.disk.shrink()
        elif self.disk.waiting > 0:
            self.disk.grow()

    def start(self) -> None:
        self.on_cpu_limit(self.cpu.limit)
        self.on_transcode_limit(self.transcode.limit)
        self._thread = threading.Thread(target=self._run, name="lanes", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tune()
            except Exception as exc:
                log.warning("lane tuning failed: %s", type(exc).__name__)

    def snapshot(self) -> dict[str, object]:
        return {
            "policy": self.policy,
            "lanes": {
                lane.name: lane.snapshot() for lane in (self.cpu, self.network, self.disk, self.export, self.transcode)
            },
            "export_threads": self.export_threads(),
        }
