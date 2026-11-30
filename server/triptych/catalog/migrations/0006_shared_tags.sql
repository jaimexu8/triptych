ALTER TABLE tag ADD COLUMN uid TEXT;
ALTER TABLE tag ADD COLUMN published INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tag_group ADD COLUMN uid TEXT;
ALTER TABLE tag_group ADD COLUMN published INTEGER NOT NULL DEFAULT 0;
ALTER TABLE saved_view ADD COLUMN uid TEXT;
ALTER TABLE saved_view ADD COLUMN published INTEGER NOT NULL DEFAULT 0;
UPDATE tag SET uid = lower(hex(randomblob(5)));
UPDATE tag_group SET uid = lower(hex(randomblob(5)));
UPDATE saved_view SET uid = lower(hex(randomblob(5)));
CREATE UNIQUE INDEX tag_uid ON tag (uid);
CREATE UNIQUE INDEX tag_group_uid ON tag_group (uid);
CREATE UNIQUE INDEX saved_view_uid ON saved_view (uid);

CREATE TABLE sync_queue_v6 (
    id INTEGER PRIMARY KEY,
    op TEXT NOT NULL CHECK (op IN ('rename', 'move', 'trash', 'untrash', 'new_folder', 'copy', 'props', 'appdata')),
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at INTEGER NOT NULL
);
INSERT INTO sync_queue_v6 SELECT * FROM sync_queue;
DROP TABLE sync_queue;
ALTER TABLE sync_queue_v6 RENAME TO sync_queue;
CREATE INDEX sync_queue_status ON sync_queue (status, id);
