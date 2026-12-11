-- Rule weights are deterministic ranking policy, not calibrated probabilities.
ALTER TABLE observations RENAME COLUMN confidence TO rule_score;
ALTER TABLE workflow_candidates RENAME COLUMN confidence TO rule_score;
ALTER TABLE loop_patterns RENAME COLUMN confidence TO rule_score;

CREATE TABLE execution_unit_archetypes_v2 (
  execution_unit_id TEXT PRIMARY KEY REFERENCES execution_units(id) ON DELETE CASCADE,
  task_archetype_id TEXT REFERENCES task_archetypes(id) ON DELETE CASCADE,
  rule_score REAL NOT NULL,
  mixed INTEGER NOT NULL DEFAULT 0,
  features_json TEXT NOT NULL DEFAULT '{}',
  classified_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
INSERT INTO execution_unit_archetypes_v2
SELECT execution_unit_id,
       CASE WHEN COALESCE(json_array_length(features_json,'$.matched_terms'),0)=0 THEN NULL ELSE task_archetype_id END,
       CASE WHEN COALESCE(json_array_length(features_json,'$.matched_terms'),0)=0 THEN 0 ELSE confidence END,
       mixed,json_set(features_json,'$.method','keyword_rules','$.rule_version',2),classified_at,updated_at
FROM execution_unit_archetypes;
DROP TABLE execution_unit_archetypes;
ALTER TABLE execution_unit_archetypes_v2 RENAME TO execution_unit_archetypes;
CREATE INDEX idx_execution_unit_archetypes_archetype ON execution_unit_archetypes(task_archetype_id,execution_unit_id);

-- Keep frozen member identities and recorded results; revalidate under the new contract.
UPDATE measurements SET cohort_json=json_set(cohort_json,
  '$.previous_policy_version',COALESCE(json_extract(cohort_json,'$.policy_version'),1),
  '$.policy_version',3,
  '$.grouping_basis',json('{"method":"keyword_rules","rule_version":2,"task_equivalence_verified":false}'),
  '$.decision_policy',json('{"relative_mean_change_threshold":0.1,"statistical_significance_established":false}'));
DROP TRIGGER IF EXISTS evidence_revision_measurements_update;
DROP TRIGGER IF EXISTS evidence_revision_skill_measurements_update;
ALTER TABLE measurements DROP COLUMN confidence;
ALTER TABLE skill_measurements DROP COLUMN confidence;
UPDATE skill_measurements SET details_json=json_set(details_json,'$.cohort',json(
  COALESCE((SELECT m.cohort_json FROM measurements m WHERE m.id=json_extract(skill_measurements.details_json,'$.source_measurement_id')),
           json_extract(details_json,'$.cohort'),'{}')));

UPDATE steps SET raw_attrs_json=json_set(raw_attrs_json,'$."reflect.token.estimate_algorithm"','characters_div4_v1')
WHERE type='token_estimate' AND json_extract(raw_attrs_json,'$."reflect.token.source"')='estimated_cursor_transcript';
INSERT INTO pending_refresh(phase,session_id,revision,deferred)
SELECT 'improvements',id,'heuristic-contracts-v3',0 FROM sessions WHERE 1
ON CONFLICT(phase,session_id) DO UPDATE SET revision=excluded.revision,deferred=0,full_scope=1;
