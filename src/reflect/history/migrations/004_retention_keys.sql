-- Non-searchable tombstones keep replay from renewing an untimed record's age.
CREATE TABLE retention_keys (
    session_id TEXT NOT NULL, ordinal INTEGER NOT NULL, fingerprint TEXT NOT NULL,
    role TEXT NOT NULL, first_seen_at TEXT NOT NULL,
    PRIMARY KEY(session_id, ordinal, fingerprint),
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX retention_keys_content ON retention_keys(session_id, fingerprint, first_seen_at);
INSERT OR IGNORE INTO retention_keys
SELECT session_id,ordinal,history_retention_key(role,kind,content,tool_name,tool_use_id),role,min(indexed_at)
FROM messages WHERE timestamp IS NULL OR julianday(timestamp)>julianday(indexed_at)
GROUP BY session_id,ordinal,history_retention_key(role,kind,content,tool_name,tool_use_id),role;
