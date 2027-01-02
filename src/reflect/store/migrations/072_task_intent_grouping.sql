-- Reassess derived grouping once under rule version 3, including acknowledged
-- historical executions. Keep raw source evidence, versions and frozen cohorts.
INSERT INTO pending_refresh(phase,session_id,revision,deferred,full_scope)
SELECT 'improvements', eu.session_id, 'task_intent_grouping_v3', 0, 1
FROM execution_units eu
WHERE EXISTS (SELECT 1 FROM execution_unit_steps eus WHERE eus.execution_unit_id=eu.id)
GROUP BY eu.session_id
ON CONFLICT(phase,session_id) DO UPDATE SET
    revision=excluded.revision, deferred=0, full_scope=1;

-- Keep the contract checkpoint invalid until the whole downstream refresh
-- succeeds, including recovery after a grouping update already committed.
DELETE FROM store_metadata WHERE key IN ('analysis_inputs_v1','assessed_contract_inputs_v1');
