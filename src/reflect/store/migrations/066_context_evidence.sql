-- Context is an event, not the last memory seen in a long-lived session.
CREATE TABLE context_exposures (
  id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
  memory_id TEXT REFERENCES memories(id) ON DELETE SET NULL,
  artifact_id TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'memory',
  state TEXT NOT NULL DEFAULT 'observed',
  scope TEXT NOT NULL DEFAULT 'step',
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  step_id TEXT REFERENCES steps(id) ON DELETE CASCADE,
  task_run_id TEXT,
  content_hash TEXT,
  version_hash TEXT,
  capture_state TEXT NOT NULL DEFAULT 'complete',
  source TEXT NOT NULL,
  source_key TEXT NOT NULL DEFAULT '',
  source_event_id TEXT,
  observed_at TEXT NOT NULL,
  time_provenance TEXT NOT NULL DEFAULT 'observed',
  valid_until TEXT,
  legacy_coalesced INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(source_key,session_id,source_event_id)
);
INSERT INTO context_exposures(id,memory_id,artifact_id,kind,state,scope,session_id,step_id,
  content_hash,source,observed_at,legacy_coalesced,created_at,updated_at)
SELECT 'legacy:'||hex(me.memory_id)||':'||hex(me.session_id),me.memory_id,me.memory_id,
  CASE WHEN m.type IN ('agent_instruction','codex_instruction','instruction') THEN 'instruction' ELSE 'memory' END,
  CASE WHEN me.source='reflect_context' THEN 'offered' ELSE 'mentioned' END,
  CASE WHEN me.source='codex_session_context' THEN 'session' ELSE 'step' END,
  me.session_id,me.step_id,me.content_hash,me.source,me.observed_at,1,me.created_at,me.updated_at
FROM memory_exposures me LEFT JOIN memories m ON m.id=me.memory_id;
DROP TABLE memory_exposures;
CREATE INDEX idx_context_session_time ON context_exposures(session_id,observed_at,id);
CREATE INDEX idx_context_memory ON context_exposures(memory_id,session_id);
CREATE INDEX idx_context_step ON context_exposures(step_id);
CREATE INDEX idx_context_task ON context_exposures(task_run_id);

CREATE TABLE context_capture_receipts (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  source_key TEXT NOT NULL,
  declared_scope TEXT NOT NULL,
  decoder_version INTEGER NOT NULL,
  checkpoint TEXT NOT NULL,
  state TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT,
  reason TEXT NOT NULL DEFAULT '',
  UNIQUE(session_id,source_key,declared_scope)
);
CREATE INDEX idx_context_receipts_session ON context_capture_receipts(session_id);
INSERT INTO pending_refresh(phase,session_id,revision,deferred)
SELECT 'improvements',session_id,'context-evidence-v1',0 FROM context_exposures WHERE 1 GROUP BY session_id
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,deferred=0;
INSERT INTO pending_refresh(phase,session_id,revision,deferred)
SELECT 'graph',session_id,'context-evidence-v1',0 FROM context_exposures WHERE 1 GROUP BY session_id
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,deferred=0;
