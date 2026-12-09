from __future__ import annotations

import io

from triptych.drive import console_progress
from triptych.drive.console_progress import ConsoleProgress, bar, fmt_bytes, fmt_percent, shared_progress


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
