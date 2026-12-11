-- Keep historical, unqualified numbers for audit; only explicit source values
-- enter the nullable reported score. Neither field is a calibrated probability.
ALTER TABLE memories RENAME COLUMN confidence TO legacy_confidence;
ALTER TABLE memories ADD COLUMN reported_confidence REAL;
ALTER TABLE memory_candidates RENAME COLUMN confidence TO rule_score;

-- Rename only Reflect-owned derived graph attributes. Retained source payloads
-- and quoted text are evidence and must not be rewritten.
UPDATE graph_nodes
SET attrs_json=json_remove(json_set(attrs_json,'$.rule_score',json_extract(attrs_json,'$.confidence')),'$.confidence')
WHERE kind IN ('Workspace','Outcome') AND json_type(attrs_json,'$.confidence') IN ('integer','real');
UPDATE graph_edges
SET attrs_json=json_remove(json_set(attrs_json,'$.rule_score',json_extract(attrs_json,'$.confidence')),'$.confidence')
WHERE kind IN ('ran_in_workspace','suggests_outcome') AND json_type(attrs_json,'$.confidence') IN ('integer','real');
UPDATE graph_nodes
SET attrs_json=json_remove(json_set(attrs_json,'$.evidence_basis','keyword_mention'),'$.confidence')
WHERE kind='Subagent' AND json_extract(attrs_json,'$.source')='prompt_text'
  AND json_extract(attrs_json,'$.confidence')='medium';
DROP TRIGGER IF EXISTS evidence_revision_memories_update;
UPDATE store_metadata SET value=CAST(value AS INTEGER)+1 WHERE key='canonical_mutation_revision';
