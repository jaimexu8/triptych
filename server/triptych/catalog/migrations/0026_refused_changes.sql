DELETE FROM sync_queue
WHERE status = 'failed'
  AND op NOT IN ('upload', 'new_folder', 'copy')
  AND NOT EXISTS (
      SELECT 1 FROM json_each(sync_queue.payload) j
      WHERE j.key IN ('target', 'parent') AND j.value LIKE 'pending:%'
        AND NOT EXISTS (SELECT 1 FROM drive_alias a WHERE a.pending_id = j.value)
  );
