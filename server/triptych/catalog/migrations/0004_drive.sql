CREATE TABLE drive_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    account TEXT,
    root_folder_id TEXT,
    changes_token TEXT,
    indexed_at INTEGER,
    synced_at INTEGER,
    last_error TEXT
);
INSERT INTO drive_state (id) VALUES (1);

ALTER TABLE folder ADD COLUMN drive_parent_id TEXT;
ALTER TABLE media ADD COLUMN drive_parent_id TEXT;
ALTER TABLE media ADD COLUMN has_drive_thumb INTEGER NOT NULL DEFAULT 0;
CREATE INDEX folder_drive_parent ON folder (drive_parent_id);
CREATE INDEX media_drive_parent ON media (drive_parent_id);
