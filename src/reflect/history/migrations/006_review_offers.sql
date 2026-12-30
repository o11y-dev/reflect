-- A hook offer precedes the task. Only a returned single-use ID binds them.
CREATE TABLE review_offers (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES review_decisions(id) ON DELETE CASCADE,
    agent TEXT NOT NULL, session_id TEXT NOT NULL, actor TEXT NOT NULL,
    created INTEGER NOT NULL DEFAULT (unixepoch()),
    task_id TEXT REFERENCES agent_receipts(task_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX claimed_offer_task ON review_offers(task_id) WHERE task_id IS NOT NULL;
CREATE INDEX offer_source ON review_offers(decision_id,session_id);
CREATE INDEX pending_offer_expiry ON review_offers(created) WHERE task_id IS NULL;
