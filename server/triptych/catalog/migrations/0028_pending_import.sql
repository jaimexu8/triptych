CREATE TABLE pending_import (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    addresses TEXT NOT NULL UNIQUE,
    destination TEXT NOT NULL,
    origin TEXT,
    created_at INTEGER NOT NULL
);
