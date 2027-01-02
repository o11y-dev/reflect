-- Repair saved workspace assignments from retained canonical attributes, without
-- invalidating source checkpoints or replaying native archives. Normalization
-- acknowledges this queue with each committed maintenance batch.
CREATE TABLE IF NOT EXISTS project_repair_queue (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE
);
INSERT OR IGNORE INTO project_repair_queue(session_id)
SELECT id FROM sessions WHERE workspace_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_evidence_vcs_repository_time ON evidence(
  CAST(json_extract(raw_json,'$.repository') AS TEXT),
  julianday(json_extract(raw_json,'$.observed_at')), id
) WHERE kind='vcs_operation' AND json_valid(raw_json);

CREATE INDEX IF NOT EXISTS idx_evidence_vcs_url_time ON evidence(
  CAST(json_extract(raw_json,'$.artifact_url') AS TEXT),
  julianday(json_extract(raw_json,'$.observed_at')), id
) WHERE kind='vcs_operation' AND json_valid(raw_json);
