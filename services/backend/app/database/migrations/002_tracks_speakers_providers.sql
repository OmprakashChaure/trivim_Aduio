BEGIN;
CREATE TABLE IF NOT EXISTS recording_tracks(id TEXT PRIMARY KEY,recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,source_type TEXT NOT NULL CHECK(source_type IN ('microphone','system','mixed')),media_path TEXT NOT NULL,sample_rate INTEGER,channels INTEGER,start_offset_ms INTEGER NOT NULL DEFAULT 0,duration_ms INTEGER,codec TEXT);
CREATE INDEX IF NOT EXISTS idx_tracks_recording ON recording_tracks(recording_id);
CREATE TABLE IF NOT EXISTS speakers(id TEXT PRIMARY KEY,transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,provider_speaker_ref TEXT,display_name TEXT,metadata_json TEXT);
CREATE INDEX IF NOT EXISTS idx_speakers_transcript ON speakers(transcript_id);
CREATE TABLE IF NOT EXISTS provider_configs(provider_key TEXT PRIMARY KEY,enabled INTEGER NOT NULL DEFAULT 0,default_file_model TEXT,default_stream_model TEXT,settings_json TEXT NOT NULL DEFAULT '{}');
INSERT INTO schema_migrations(version) VALUES (2);
COMMIT;
