-- Scan backwards for newest receipts. SQLite uses rowid to break timestamp ties.
CREATE INDEX recent_agent_receipts ON agent_receipts(workspace, name, created);
