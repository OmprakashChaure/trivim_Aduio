BEGIN;
-- The provider's wording stays in `text`; a user's correction is kept beside it.
ALTER TABLE transcript_segments ADD COLUMN edited_text TEXT;
ALTER TABLE transcript_revisions ADD COLUMN segments_json TEXT;
INSERT INTO schema_migrations(version) VALUES (3);
COMMIT;
