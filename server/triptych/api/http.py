from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from triptych.contained import OpenedFile

NO_STORE = {"Cache-Control": "no-store"}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_READ = 256 * 1024
_UNSAFE_HEADER_CHARS = re.compile(r'[^\x20-\x7e]|["\\]')


def attachment(filename: str) -> str:
    fallback = _UNSAFE_HEADER_CHARS.sub("_", filename)
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


class _UnsatisfiableRangeError(Exception):
    pass


def _byte_range(request: Request, size: int) -> tuple[int, int] | None:
    header = request.headers.get("range")
    match = _RANGE.match(header.strip()) if header else None
    if match is None or (not match.group(1) and not match.group(2)):
        return None
    if match.group(1):
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else size - 1
    else:
        start = max(0, size - int(match.group(2)))
        end = size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        raise _UnsatisfiableRangeError
    return start, end


def bytes_response(request: Request, data: bytes, media_type: str) -> Response:
    size = len(data)
    base = {**NO_STORE, "Accept-Ranges": "bytes"}
    try:
        span = _byte_range(request, size)
    except _UnsatisfiableRangeError:
        return Response(status_code=416, headers={**base, "Content-Range": f"bytes */{size}"})
    if span is None:
        return Response(data, media_type=media_type, headers=base)
    start, end = span
    return Response(
        data[start : end + 1],
        status_code=206,
        media_type=media_type,
        headers={**base, "Content-Range": f"bytes {start}-{end}/{size}"},
    )


def _stream_fd(opened: OpenedFile, start: int, end: int) -> Iterator[bytes]:
    try:
        offset = start
        while offset <= end:
            chunk = opened.pread(min(_READ, end - offset + 1), offset)
            if not chunk:
                break
            offset += len(chunk)
            yield chunk
    finally:
        os.close(opened.fd)


def range_response(
    request: Request,
    size: int,
    media_type: str,
    body: Callable[[int, int], Iterator[bytes]],
    on_refused: Callable[[], None] = lambda: None,
) -> Response:
    base = {**NO_STORE, "Accept-Ranges": "bytes"}
    try:
        span = _byte_range(request, size)
    except _UnsatisfiableRangeError:
        on_refused()
        return Response(status_code=416, headers={**base, "Content-Range": f"bytes */{size}"})
    if span is None:
        start, end, status = 0, size - 1, 200
        headers = {**base, "Content-Length": str(size)}
    else:
        start, end = span
        status = 206
        headers = {**base, "Content-Length": str(end - start + 1), "Content-Range": f"bytes {start}-{end}/{size}"}
    return StreamingResponse(body(start, end), status_code=status, media_type=media_type, headers=headers)


def fd_response(request: Request, opened: OpenedFile, media_type: str) -> Response:
    return range_response(
        request,
        opened.size,
        media_type,
        lambda start, end: _stream_fd(opened, start, end),
        lambda: os.close(opened.fd),
    )
