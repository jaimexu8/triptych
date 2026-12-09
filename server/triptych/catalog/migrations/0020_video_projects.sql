ALTER TABLE project ADD COLUMN kind TEXT NOT NULL DEFAULT 'slides' CHECK (kind IN ('video', 'slides'));
CREATE TABLE clip (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    panel_id INTEGER NOT NULL REFERENCES panel (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    media_id INTEGER REFERENCES media (id) ON DELETE SET NULL,
    in_point REAL NOT NULL DEFAULT 0.0 CHECK (in_point >= 0.0),
    out_point REAL CHECK (out_point IS NULL OR out_point >= 0.0),
    duration REAL CHECK (duration IS NULL OR duration > 0.0),
    muted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX clip_panel ON clip (panel_id, position);
CREATE INDEX clip_media ON clip (media_id);
ALTER TABLE export_job ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0;
CREATE TABLE sync_queue_v20 (
    id INTEGER PRIMARY KEY,
    op TEXT NOT NULL CHECK (
        op IN ('rename', 'move', 'trash', 'untrash', 'new_folder', 'copy', 'props', 'appdata', 'upload', 'log')
    ),
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at INTEGER NOT NULL
);
INSERT INTO sync_queue_v20 SELECT * FROM sync_queue;
DROP TABLE sync_queue;
ALTER TABLE sync_queue_v20 RENAME TO sync_queue;
CREATE INDEX sync_queue_status ON sync_queue (status, id);
