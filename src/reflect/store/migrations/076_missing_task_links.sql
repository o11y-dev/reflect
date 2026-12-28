-- Reuse the incremental boundary builder. Leave ingestion and linked runs alone.
INSERT INTO pending_refresh(phase,session_id,revision,deferred,full_scope)
SELECT DISTINCT 'improvements',runtime_session_id,'exact-task-receipts',0,1
FROM mcp_task_runs WHERE execution_unit_id IS NULL AND runtime_identity_conflict IS NULL
AND session_linked_at IS NOT NULL AND runtime_session_id IN (SELECT id FROM sessions)
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,deferred=0,full_scope=1;
