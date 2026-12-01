ALTER TABLE project ADD COLUMN uid TEXT;
ALTER TABLE project ADD COLUMN published INTEGER NOT NULL DEFAULT 0;
UPDATE project SET uid = lower(hex(randomblob(5))) WHERE uid IS NULL;
CREATE UNIQUE INDEX project_uid ON project (uid);
