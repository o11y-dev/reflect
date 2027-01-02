-- Replacing a History consent epoch also revokes the independent pilot.
CREATE TABLE agent_scopes (
    workspace TEXT REFERENCES scopes(workspace) ON DELETE CASCADE,
    name TEXT NOT NULL, PRIMARY KEY(workspace,name)
);
CREATE TABLE review_decisions (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    target TEXT NOT NULL, summary TEXT NOT NULL, revision TEXT NOT NULL,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL, name TEXT NOT NULL DEFAULT 'review', UNIQUE(workspace,name,target),
    FOREIGN KEY(workspace,name) REFERENCES agent_scopes(workspace,name) ON DELETE CASCADE
);
CREATE INDEX decisions_source ON review_decisions(message_id);
CREATE TABLE agent_receipts (
    task_id TEXT PRIMARY KEY, workspace TEXT NOT NULL,
    agent TEXT NOT NULL, session_id TEXT NOT NULL, actor TEXT NOT NULL,
    decision_id TEXT REFERENCES review_decisions(id) ON DELETE SET NULL,
    disposition TEXT, reminded INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL DEFAULT (unixepoch()), name TEXT NOT NULL,
    FOREIGN KEY(workspace,name) REFERENCES agent_scopes(workspace,name) ON DELETE CASCADE
);
CREATE INDEX agent_session ON agent_receipts(workspace,agent,session_id,actor,created DESC);
CREATE INDEX agent_source ON agent_receipts(decision_id);

CREATE VIEW current_review_decisions AS
SELECT d.id,d.workspace,d.name,d.target,d.summary,s.id AS session_id,d.revision,m.ordinal,
       s.agent,s.native_id,d.expires
FROM review_decisions d JOIN messages m ON m.id=d.message_id
    JOIN sessions s ON s.id=m.session_id AND s.workspace=d.workspace AND s.edition=m.edition
    JOIN scopes p ON p.workspace=s.workspace
    WHERE s.revision=d.revision AND p.include_content=1 AND d.expires>unixepoch()
    AND min(unixepoch(coalesce(nullif(m.timestamp,''),m.indexed_at)),unixepoch(m.indexed_at))>unixepoch()-86400*p.retention_days;
