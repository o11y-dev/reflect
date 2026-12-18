-- Migration 065 validates these candidates with the same parser as ingestion.
CREATE TEMP TABLE template_invocation_candidates AS
SELECT t.id, t.session_id, t.step_id
FROM tool_calls t
WHERE t.tool_name IN ('exec','functions.exec','functions__exec')
  AND NOT EXISTS (SELECT 1 FROM wrapped_invocations w WHERE w.parent_call_id=t.id)
  AND instr(COALESCE(NULLIF(json_extract(t.raw_attrs_json,'$."gen_ai.client.tool.input"'),''),
                     t.input_preview_redacted), char(96)) > 0
  AND COALESCE(NULLIF(json_extract(t.raw_attrs_json,'$."gen_ai.client.tool.output"'),''),
               t.output_preview_redacted) IS NOT NULL;
