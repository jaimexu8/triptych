CREATE TABLE asset_new (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL REFERENCES media (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('thumb', 'reel', 'display', 'proxy')),
    blob_id TEXT NOT NULL UNIQUE,
    bytes INTEGER NOT NULL,
    meta TEXT,
    source_mtime INTEGER NOT NULL,
    source_size INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (media_id, kind)
);
INSERT INTO asset_new (id, media_id, kind, blob_id, bytes, meta, source_mtime, source_size, created_at)
SELECT id, media_id, kind, blob_id, bytes, meta, source_mtime, source_size, created_at FROM asset;
DROP TABLE asset;
ALTER TABLE asset_new RENAME TO asset;
