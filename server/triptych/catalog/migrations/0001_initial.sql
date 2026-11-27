CREATE TABLE setting (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE local_folder (
    id INTEGER PRIMARY KEY,
    host_path TEXT NOT NULL UNIQUE,
    read_only INTEGER NOT NULL DEFAULT 0,
    tags_location TEXT NOT NULL DEFAULT 'folder' CHECK (tags_location IN ('folder', 'central')),
    state TEXT NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'scanning', 'ready', 'unavailable')),
    added_at INTEGER NOT NULL,
    last_scan_at INTEGER
);

CREATE TABLE folder_key (
    salt TEXT PRIMARY KEY,
    key BLOB NOT NULL
);

CREATE TABLE folder (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('local', 'drive')),
    local_folder_id INTEGER REFERENCES local_folder (id) ON DELETE CASCADE,
    drive_folder_id TEXT,
    parent_id INTEGER REFERENCES folder (id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    important INTEGER NOT NULL DEFAULT 0,
    seen_scan INTEGER NOT NULL DEFAULT 0,
    UNIQUE (local_folder_id, rel_path),
    UNIQUE (drive_folder_id)
);
CREATE INDEX folder_parent ON folder (parent_id, name_key);

CREATE TABLE media (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('local', 'drive')),
    local_folder_id INTEGER REFERENCES local_folder (id) ON DELETE CASCADE,
    folder_id INTEGER REFERENCES folder (id) ON DELETE SET NULL,
    drive_file_id TEXT UNIQUE,
    sync_state TEXT CHECK (sync_state IN ('cloud', 'cached', 'pinned')),
    important INTEGER NOT NULL DEFAULT 0,
    important_effective INTEGER NOT NULL DEFAULT 0,
    important_reason TEXT,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    content_hash TEXT,
    type TEXT NOT NULL CHECK (type IN ('image', 'video', 'zip', 'other')),
    ext TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    duration_ms INTEGER,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mtime INTEGER NOT NULL,
    taken_at INTEGER,
    camera TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ok', 'error', 'missing')),
    error TEXT,
    tag_count INTEGER NOT NULL DEFAULT 0,
    last_opened_at INTEGER,
    seen_scan INTEGER NOT NULL DEFAULT 0,
    aspect REAL GENERATED ALWAYS AS (CASE WHEN height > 0 THEN CAST(width AS REAL) / height END) VIRTUAL,
    pixels INTEGER GENERATED ALWAYS AS (width * height) VIRTUAL,
    taken_sort INTEGER GENERATED ALWAYS AS (COALESCE(taken_at, mtime)) VIRTUAL,
    type_rank INTEGER GENERATED ALWAYS AS (CASE type WHEN 'image' THEN 0 WHEN 'video' THEN 1 WHEN 'zip' THEN 2 ELSE 3 END) VIRTUAL,
    UNIQUE (local_folder_id, rel_path)
);
CREATE INDEX media_folder_name ON media (folder_id, name_key);
CREATE INDEX media_name ON media (name_key);
CREATE INDEX media_type ON media (type_rank, ext, name_key);
CREATE INDEX media_mtime ON media (mtime);
CREATE INDEX media_size ON media (size_bytes);
CREATE INDEX media_duration ON media (duration_ms);
CREATE INDEX media_pixels ON media (pixels);
CREATE INDEX media_aspect ON media (aspect);
CREATE INDEX media_tag_count ON media (tag_count);
CREATE INDEX media_taken ON media (taken_sort);
CREATE INDEX media_important ON media (important_effective);
CREATE INDEX media_hash ON media (content_hash, size_bytes);
CREATE INDEX media_status ON media (status);
CREATE INDEX media_opened ON media (last_opened_at);

CREATE VIRTUAL TABLE media_fts USING fts5 (
    name,
    rel_path,
    content = 'media',
    content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TRIGGER media_fts_insert AFTER INSERT ON media BEGIN
    INSERT INTO media_fts (rowid, name, rel_path) VALUES (new.id, new.name, new.rel_path);
END;
CREATE TRIGGER media_fts_delete AFTER DELETE ON media BEGIN
    INSERT INTO media_fts (media_fts, rowid, name, rel_path) VALUES ('delete', old.id, old.name, old.rel_path);
END;
CREATE TRIGGER media_fts_update AFTER UPDATE OF name, rel_path ON media BEGIN
    INSERT INTO media_fts (media_fts, rowid, name, rel_path) VALUES ('delete', old.id, old.name, old.rel_path);
    INSERT INTO media_fts (rowid, name, rel_path) VALUES (new.id, new.name, new.rel_path);
END;

CREATE TABLE tag_group (
    id INTEGER PRIMARY KEY,
    parent_id INTEGER REFERENCES tag_group (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT,
    exclusive INTEGER NOT NULL DEFAULT 0,
    implies_important INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    UNIQUE (parent_id, name)
);

CREATE TABLE tag (
    id INTEGER PRIMARY KEY,
    group_id INTEGER REFERENCES tag_group (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT,
    pinned_slot INTEGER UNIQUE CHECK (pinned_slot BETWEEN 1 AND 9),
    implies_important INTEGER NOT NULL DEFAULT 0,
    UNIQUE (group_id, name)
);

CREATE TABLE media_tag (
    media_id INTEGER NOT NULL REFERENCES media (id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tag (id) ON DELETE CASCADE,
    PRIMARY KEY (media_id, tag_id)
) WITHOUT ROWID;
CREATE INDEX media_tag_by_tag ON media_tag (tag_id, media_id);
CREATE TRIGGER media_tag_count_insert AFTER INSERT ON media_tag BEGIN
    UPDATE media SET tag_count = tag_count + 1 WHERE id = new.media_id;
END;
CREATE TRIGGER media_tag_count_delete AFTER DELETE ON media_tag BEGIN
    UPDATE media SET tag_count = tag_count - 1 WHERE id = old.media_id;
END;

CREATE TABLE asset (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL REFERENCES media (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('thumb', 'reel', 'display')),
    blob_id TEXT NOT NULL UNIQUE,
    bytes INTEGER NOT NULL,
    meta TEXT,
    source_mtime INTEGER NOT NULL,
    source_size INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (media_id, kind)
);
