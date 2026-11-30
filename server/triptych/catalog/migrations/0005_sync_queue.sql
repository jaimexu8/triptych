CREATE TABLE sync_queue (
    id INTEGER PRIMARY KEY,
    op TEXT NOT NULL CHECK (op IN ('rename', 'move', 'trash', 'untrash', 'new_folder', 'copy', 'props')),
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX sync_queue_status ON sync_queue (status, id);

CREATE TABLE drive_alias (
    pending_id TEXT PRIMARY KEY,
    drive_id TEXT NOT NULL
);
