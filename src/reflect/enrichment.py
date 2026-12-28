"""Local, replaceable analysis data. No inference or network during publication."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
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
    pilot_days: int = Field(default=0, ge=0, le=30)
    discover_hosts: list[str] = Field(default_factory=list, max_length=8)

    def deadline(self, enabled):
        if self.pilot_days:
            start = datetime.fromisoformat(enabled).astimezone(UTC).date()
            return (start + timedelta(days=self.pilot_days)).isoformat()
        return None

    def expired(self, enabled):
        deadline = self.deadline(enabled)
        return bool(deadline and now()[:10] >= deadline)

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
        import re

        if any(not re.fullmatch(r"[a-z0-9][a-z0-9.-]+[a-z0-9]", h) for h in policy.discover_hosts):
            raise ValueError("Choose a trusted provider hostname")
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
                if (previous.provider, previous.repository, previous.discover_hosts) != (
                    policy.provider,
                    policy.repository,
                    policy.discover_hosts,
                ):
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

    def intent_status(self, root: str) -> dict:
        """Read only this project's scheduling policy and daily reservations."""
        if not self.path.exists():
            return {"enabled": False}
        with self.open() as db:
            row = db.execute("SELECT policy,enabled_at FROM projects WHERE root=?", (root,)).fetchone()
            if not row:
                return {"enabled": False}
            policy = ProjectPolicy.model_validate_json(row[0])
            counts = dict(db.execute(
                "SELECT status,count(*) FROM calls WHERE root=? AND day=? GROUP BY status",
                (root, now()[:10]),
            ))
        enabled = bool(policy.agent and policy.daily_budget and not policy.expired(row[1]))
        return {
            "enabled": enabled,
            "runner": policy.agent, "stop_utc": policy.deadline(row[1]),
            "daily_budget": policy.daily_budget, "calls_today": sum(counts.values()),
            "remaining_today": max(0, policy.daily_budget - sum(counts.values())) if enabled else 0,
            "attempts_by_status": counts,
        }

    def schedule(self, jobs):
        if not self.path.exists():
            return
        with self.open() as db:
            roots = db.execute(
                "SELECT root,policy,enabled_at FROM projects WHERE json_extract(policy,'$.agent') IS NOT NULL AND json_extract(policy,'$.daily_budget')>0"
            ).fetchall()
        for row in roots:
            policy = ProjectPolicy.model_validate_json(row[1])
            if policy.expired(row[2]):
                continue
            jobs.submit("intent_analysis", {"project_root": row[0], "period": "new"})
            if policy.discover_hosts:
                report = self.read(row[0], "delivery")
                if (
                    not report["updated"]
                    or (
                        datetime.now(UTC) - datetime.fromisoformat(report["updated"])
                    ).total_seconds()
                    >= 3600
                ):
                    jobs.submit("delivery_sync", {"project_root": row[0], "period": "month"})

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
                saved = db.execute(
                    "SELECT policy,enabled_at FROM projects WHERE root=?", (root,)
                ).fetchone()
                if saved:
                    policy = ProjectPolicy.model_validate_json(saved[0])
                    out.update(
                        stop_utc=policy.deadline(saved[1]),
                        paused=policy.expired(saved[1])
                        or not policy.daily_budget
                        or not policy.agent,
                    )
                out["projects"] = [
                    json.loads(item[0]) for item in db.execute("SELECT policy FROM projects")
                ]
            return out
