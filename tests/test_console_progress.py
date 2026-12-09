from __future__ import annotations

import errno
import io
import logging

from triptych.drive import console_progress
from triptych.drive.console_progress import (
    ConsoleProgress,
    ProgressLogHandler,
    bar,
    fmt_bytes,
    fmt_percent,
    shared_progress,
)
from triptych.drive.downloader import failure_reason


def test_fmt_bytes_and_bar() -> None:
    assert fmt_bytes(500) == "500 B"
    assert fmt_bytes(2048).endswith("KB")
    assert bar(0.0, 4) == "----"
    assert bar(1.0, 4) == "####"
    assert bar(0.5, 4) == "##--"
    assert fmt_percent(0.0) == "  0.0%"
    assert fmt_percent(0.0002) == " 0.02%"
    assert fmt_percent(0.5) == " 50.0%"


def test_console_progress_updates_one_line_without_filenames() -> None:
    stream = io.StringIO()
    progress = ConsoleProgress(stream=stream)
    progress.set_totals(remaining_files=2, remaining_bytes=100_000_000_000, done_files=0, done_bytes=0)
    progress.begin(1, "secret-name.jpg", 40_000_000)
    assert stream.getvalue() == ""
    progress.update(1, 20_000_000)
    progress.finish(1)
    progress.set_totals(remaining_files=1, remaining_bytes=60_000_000_000, done_files=1, done_bytes=40_000_000)
    progress.begin(2, "other.png", 60_000_000)
    progress.update(2, 60_000_000)
    progress.finish(2)
    progress.set_totals(remaining_bytes=0, remaining_files=0, done_files=2, done_bytes=100_000_000)
    text = stream.getvalue()
    assert "local sync" in text
    assert "locked sync" not in text
    assert "secret-name.jpg" not in text
    assert "19.1 MB" in text or "20.0 MB" in text
    assert "0 B/" not in text
    assert text.endswith("\n")
    assert "done  2 files" in text


def test_locked_and_unlocked_share_one_progress() -> None:
    console_progress.reset_shared_progress_for_tests()
    assert shared_progress() is shared_progress()


def test_child_logger_record_starts_on_its_own_line() -> None:
    stream = io.StringIO()
    progress = ConsoleProgress(stream=stream)
    console_progress.reset_shared_progress_for_tests(progress)
    handler = ProgressLogHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        progress.set_totals(remaining_files=2, remaining_bytes=1000, done_files=0, done_bytes=0)
        progress.begin(1, "a", 1000)
        progress.update(1, 500)
        logging.getLogger("triptych.drive.locked_sync").warning("download failed")
        progress.update(1, 900)
        progress.set_totals(remaining_files=2, remaining_bytes=1000, done_files=0, done_bytes=0)
    finally:
        root.removeHandler(handler)
        console_progress.reset_shared_progress_for_tests()
    lines = stream.getvalue().split("\n")
    assert "WARNING triptych.drive.locked_sync: download failed" in lines
    assert lines[-1].endswith("(90%)")


def test_failure_reason_names_the_os_error() -> None:
    assert failure_reason(OSError(errno.ENOSPC, "No space left on device")) == (
        "OSError ENOSPC: No space left on device"
    )
    assert failure_reason(ConnectionResetError(errno.ECONNRESET, "Connection reset by peer")) == (
        "ConnectionResetError ECONNRESET: Connection reset by peer"
    )
    assert failure_reason(TimeoutError()) == "TimeoutError"
