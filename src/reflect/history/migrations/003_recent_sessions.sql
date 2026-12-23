-- Native start clocks order metadata-only rows without inventing activity times.
DROP INDEX sessions_scope_recent;
CREATE INDEX sessions_scope_recent ON sessions(workspace, coalesce(updated_at,started_at) DESC, id);
