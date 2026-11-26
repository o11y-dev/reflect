-- Replay previously retained native usage even if the original file is gone.
-- The canonical step and call are rebuilt from exactly the same raw event ID.
CREATE TEMP TABLE codex_usage_replay AS
SELECT id, reflect_stable_id('step',id) AS step_id, attrs_json FROM raw_events
WHERE source_type='native_session' AND normalized_status='ok'
  AND event_type='gen_ai.client.hook.Usage'
  AND json_extract(attrs_json,'$."gen_ai.client.name"')='codex'
  AND json_extract(attrs_json,'$."reflect.usage.enrichment_only"')=1
  AND COALESCE(json_extract(attrs_json,'$."gen_ai.usage.input_tokens"'),
               json_extract(attrs_json,'$."gen_ai.usage.output_tokens"'),
               json_extract(attrs_json,'$."gen_ai.usage.cache_read.input_tokens"'),
               json_extract(attrs_json,'$."gen_ai.usage.cache_creation.input_tokens"'),
               json_extract(attrs_json,'$."gen_ai.usage.reasoning_output_tokens"')) IS NOT NULL;
UPDATE steps SET raw_attrs_json=r.attrs_json,type='llm_call'
FROM codex_usage_replay r WHERE steps.id=r.step_id;
UPDATE raw_events SET normalized_status='pending' WHERE id IN (SELECT id FROM codex_usage_replay);
DROP TABLE codex_usage_replay;

-- Native-first capture could also accumulate telemetry arriving after normalization.
INSERT INTO pending_refresh(phase,session_id,revision,full_scope,deferred)
SELECT 'canonical',s.id,'codex-usage-v1',1,0 FROM sessions s JOIN agents a ON a.id=s.agent_id
WHERE a.name='codex' AND EXISTS (
    SELECT 1 FROM llm_calls lc JOIN steps st ON st.id=lc.step_id
    WHERE lc.session_id=s.id AND st.origin_kind IN ('native_session','native_otlp_log')
) AND (SELECT COUNT(DISTINCT st.origin_kind) FROM llm_calls lc JOIN steps st ON st.id=lc.step_id
       WHERE lc.session_id=s.id)>1
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,full_scope=1,deferred=0;
