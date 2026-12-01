-- Rebuilt as *_new then renamed: foreign_keys stays ON in this transaction, so dropping a parent first would cascade.
CREATE TABLE project_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 1920,
    height INTEGER NOT NULL DEFAULT 1080,
    bg_color TEXT NOT NULL DEFAULT '#000000',
    gap INTEGER NOT NULL DEFAULT 8,
    margin INTEGER NOT NULL DEFAULT 16,
    default_fit TEXT NOT NULL DEFAULT 'cover' CHECK (default_fit IN ('cover', 'contain')),
    default_image_duration REAL NOT NULL DEFAULT 5.0,
    crossfade REAL NOT NULL DEFAULT 0.0 CHECK (crossfade BETWEEN 0.0 AND 1.0),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    drive_file_id TEXT
);
INSERT INTO project_new (
    id, name, width, height, bg_color, gap, margin, default_fit, default_image_duration, crossfade,
    created_at, updated_at, drive_file_id
)
SELECT
    id, name, width, height, bg_color, gap, margin, default_fit, default_image_duration,
    min(max(crossfade, 0.0), 1.0),
    CASE WHEN created_at < 1000000000000 THEN created_at * 1000 ELSE created_at END,
    CASE WHEN updated_at < 1000000000000 THEN updated_at * 1000 ELSE updated_at END,
    drive_file_id
FROM project;

CREATE TABLE slide_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project_new (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    layout_preset TEXT NOT NULL DEFAULT 'row-3',
    custom_layout_json TEXT,
    duration_override REAL,
    UNIQUE (project_id, position)
);
INSERT INTO slide_new (id, project_id, position, layout_preset, custom_layout_json, duration_override)
SELECT
    id, project_id,
    row_number() OVER (PARTITION BY project_id ORDER BY position, id) - 1,
    layout_preset, custom_layout_json, duration_override
FROM slide;

CREATE TABLE panel_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slide_id INTEGER NOT NULL REFERENCES slide_new (id) ON DELETE CASCADE,
    panel_index INTEGER NOT NULL CHECK (panel_index >= 0),
    media_id INTEGER REFERENCES media (id) ON DELETE SET NULL,
    fit TEXT CHECK (fit IS NULL OR fit IN ('cover', 'contain')),
    focal_x REAL NOT NULL DEFAULT 0.5 CHECK (focal_x BETWEEN 0.0 AND 1.0),
    focal_y REAL NOT NULL DEFAULT 0.5 CHECK (focal_y BETWEEN 0.0 AND 1.0),
    in_point REAL,
    out_point REAL,
    loop INTEGER NOT NULL DEFAULT 1,
    unmuted INTEGER NOT NULL DEFAULT 0,
    locked INTEGER NOT NULL DEFAULT 0,
    rule TEXT,
    pick_order TEXT NOT NULL DEFAULT 'random' CHECK (pick_order IN ('random', 'name', 'date', 'duration')),
    manual_pick INTEGER NOT NULL DEFAULT 0,
    UNIQUE (slide_id, panel_index)
);
INSERT INTO panel_new (
    id, slide_id, panel_index, media_id, fit, focal_x, focal_y, in_point, out_point,
    loop, unmuted, locked, rule, pick_order, manual_pick
)
SELECT
    id, slide_id,
    row_number() OVER (PARTITION BY slide_id ORDER BY panel_index, id) - 1,
    media_id, fit,
    min(max(focal_x, 0.0), 1.0),
    min(max(focal_y, 0.0), 1.0),
    in_point, out_point, loop, unmuted, locked, rule,
    CASE WHEN pick_order IN ('random', 'name', 'date', 'duration') THEN pick_order ELSE 'random' END,
    manual_pick
FROM panel;

CREATE TABLE slide_tray_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slide_id INTEGER NOT NULL REFERENCES slide_new (id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0)
);
INSERT INTO slide_tray_new (id, slide_id, media_id, position)
SELECT id, slide_id, media_id, row_number() OVER (PARTITION BY slide_id ORDER BY position, id) - 1
FROM slide_tray;

CREATE TABLE export_job_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project_new (id) ON DELETE CASCADE,
    format TEXT NOT NULL,
    settings_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    progress REAL NOT NULL DEFAULT 0.0,
    output_path TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
INSERT INTO export_job_new SELECT * FROM export_job;

DELETE FROM sqlite_sequence WHERE name IN ('project_new', 'slide_new', 'panel_new', 'slide_tray_new', 'export_job_new');
INSERT INTO sqlite_sequence (name, seq)
SELECT name || '_new', seq FROM sqlite_sequence WHERE name IN ('project', 'slide', 'panel', 'slide_tray', 'export_job');

DROP TABLE panel;
DROP TABLE slide_tray;
DROP TABLE export_job;
DROP TABLE slide;
DROP TABLE project;

ALTER TABLE project_new RENAME TO project;
ALTER TABLE slide_new RENAME TO slide;
ALTER TABLE panel_new RENAME TO panel;
ALTER TABLE slide_tray_new RENAME TO slide_tray;
ALTER TABLE export_job_new RENAME TO export_job;

CREATE INDEX project_updated ON project (updated_at DESC);
CREATE INDEX panel_media ON panel (media_id);
CREATE INDEX slide_tray_pos ON slide_tray (slide_id, position);
CREATE INDEX slide_tray_media ON slide_tray (media_id);
CREATE INDEX export_project ON export_job (project_id, created_at DESC);
CREATE INDEX export_status ON export_job (status);

UPDATE custom_layout SET created_at = created_at * 1000 WHERE created_at < 1000000000000;
