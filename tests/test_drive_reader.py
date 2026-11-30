from __future__ import annotations

from triptych.drive.fake import FakeDrive
from triptych.drive.reader import DriveReader


def test_reads_any_range_from_cached_aligned_chunks() -> None:
    drive = FakeDrive()
    content = bytes(range(256)) * 40
    file = drive.add_file("clip.mp4", content)
    reader = DriveReader(drive, chunk_size=1000, cache_bytes=3000)

    assert b"".join(reader.read(file.id, 990, 1010)) == content[990:1011]
    assert drive.calls.count("download") == 2
    assert b"".join(reader.read(file.id, 995, 1005)) == content[995:1006]
    assert drive.calls.count("download") == 2
    assert b"".join(reader.read(file.id, 0, len(content) - 1)) == content


def test_the_cache_stays_within_its_budget() -> None:
    drive = FakeDrive()
    file = drive.add_file("clip.mp4", b"x" * 10_000)
    reader = DriveReader(drive, chunk_size=1000, cache_bytes=2000)
    for start in range(0, 10_000, 1000):
        b"".join(reader.read(file.id, start, start + 999))
    assert reader.cached_bytes <= 2000
    before = drive.calls.count("download")
    b"".join(reader.read(file.id, 9000, 9999))
    assert drive.calls.count("download") == before
    b"".join(reader.read(file.id, 0, 999))
    assert drive.calls.count("download") == before + 1
