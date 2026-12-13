from __future__ import annotations

import http.server
import io
import re
import secrets
import threading
from dataclasses import dataclass
from typing import BinaryIO, Protocol

from triptych.blobs import BlobStore
from triptych.contained import SourceRoot, open_contained
from triptych.drive.reader import DriveReader

_STREAM_CHUNK_BYTES = 256 * 1024
_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class MediaReaders(Protocol):
    @property
    def blobs(self) -> BlobStore | None: ...

    @property
    def drive_reader(self) -> DriveReader | None: ...

    @property
    def roots(self) -> dict[int, SourceRoot]: ...


@dataclass(frozen=True)
class MediaSource:
    media_id: int
    source: str
    size_bytes: int
    ext: str
    blob_id: str | None
    drive_file_id: str | None
    local_folder_id: int | None
    rel_path: str | None


def parse_byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header:
        return None
    m = _RANGE_HEADER_RE.match(header.strip())
    if not m:
        raise ValueError("Invalid range header")
    raw_start, raw_end = m.group(1), m.group(2)
    if not raw_start and not raw_end:
        raise ValueError("Empty range header")
    if not raw_start:
        suffix = int(raw_end)
        if suffix <= 0 or size <= 0:
            raise ValueError("Unsatisfiable suffix range")
        start = max(0, size - suffix)
        end = size - 1
        return start, end
    start = int(raw_start)
    end = int(raw_end) if raw_end else size - 1
    if start >= size or start > end:
        raise ValueError("Range out of bounds")
    return start, min(end, size - 1)


class MediaRangeServer:
    """Ephemeral localhost HTTP server streaming Drive/blob media ranges directly to ffmpeg/ffprobe."""

    def __init__(self, readers: MediaReaders) -> None:
        self._readers = readers
        self._token = secrets.token_urlsafe(24)
        self._sources: dict[int, MediaSource] = {}
        self._lock = threading.Lock()
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _ensure_started(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return None

            def _resolve(self) -> MediaSource | None:
                parts = self.path.lstrip("/").split("/")
                if len(parts) != 2 or not secrets.compare_digest(parts[0], parent._token):
                    self.send_error(403)
                    return None
                try:
                    mid = int(parts[1])
                except ValueError:
                    self.send_error(404)
                    return None
                with parent._lock:
                    src = parent._sources.get(mid)
                if src is None:
                    self.send_error(404)
                    return None
                return src

            def _serve(self, *, send_body: bool) -> None:
                src = self._resolve()
                if src is None:
                    return
                size = src.size_bytes
                range_header = self.headers.get("Range")
                try:
                    byte_range = parse_byte_range(range_header, size)
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if byte_range is not None:
                    start, end = byte_range
                    length = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    start = 0
                    end = size - 1
                    length = size
                    self.send_response(200)

                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(length))
                self.send_header("Connection", "close")
                self.end_headers()

                if not send_body or length <= 0:
                    return

                try:
                    parent._stream_range(src, start, end, self.wfile)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def do_HEAD(self) -> None:
                self._serve(send_body=False)

            def do_GET(self) -> None:
                self._serve(send_body=True)

        class _Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        server = _Server(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, name="export-media-range", daemon=True)
        thread.start()
        self._server = server
        self._thread = thread
        return int(server.server_address[1])

    def _stream_range(self, src: MediaSource, start: int, end: int, out: io.BufferedIOBase | BinaryIO) -> None:
        if src.source == "drive":
            if src.blob_id is not None and self._readers.blobs is not None:
                offset = start
                while offset <= end:
                    chunk_len = min(_STREAM_CHUNK_BYTES, end - offset + 1)
                    chunk = self._readers.blobs.read_range(src.blob_id, offset, chunk_len)
                    if not chunk:
                        break
                    out.write(chunk)
                    offset += len(chunk)
                return

            if self._readers.drive_reader is not None and src.drive_file_id is not None:
                for piece in self._readers.drive_reader.read(src.drive_file_id, start, end):
                    if not piece:
                        continue
                    out.write(piece)
                return

            raise RuntimeError("Drive reader not available")

        if src.local_folder_id is None or src.rel_path is None:
            raise FileNotFoundError("Local media path not available")
        root = self._readers.roots.get(src.local_folder_id)
        if root is None:
            raise FileNotFoundError("Local root not available")
        with open_contained(root, src.rel_path) as opened:
            offset = start
            while offset <= end:
                chunk_len = min(_STREAM_CHUNK_BYTES, end - offset + 1)
                chunk = opened.pread(chunk_len, offset)
                if not chunk:
                    break
                out.write(chunk)
                offset += len(chunk)

    def register(self, src: MediaSource) -> str:
        port = self._ensure_started()
        with self._lock:
            self._sources[src.media_id] = src
        return f"http://127.0.0.1:{port}/{self._token}/{src.media_id}"

    def close(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)

    def __enter__(self) -> MediaRangeServer:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
