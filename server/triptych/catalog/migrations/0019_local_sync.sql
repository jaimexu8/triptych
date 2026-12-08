ALTER TABLE drive_state ADD COLUMN sync_mode TEXT NOT NULL DEFAULT 'remote'
    CHECK (sync_mode IN ('remote', 'selected', 'everything'));
ALTER TABLE drive_state ADD COLUMN sync_favorites INTEGER NOT NULL DEFAULT 0;
ALTER TABLE drive_state ADD COLUMN sync_tags TEXT NOT NULL DEFAULT '[]';
ALTER TABLE drive_state ADD COLUMN sync_include_archive INTEGER NOT NULL DEFAULT 0;
ALTER TABLE drive_state ADD COLUMN sync_paused INTEGER NOT NULL DEFAULT 0;
UPDATE drive_state
SET sync_mode = 'everything',
    sync_include_archive = 1,
    pinned_folders = (SELECT json_group_array(j.value) FROM json_each(drive_state.pinned_folders) j WHERE j.value != '*')
WHERE pinned_folders IS NOT NULL AND EXISTS (SELECT 1 FROM json_each(drive_state.pinned_folders) j WHERE j.value = '*');
CREATE INDEX media_sync_pending ON media (sync_state, blob_id) WHERE source = 'drive';
ALTER TABLE export_job ADD COLUMN stage TEXT;
