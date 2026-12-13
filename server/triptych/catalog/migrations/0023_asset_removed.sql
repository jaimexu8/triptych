CREATE TABLE asset_removed (blob_id TEXT PRIMARY KEY);
CREATE TRIGGER asset_removed_on_delete AFTER DELETE ON asset BEGIN
    INSERT OR IGNORE INTO asset_removed (blob_id) VALUES (OLD.blob_id);
END;
CREATE TRIGGER asset_removed_on_replace AFTER UPDATE OF blob_id ON asset WHEN OLD.blob_id != NEW.blob_id BEGIN
    INSERT OR IGNORE INTO asset_removed (blob_id) VALUES (OLD.blob_id);
END;
