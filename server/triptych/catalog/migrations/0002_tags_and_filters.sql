CREATE TABLE action_log (
    id INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    media_id INTEGER REFERENCES media (id) ON DELETE SET NULL,
    folder_id INTEGER REFERENCES folder (id) ON DELETE SET NULL,
    action TEXT NOT NULL CHECK (action IN ('tag', 'untag', 'bulk_tag', 'important', 'rename', 'move', 'copy', 'trash', 'new_folder', 'extract', 'upload', 'project_edit')),
    before_state TEXT,
    after_state TEXT,
    at INTEGER NOT NULL,
    undone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX action_log_batch ON action_log (batch_id);
CREATE INDEX action_log_media ON action_log (media_id);
CREATE INDEX action_log_at ON action_log (at);

CREATE TABLE saved_view (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    sort TEXT NOT NULL DEFAULT 'name',
    desc INTEGER NOT NULL DEFAULT 0,
    filter_rule TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX saved_view_name ON saved_view (name);
