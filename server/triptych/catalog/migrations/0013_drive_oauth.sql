CREATE TABLE drive_oauth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    client_id TEXT NOT NULL,
    client_secret TEXT NOT NULL,
    token_uri TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    access_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    account TEXT NOT NULL,
    root_folder_id TEXT NOT NULL,
    scopes TEXT NOT NULL
);
