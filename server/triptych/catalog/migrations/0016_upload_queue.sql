CREATE TABLE sync_queue_v16 (
    id INTEGER PRIMARY KEY,
    op TEXT NOT NULL CHECK (op IN ('rename', 'move', 'trash', 'untrash', 'new_folder', 'copy', 'props', 'appdata', 'upload')),
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at INTEGER NOT NULL
);
INSERT INTO sync_queue_v16 SELECT * FROM sync_queue;
DROP TABLE sync_queue;
ALTER TABLE sync_queue_v16 RENAME TO sync_queue;
CREATE INDEX sync_queue_status ON sync_queue (status, id);
