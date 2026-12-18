-- Work categories are prepared evidence. Interactive reads never classify raw prompts.
CREATE TABLE session_missions (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
  mission_json TEXT NOT NULL CHECK(json_valid(mission_json)),
  updated_at TEXT NOT NULL
);
