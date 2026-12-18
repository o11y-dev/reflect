-- Retain lineage while projecting only operations with attributable results.
CREATE TABLE wrapped_invocations (
  parent_call_id TEXT NOT NULL REFERENCES tool_calls(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  tool_name TEXT NOT NULL,
  status TEXT NOT NULL,
  attrs TEXT NOT NULL,
  input_hash TEXT NOT NULL,
  input_preview TEXT,
  output_preview TEXT,
  native_call_id TEXT REFERENCES tool_calls(id) ON DELETE SET NULL,
  PRIMARY KEY(parent_call_id, ordinal)
) WITHOUT ROWID;
CREATE INDEX idx_wrapped_native ON wrapped_invocations(native_call_id) WHERE native_call_id IS NOT NULL;

CREATE TABLE broker_invocation_parents (
  child_call_id TEXT PRIMARY KEY REFERENCES tool_calls(id) ON DELETE CASCADE,
  parent_call_id TEXT NOT NULL REFERENCES tool_calls(id) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX idx_broker_parent ON broker_invocation_parents(parent_call_id);

CREATE VIEW tool_invocations AS
SELECT CASE WHEN w.ordinal IS NULL THEN t.id ELSE t.id || ':invocation:' || w.ordinal END AS id,
       t.id AS source_call_id,t.step_id, t.session_id, coalesce(w.tool_name,t.tool_name) AS tool_name,
       coalesce(w.status,t.status) AS status, coalesce(w.attrs,t.raw_attrs_json) AS raw_attrs_json,
       coalesce(w.input_hash,t.input_hash) AS input_hash,
       CASE WHEN w.ordinal IS NULL THEN t.input_preview_redacted ELSE w.input_preview END AS input_preview_redacted,
       CASE WHEN w.ordinal IS NULL THEN t.output_preview_redacted ELSE w.output_preview END AS output_preview_redacted,
       CASE WHEN w.ordinal IS NULL THEN t.error_type END AS error_type,
       t.created_at,t.updated_at,coalesce(w.parent_call_id,b.parent_call_id) AS parent_call_id,w.ordinal AS wrapper_index,
       CASE WHEN w.ordinal IS NULL THEN t.tool_type END AS tool_type,
       CASE WHEN w.ordinal IS NULL THEN t.output_hash END AS output_hash,
       CASE WHEN w.ordinal IS NULL THEN t.duration_ms END AS duration_ms,
       CASE WHEN w.ordinal IS NULL THEN t.error_message_redacted END AS error_message_redacted,
       w.native_call_id
FROM tool_calls t LEFT JOIN wrapped_invocations w ON w.parent_call_id=t.id
LEFT JOIN broker_invocation_parents b ON b.child_call_id=t.id
WHERE (w.ordinal IS NOT NULL OR NOT EXISTS (
  SELECT 1 FROM broker_invocation_parents owner WHERE owner.parent_call_id=t.id
)) AND NOT EXISTS (SELECT 1 FROM wrapped_invocations linked WHERE linked.native_call_id=t.id);

INSERT INTO pending_refresh(phase,session_id,revision,deferred)
SELECT DISTINCT 'improvements',session_id,'wrapped-invocations-v1',0 FROM tool_calls
WHERE tool_name IN ('exec','functions.exec','functions__exec')
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,deferred=0;
