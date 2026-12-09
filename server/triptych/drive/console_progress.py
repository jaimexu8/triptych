from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

_CLEAR = "\033[2K\r"
_UP_CLEAR = "\033[1A\033[2K"
_shared_lock = threading.Lock()
_shared_box: dict[str, ConsoleProgress | None] = {"progress": None}


def fmt_bytes(n: int) -> str:
    value = float(max(0, n))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(value)} B"


def fmt_percent(fraction: float) -> str:
    pct = max(0.0, min(100.0, fraction * 100.0))
    if 0.0 < pct < 1.0:
        return f"{pct:5.2f}%"
    return f"{pct:5.1f}%"


def bar(fraction: float, width: int = 20) -> str:
    filled = max(0, min(width, round(max(0.0, min(1.0, fraction)) * width)))
    return "#" * filled + "-" * (width - filled)


def _open_progress_stream() -> tuple[TextIO, bool]:
    try:
        return Path("/dev/tty").open("w", buffering=1, encoding="utf-8", errors="replace"), True
    except OSError:
        return sys.stderr, False


@dataclass
class _Active:
    size: int
    received: int = 0


class ProgressLogHandler(logging.StreamHandler[TextIO]):
    def emit(self, record: logging.LogRecord) -> None:
        progress = _shared_box["progress"]
        if progress is None:
            super().emit(record)
            return
        progress.interrupt(lambda: super(ProgressLogHandler, self).emit(record))


class ConsoleProgress:
    def __init__(self, stream: TextIO | None = None) -> None:
        if stream is not None:
            self._stream = stream
            self._owns_stream = False
        else:
            self._stream, self._owns_stream = _open_progress_stream()
        self._lock = threading.Lock()
        self._active: dict[int, _Active] = {}
        self._done_files = 0
        self._done_bytes = 0
        self._remaining_files = 0
        self._remaining_bytes = 0
        self._last_draw = 0.0
        self._last_line = ""
        self._visible = False
        self._enabled = os.environ.get("TRIPTYCH_PROGRESS", "1") != "0"
        # compose run without -t still attaches to the host terminal, so \r in-place
        # updates work even when isatty() is false. Set TRIPTYCH_PROGRESS_LINES=1 for logs.
        self._inplace = os.environ.get("TRIPTYCH_PROGRESS_LINES") != "1"

    def set_totals(self, *, remaining_files: int, remaining_bytes: int, done_files: int, done_bytes: int) -> None:
        with self._lock:
            self._remaining_files = max(0, remaining_files)
            self._remaining_bytes = max(0, remaining_bytes)
            self._done_files = max(0, done_files)
            self._done_bytes = max(0, done_bytes)
            if not self._active and self._remaining_files == 0 and self._done_files > 0:
                self._finish_line(f"local sync  done  {self._done_files} files  {fmt_bytes(self._done_bytes)}")
            elif self._active or self._done_files:
                self._draw(force=True)

    def begin(self, media_id: int, name: str, size: int) -> None:
        with self._lock:
            self._active[media_id] = _Active(size=max(0, size))

    def update(self, media_id: int, received: int) -> None:
        with self._lock:
            current = self._active.get(media_id)
            if current is None:
                return
            current.received = max(0, min(current.size, received)) if current.size else max(0, received)
            self._draw()

    def finish(self, media_id: int) -> None:
        with self._lock:
            self._active.pop(media_id, None)
            # Do not redraw here when idle: callers set_totals right after a success,
            # and redrawing first would drop in-flight bytes back to 0.
            if self._active:
                self._draw(force=True)

    def pause(self, message: str = "paused") -> None:
        with self._lock:
            if self._done_files or self._remaining_files or self._active:
                self._finish_line(f"local sync  {message}")

    def interrupt(self, write: Callable[[], None]) -> None:
        with self._lock:
            if self._visible:
                self._stream.write("\n")
                self._stream.flush()
                self._visible = False
                self._last_line = ""
            write()

    def _finish_line(self, text: str) -> None:
        if not self._enabled:
            return
        if self._inplace:
            self._stream.write(f"{_CLEAR}{text}\n")
        else:
            self._stream.write(f"{text}\n")
        self._stream.flush()
        self._visible = False
        self._last_line = ""

    def _draw(self, *, force: bool = False) -> None:
        if not self._enabled:
            return
        now = time.monotonic()
        if not force and now - self._last_draw < 0.25:
            return
        total_files = self._done_files + self._remaining_files
        total_bytes = self._done_bytes + self._remaining_bytes
        active_received = sum(item.received for item in self._active.values())
        active_size = sum(item.size for item in self._active.values())
        overall_bytes = self._done_bytes + active_received
        if not force and overall_bytes == 0 and self._done_files == 0:
            return
        fraction = (
            (overall_bytes / total_bytes)
            if total_bytes
            else (1.0 if total_files and not self._remaining_files else 0.0)
        )
        line = (
            f"local sync  [{bar(fraction)}] {fmt_percent(fraction)}  "
            f"{self._done_files}/{total_files or self._done_files} files  "
            f"{fmt_bytes(overall_bytes)}/{fmt_bytes(total_bytes)}"
        )
        if self._active:
            file_frac = (active_received / active_size) if active_size else 1.0
            if len(self._active) == 1:
                lead = next(iter(self._active.values()))
                line += f"  file {fmt_bytes(lead.received)}/{fmt_bytes(lead.size)} ({file_frac * 100:.0f}%)"
            else:
                line += (
                    f"  x{len(self._active)} active  "
                    f"{fmt_bytes(active_received)}/{fmt_bytes(active_size)} ({file_frac * 100:.0f}%)"
                )
        if line == self._last_line and self._visible:
            return
        self._last_draw = now
        self._last_line = line
        if self._inplace:
            self._stream.write(f"{_CLEAR}{line}")
        elif self._visible:
            self._stream.write(f"{_UP_CLEAR}{line}\n")
        else:
            self._stream.write(f"{line}\n")
        self._stream.flush()
        self._visible = True


def shared_progress() -> ConsoleProgress:
    with _shared_lock:
        current = _shared_box["progress"]
        if current is None:
            current = ConsoleProgress()
            _shared_box["progress"] = current
        return current


def reset_shared_progress_for_tests(progress: ConsoleProgress | None = None) -> None:
    with _shared_lock:
        _shared_box["progress"] = progress
