from __future__ import annotations

import io
import zipfile

import pytest

from triptych.drive.fake import FakeDrive
from triptych.drive.reader import DriveReader
from triptych.library.archives import RangeSeekableFile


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


def _zip_bytes(*names: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in names:
            zf.writestr(name, f"payload-{name}".encode())
    return buf.getvalue()


def test_stale_chunk_cache_breaks_zip_until_invalidated() -> None:
    drive = FakeDrive()
    first = _zip_bytes("small.bin")
    file = drive.add_file("pack.zip", first)
    reader = DriveReader(drive, chunk_size=64, cache_bytes=64 * 1024)
    b"".join(reader.read(file.id, 0, len(first) - 1))

    second = _zip_bytes(*(f"f{i}.bin" for i in range(40)))
    assert len(second) > len(first)
    drive.update(file.id, content=second)

    def read_range(start: int, length: int) -> bytes:
        return b"".join(reader.read(file.id, start, start + length - 1))

    with (
        zipfile.ZipFile(RangeSeekableFile(len(second), read_range)) as zf,
        pytest.raises(zipfile.BadZipFile, match=r"Bad magic number|File name"),
    ):
        for info in zf.infolist():
            zf.read(info)

    reader.invalidate(file.id)
    with zipfile.ZipFile(RangeSeekableFile(len(second), read_range)) as zf:
        assert len(zf.namelist()) == 40
        assert zf.read("f0.bin") == b"payload-f0.bin"


def test_invalidate_drops_only_that_file() -> None:
    drive = FakeDrive()
    a = drive.add_file("a.bin", b"a" * 2000)
    b = drive.add_file("b.bin", b"b" * 2000)
    reader = DriveReader(drive, chunk_size=1000, cache_bytes=10_000)
    b"".join(reader.read(a.id, 0, 999))
    b"".join(reader.read(b.id, 0, 999))
    before = drive.calls.count("download")
    reader.invalidate(a.id)
    b"".join(reader.read(a.id, 0, 999))
    b"".join(reader.read(b.id, 0, 999))
    assert drive.calls.count("download") == before + 1


def test_in_flight_download_cannot_poison_cache_after_invalidate() -> None:
    import threading

    from triptych.drive.client import DriveError

    class HoldDrive(FakeDrive):
        def __init__(self) -> None:
            super().__init__()
            self.hold = threading.Event()
            self.started = threading.Event()
            self.snapshot: bytes | None = None

        def download(self, file_id: str, start: int, end: int) -> bytes:
            with self._lock:
                self.calls.append("download")
                if file_id not in self._content:
                    raise DriveError(f"no content for {file_id}")
                data = self._content[file_id][start : end + 1]
            if start == 0 and self.snapshot is None:
                self.snapshot = data
                self.started.set()
                self.hold.wait(timeout=5)
                return self.snapshot
            return data

    drive = HoldDrive()
    first = _zip_bytes("small.bin")
    file = drive.add_file("pack.zip", first)
    reader = DriveReader(drive, chunk_size=64, cache_bytes=64 * 1024)

    def warm_old() -> None:
        b"".join(reader.read(file.id, 0, 63))

    thread = threading.Thread(target=warm_old)
    thread.start()
    assert drive.started.wait(timeout=5)

    second = _zip_bytes(*(f"f{i}.bin" for i in range(40)))
    assert len(second) > len(first)
    drive.update(file.id, content=second)
    reader.invalidate(file.id)
    fresh = b"".join(reader.read(file.id, 0, 63))
    assert fresh == second[:64]

    drive.hold.set()
    thread.join(timeout=5)

    after = b"".join(reader.read(file.id, 0, 63))
    assert after == second[:64]

    def read_range(start: int, length: int) -> bytes:
        return b"".join(reader.read(file.id, start, start + length - 1))

    with zipfile.ZipFile(RangeSeekableFile(len(second), read_range)) as zf:
        assert zf.read("f0.bin") == b"payload-f0.bin"
