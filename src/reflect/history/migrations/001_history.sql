CREATE TABLE scopes (
    workspace TEXT PRIMARY KEY, include_content INTEGER NOT NULL DEFAULT 0,
    include_tools INTEGER NOT NULL DEFAULT 0, retention_days INTEGER NOT NULL DEFAULT 90,
    epoch TEXT NOT NULL
);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, agent TEXT NOT NULL, native_id TEXT NOT NULL,
    parent_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
    started_at TEXT, updated_at TEXT, edition TEXT NOT NULL, revision TEXT NOT NULL,
    availability TEXT NOT NULL DEFAULT 'metadata-only',
    FOREIGN KEY(workspace) REFERENCES scopes(workspace)
);
CREATE INDEX sessions_scope_recent ON sessions(workspace, updated_at DESC, id);
CREATE INDEX sessions_parent ON sessions(workspace, parent_id);
CREATE TABLE sources (
    identity TEXT PRIMARY KEY, session_id TEXT NOT NULL, workspace TEXT NOT NULL,
    path TEXT NOT NULL, checkpoint TEXT NOT NULL, last_sync TEXT, error TEXT,
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX sources_workspace ON sources(workspace);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, edition TEXT NOT NULL,
    ordinal INTEGER NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL, timestamp TEXT,
    content TEXT NOT NULL, tool_name TEXT NOT NULL, tool_use_id TEXT NOT NULL,
    truncated INTEGER NOT NULL DEFAULT 0,
    UNIQUE(session_id, edition, ordinal),
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE VIRTUAL TABLE search USING fts5(content, tool_name, content='messages', content_rowid='id');
CREATE INDEX messages_tool_refs ON messages(session_id, edition, tool_use_id, kind, ordinal);
CREATE VIRTUAL TABLE substrings USING fts5(content, content='messages', content_rowid='id', tokenize='trigram');
CREATE TRIGGER messages_insert AFTER INSERT ON messages BEGIN
    INSERT INTO search(rowid, content, tool_name) VALUES(new.id, new.content, new.tool_name);
    INSERT INTO substrings(rowid, content) VALUES(new.id, new.content);
END;
CREATE TRIGGER messages_delete AFTER DELETE ON messages BEGIN
    INSERT INTO search(search, rowid, content, tool_name) VALUES('delete', old.id, old.content, old.tool_name);
    INSERT INTO substrings(substrings, rowid, content) VALUES('delete', old.id, old.content);
END;
