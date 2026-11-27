from __future__ import annotations

import re

from fastapi import Request
from fastapi.responses import Response

NO_STORE = {"Cache-Control": "no-store"}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def bytes_response(request: Request, data: bytes, media_type: str) -> Response:
    size = len(data)
    header = request.headers.get("range")
    match = _RANGE.match(header.strip()) if header else None
    base = {**NO_STORE, "Accept-Ranges": "bytes"}
    if match is None or (not match.group(1) and not match.group(2)):
        return Response(data, media_type=media_type, headers=base)
    if match.group(1):
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else size - 1
    else:
        start = max(0, size - int(match.group(2)))
        end = size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        return Response(status_code=416, headers={**base, "Content-Range": f"bytes */{size}"})
    return Response(
        data[start : end + 1],
        status_code=206,
        media_type=media_type,
        headers={**base, "Content-Range": f"bytes {start}-{end}/{size}"},
    )
