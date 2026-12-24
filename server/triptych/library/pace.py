from __future__ import annotations

import threading
import time
from collections.abc import Callable

SLOWEST_GAP_S = 30.0
FIRST_GAP_S = 1.0


class Pace:
    def __init__(self, gap_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._gap_s = gap_s
        self._next = 0.0

    @property
    def gap_s(self) -> float:
        return self._gap_s

    def wait(self, stop: threading.Event) -> bool:
        while not stop.is_set():
            with self._lock:
                now = self._clock()
                delay = self._next - now
                if delay <= 0:
                    self._next = now + self._gap_s
                    return True
            stop.wait(delay)
        return False

    def back_off(self, pause_s: float) -> None:
        with self._lock:
            self._gap_s = min(max(self._gap_s * 2, FIRST_GAP_S), SLOWEST_GAP_S)
            self._next = max(self._next, self._clock() + pause_s)


class Paces:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paces: dict[str, Pace] = {}

    def of(self, host: str, gap_s: float) -> Pace:
        with self._lock:
            return self._paces.setdefault(host, Pace(gap_s))
