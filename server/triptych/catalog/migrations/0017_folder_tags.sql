CREATE TABLE folder_tag (
    folder_id INTEGER NOT NULL REFERENCES folder (id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tag (id) ON DELETE CASCADE,
    PRIMARY KEY (folder_id, tag_id)
);
CREATE INDEX folder_tag_tag ON folder_tag (tag_id, folder_id);
