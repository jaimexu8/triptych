CREATE TABLE warm_state (
    media_id INTEGER PRIMARY KEY REFERENCES media (id) ON DELETE CASCADE,
    thumb_ready INTEGER NOT NULL DEFAULT 0,
    reel_ready INTEGER NOT NULL DEFAULT 0,
    preview_ready INTEGER NOT NULL DEFAULT 0,
    protected INTEGER NOT NULL DEFAULT 0,
    checked_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX warm_state_protected ON warm_state (protected);

ALTER TABLE drive_state ADD COLUMN pinned_folders TEXT;
ALTER TABLE drive_state ADD COLUMN cache_limit_bytes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE drive_state ADD COLUMN keep_important_offline INTEGER NOT NULL DEFAULT 0;
ALTER TABLE media ADD COLUMN blob_id TEXT;
CREATE INDEX media_blob ON media (blob_id);
