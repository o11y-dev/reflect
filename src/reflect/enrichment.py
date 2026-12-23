"""Local, replaceable analysis data. No inference or network during publication."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ProjectPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_root: str = Field(min_length=1)
    agent: Literal["codex", "claude"] | None = None
    model: str = Field(default="", pattern=r"^[\w.-]{0,100}$")
    daily_budget: int = Field(default=20, ge=0, le=500)
    native: bool = False
    provider: Literal["github", "gitlab"] | None = None
    repository: str = Field(default="", pattern=r"^[a-zA-Z0-9_./-]*$")


def now():
    return datetime.now(UTC).isoformat()


class Enrichment:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.path = db_path.with_name(db_path.name + ".analysis.sqlite")

    @contextmanager
    def open(self):
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            if not conn.execute("PRAGMA user_version").fetchone()[0]:
                conn.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS projects(root TEXT PRIMARY KEY, policy TEXT, enabled_at TEXT);
                CREATE TABLE IF NOT EXISTS calls(root TEXT, day TEXT, digest TEXT, status TEXT, usage TEXT,
                  PRIMARY KEY(root,day,digest));
                CREATE TABLE IF NOT EXISTS chunks(root TEXT, digest TEXT, result TEXT, PRIMARY KEY(root,digest));
                CREATE TABLE IF NOT EXISTS tasks(root TEXT, unit TEXT, revision TEXT, started TEXT, data TEXT,
                  PRIMARY KEY(root,unit));
                CREATE INDEX IF NOT EXISTS recent_tasks ON tasks(root,started DESC);
                CREATE TABLE IF NOT EXISTS reports(root TEXT, kind TEXT, updated TEXT, data TEXT, PRIMARY KEY(root,kind));
                CREATE TABLE IF NOT EXISTS commits(root TEXT, sha TEXT, stamp TEXT, data TEXT, PRIMARY KEY(root,sha));
                CREATE TABLE IF NOT EXISTS changes(root TEXT, identity TEXT, updated TEXT, data TEXT, PRIMARY KEY(root,identity));
                CREATE TABLE IF NOT EXISTS checkpoints(root TEXT, source TEXT, cursor TEXT, PRIMARY KEY(root,source));
                PRAGMA user_version=1;
                COMMIT;
                """)
            with conn:
                yield conn
        finally:
            conn.close()

    def configure(self, policy):
        path = Path(policy.project_root).expanduser().resolve(strict=True)
        if not path.is_dir() or path in (Path.home(), Path(path.anchor)):
            raise ValueError("Select a project folder")
        if policy.agent and not policy.model:
            raise ValueError("Specify the authoring model")
        parts = policy.repository.split("/")
        if policy.provider and (
            len(parts) < 2
            or any(not x or x.startswith((".", "-")) for x in parts)
            or (policy.provider == "github" and len(parts) != 2)
        ):
            raise ValueError("Specify the provider project as owner/repository")
        policy.project_root = str(path)
        with self.open() as db:
            existing = db.execute(
                "SELECT policy FROM projects WHERE root=?", (str(path),)
            ).fetchone()
            if existing:
                previous = ProjectPolicy.model_validate_json(existing[0])
                if (previous.provider, previous.repository) != (policy.provider, policy.repository):
                    db.execute("DELETE FROM reports WHERE root=? AND kind='delivery'", (str(path),))
                if (previous.agent, previous.model, previous.native) != (
                    policy.agent,
                    policy.model,
                    policy.native,
                ):
                    db.execute(
                        "DELETE FROM reports WHERE root=? AND kind IN ('intent','inferred')",
                        (str(path),),
                    )
                    db.execute("DELETE FROM tasks WHERE root=?", (str(path),))
                    db.execute("DELETE FROM chunks WHERE root=?", (str(path),))
            db.execute(
                """INSERT INTO projects VALUES(?,?,?) ON CONFLICT(root) DO UPDATE SET
                enabled_at=CASE WHEN json_extract(projects.policy,'$.agent') IS NULL THEN excluded.enabled_at
                ELSE projects.enabled_at END, policy=excluded.policy""",
                (str(path), policy.model_dump_json(), now()),
            )
        return policy.model_dump()

    def policy(self, root):
        with self.open() as db:
            row = db.execute(
                "SELECT policy,enabled_at FROM projects WHERE root=?", (root,)
            ).fetchone()
        if not row:
            raise ValueError("Configure the project first")
        return ProjectPolicy.model_validate_json(row[0]), row[1]

    def schedule(self, jobs):
        if not self.path.exists():
            return
        with self.open() as db:
            roots = db.execute(
                "SELECT root FROM projects WHERE json_extract(policy,'$.agent') IS NOT NULL AND json_extract(policy,'$.daily_budget')>0"
            ).fetchall()
        for row in roots:
            jobs.submit("intent_analysis", {"project_root": row[0], "period": "new"})

    def save(self, root, kind, data):
        with self.open() as db:
            db.execute(
                "INSERT OR REPLACE INTO reports VALUES(?,?,?,?)",
                (root, kind, now(), json.dumps(data)),
            )

    def read(self, root, kind, session=None, limit=100):
        with self.open() as db:
            row = db.execute(
                "SELECT updated,data FROM reports WHERE root=? AND kind=?", (root, kind)
            ).fetchone()
            out = {"updated": row[0], **json.loads(row[1])} if row else {"updated": None}
            if kind == "intent":
                rows = db.execute(
                    """SELECT data FROM tasks WHERE root=? AND
                    (? IS NULL OR json_extract(data,'$.session')=?) ORDER BY started DESC LIMIT ?""",
                    (root, session, session, limit),
                )
                out["tasks"] = [json.loads(item[0]) for item in rows]
                out["calls_today"] = db.execute(
                    "SELECT count(*) FROM calls WHERE root=? AND day=?", (root, now()[:10])
                ).fetchone()[0]
                out["attempts"] = [
                    {"status": state, "usage": json.loads(usage) if usage else None}
                    for state, usage in db.execute(
                        "SELECT status,usage FROM calls WHERE root=? AND day=?", (root, now()[:10])
                    )
                ]
                out["projects"] = [
                    json.loads(item[0]) for item in db.execute("SELECT policy FROM projects")
                ]
            return out
