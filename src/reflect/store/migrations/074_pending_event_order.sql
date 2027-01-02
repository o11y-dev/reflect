-- Read the next normalization batch in order without sorting the remaining queue.
CREATE INDEX IF NOT EXISTS idx_raw_events_pending_order ON raw_events(normalized_status, observed_at, id)
WHERE normalized_status = 'pending';
