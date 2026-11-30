CREATE TABLE project (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 1920,
    height INTEGER NOT NULL DEFAULT 1080,
    bg_color TEXT NOT NULL DEFAULT '#000000',
    gap INTEGER NOT NULL DEFAULT 8,
    margin INTEGER NOT NULL DEFAULT 16,
    default_fit TEXT NOT NULL DEFAULT 'cover' CHECK (default_fit IN ('cover', 'contain')),
    default_image_duration REAL NOT NULL DEFAULT 5.0,
    crossfade REAL NOT NULL DEFAULT 0.0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    drive_file_id TEXT
);
CREATE INDEX project_updated ON project (updated_at DESC);

CREATE TABLE slide (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES project (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    layout_preset TEXT NOT NULL DEFAULT 'row-3',
    custom_layout_json TEXT,
    duration_override REAL
);
CREATE INDEX slide_project_pos ON slide (project_id, position);

CREATE TABLE panel (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slide_id INTEGER NOT NULL REFERENCES slide (id) ON DELETE CASCADE,
    panel_index INTEGER NOT NULL,
    media_id INTEGER REFERENCES media (id) ON DELETE SET NULL,
    fit TEXT CHECK (fit IS NULL OR fit IN ('cover', 'contain')),
    focal_x REAL NOT NULL DEFAULT 0.5,
    focal_y REAL NOT NULL DEFAULT 0.5,
    in_point REAL,
    out_point REAL,
    loop INTEGER NOT NULL DEFAULT 1,
    unmuted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX panel_slide_idx ON panel (slide_id, panel_index);
CREATE INDEX panel_media ON panel (media_id);

CREATE TABLE slide_tray (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slide_id INTEGER NOT NULL REFERENCES slide (id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media (id) ON DELETE CASCADE,
    position INTEGER NOT NULL
);
CREATE INDEX slide_tray_pos ON slide_tray (slide_id, position);

CREATE TABLE custom_layout (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    panels_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
