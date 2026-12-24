CREATE TABLE import_source (
    url_hash TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    size_bytes INTEGER NOT NULL
);
