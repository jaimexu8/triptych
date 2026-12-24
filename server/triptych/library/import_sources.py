from __future__ import annotations

import hashlib
from urllib.parse import urlsplit

from triptych.catalog.db import Connection, transaction
from triptych.media.formats import classify


def url_hash(url: str) -> str:
    parts = urlsplit(url)
    if classify(parts.path) is not None:
        parts = parts._replace(query="")
    return hashlib.sha256(parts._replace(fragment="").geturl().encode()).hexdigest()


def remember(conn: Connection, url: str, media_id: int) -> None:
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO import_source (url_hash, content_hash, size_bytes)
            SELECT ?, content_hash, size_bytes FROM media WHERE id = ? AND content_hash IS NOT NULL
            ON CONFLICT (url_hash) DO UPDATE SET
                content_hash = excluded.content_hash, size_bytes = excluded.size_bytes
            """,
            (url_hash(url), media_id),
        )


def in_library(conn: Connection, url: str) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM import_source s
        JOIN media m ON m.content_hash = s.content_hash AND m.size_bytes = s.size_bytes AND m.status != 'missing'
        WHERE s.url_hash = ? LIMIT 1
        """,
        (url_hash(url),),
    ).fetchone()
    return row is not None
