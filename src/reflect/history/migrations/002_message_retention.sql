-- Processing time is separate from an unknown native event clock. Existing
-- publications have no per-message indexing clock; begin that fallback window
-- at this migration rather than inventing native event timestamps.
ALTER TABLE messages ADD COLUMN indexed_at TEXT NOT NULL DEFAULT '';
UPDATE messages SET indexed_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE indexed_at='';
