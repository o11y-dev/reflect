-- Keep compact metadata in scalar TEXT expression indexes. Older SQLite JSON
-- expressions can select an index yet still reread the wide payload column.
DROP INDEX idx_steps_measurement_times;
CREATE INDEX idx_steps_measurement_times ON steps(
  session_id, CAST(COALESCE(json_extract(raw_attrs_json,'$."reflect.time.provenance"'),'observed') AS TEXT),
  started_at, ended_at, id, type, summary,
  CAST(json_object('gen_ai.client.turn_id',json_extract(raw_attrs_json,'$."gen_ai.client.turn_id"'),
    'gen_ai.client.generation_id',json_extract(raw_attrs_json,'$."gen_ai.client.generation_id"'),
    'gen_ai.client.hook.event',json_extract(raw_attrs_json,'$."gen_ai.client.hook.event"')) AS TEXT)
);

DROP INDEX idx_tool_calls_measurement_facts;
CREATE INDEX idx_tool_calls_measurement_facts ON tool_calls(
  session_id,logical_call_id,status,output_hash,
  CAST(json_extract(raw_attrs_json,'$."reflect.tool.identity_provenance"','$."reflect.tool.terminal"','$."gen_ai.client.hook.event"','$."process.exit.code"','$."gen_ai.client.turn_id"','$."turn.id"','$."turn_id"','$."generation.id"','$."gen_ai.client.generation_id"') AS TEXT)
);

-- Match all current usage projection fields, including interval time/model
-- provenance and reasoning usage; the old projection omitted those keys.
DROP INDEX idx_llm_calls_measurement_facts;
CREATE INDEX idx_llm_calls_measurement_facts ON llm_calls(
  session_id,id,step_id,provider,request_model,response_model,input_tokens,output_tokens,cache_read_input_tokens,cache_creation_input_tokens,reasoning_output_tokens,estimated_cost_usd,
  CAST(json_extract(raw_attrs_json,'$."reflect.time.provenance"','$."reflect.usage.time_provenance"','$."gen_ai.request.id"','$."reflect.usage.identity"','$."reflect.usage.input_semantics"','$."reflect.usage.grain"','$."reflect.token.source"','$."reflect.cost.source"','$."reflect.cost.breakdown"','$."reflect.model.provenance"','$."gen_ai.request.model_source"','$."gen_ai.usage.input_tokens"','$."gen_ai.usage.output_tokens"','$."gen_ai.usage.reasoning_output_tokens"','$."gen_ai.usage.cache_read.input_tokens"','$."hook.cache_read_tokens"','$."gen_ai.usage.cache_creation.input_tokens"','$."hook.cache_write_tokens"','$."gen_ai.request.mode"','$."gen_ai.client.requested_mode"','$."gen_ai.client.turn_id"','$."turn.id"','$."turn_id"','$."generation.id"','$."gen_ai.client.generation_id"') AS TEXT)
);
