-- Keep interactive skill counters independent of captured payload size.
ALTER TABLE tool_calls ADD COLUMN invoked_skill_name TEXT;
ALTER TABLE wrapped_invocations ADD COLUMN invoked_skill_name TEXT;
CREATE INDEX idx_tool_calls_invoked_skill ON tool_calls(session_id,invoked_skill_name,id)
WHERE invoked_skill_name IS NOT NULL;

DROP VIEW tool_invocations;
CREATE VIEW tool_invocations AS
SELECT CASE WHEN w.ordinal IS NULL THEN t.id ELSE t.id || ':invocation:' || w.ordinal END AS id,
       t.id AS source_call_id,t.step_id,t.session_id,coalesce(w.tool_name,t.tool_name) AS tool_name,
       coalesce(w.status,t.status) AS status,coalesce(w.attrs,t.raw_attrs_json) AS raw_attrs_json,
       coalesce(w.input_hash,t.input_hash) AS input_hash,
       CASE WHEN w.ordinal IS NULL THEN t.input_preview_redacted ELSE w.input_preview END AS input_preview_redacted,
       CASE WHEN w.ordinal IS NULL THEN t.output_preview_redacted ELSE w.output_preview END AS output_preview_redacted,
       CASE WHEN w.ordinal IS NULL THEN t.error_type END AS error_type,
       t.created_at,t.updated_at,coalesce(w.parent_call_id,b.parent_call_id) AS parent_call_id,w.ordinal AS wrapper_index,
       CASE WHEN w.ordinal IS NULL THEN t.tool_type END AS tool_type,
       CASE WHEN w.ordinal IS NULL THEN t.output_hash END AS output_hash,
       CASE WHEN w.ordinal IS NULL THEN t.duration_ms END AS duration_ms,
       CASE WHEN w.ordinal IS NULL THEN t.error_message_redacted END AS error_message_redacted,
       w.native_call_id,
       CASE WHEN w.ordinal IS NULL THEN t.invoked_skill_name ELSE w.invoked_skill_name END AS invoked_skill_name
FROM tool_calls t LEFT JOIN wrapped_invocations w ON w.parent_call_id=t.id
LEFT JOIN broker_invocation_parents b ON b.child_call_id=t.id
WHERE (w.ordinal IS NOT NULL OR NOT EXISTS (
  SELECT 1 FROM broker_invocation_parents owner WHERE owner.parent_call_id=t.id
)) AND NOT EXISTS (SELECT 1 FROM wrapped_invocations linked WHERE linked.native_call_id=t.id);

-- Resolved invocation lookups share canonical source identity with named calls.
CREATE INDEX IF NOT EXISTS idx_skill_usage_invoked_call ON skill_usage(
  session_id,
  json_extract(evidence_json, '$.tool_call_id'),
  COALESCE(json_extract(evidence_json, '$.invocation_index'), -1)
) WHERE state='observed' AND json_extract(evidence_json, '$.relationship')='invoked';
