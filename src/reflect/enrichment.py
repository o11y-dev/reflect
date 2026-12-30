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
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT policy FROM projects WHERE root=?", (str(path),)
            ).fetchone()
            if existing:
                previous = ProjectPolicy.model_validate_json(existing[0])
                if previous != policy:
                    db.execute(
                        "UPDATE calls SET status='interrupted' WHERE root=? AND status='reserved'",
                        (str(path),),
                    )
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
                    self.revoke_pilot(db, str(path))
                    db.execute(
                        """DELETE FROM reports WHERE root=? AND kind='decision_pilot'
                        AND json_extract(data,'$.stage')='preview'""",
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

    @staticmethod
    def revoke_pilot(db, root):
        # Keep the consumed sample and cost receipts, never the proposal or review text.
        db.execute(
            """UPDATE reports SET data=json_object('stage','revoked',
                      'roots',json_extract(data,'$.roots'), 'usage',json_extract(data,'$.usage'),
                      'estimated_usd',json_extract(data,'$.estimated_usd'),
                      'analysis_seconds',json_extract(data,'$.analysis_seconds'),
                      'preparation_seconds',json_extract(data,'$.preparation_seconds'))
                      WHERE root=? AND kind='decision_pilot' AND json_extract(data,'$.stage')!='preview'""",
            (root,),
        )

    @staticmethod
    def authorized(db, policy, enabled=None, *, reservation=None):
        row = db.execute(
            "SELECT policy,enabled_at FROM projects WHERE root=?", (policy.project_root,)
        ).fetchone()
        if (
            not row
            or not policy.agent
            or ProjectPolicy.model_validate_json(row[0]) != policy
            or (enabled is not None and enabled != row[1])
            or policy.expired(row[1])
        ):
            return False
        return reservation is None or bool(
            db.execute(
                "SELECT 1 FROM calls WHERE root=? AND day=? AND digest=? AND status='reserved'",
                (policy.project_root, *reservation),
            ).fetchone()
        )

    def policy(self, root):
        with self.open() as db:
            row = db.execute(
                "SELECT policy,enabled_at FROM projects WHERE root=?", (root,)
            ).fetchone()
        if not row:
            raise ValueError("Configure the project first")
        return ProjectPolicy.model_validate_json(row[0]), row[1]

    def ticket_repository(self, root: str, ticket: str) -> str | None:
        """Resolve a review ticket from recent, workspace-local delivery evidence only."""
        import re
        from contextlib import closing

        if not self.path.exists():
            return None
        try:
            with closing(
                sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.05)
            ) as db:
                row = db.execute(
                    """SELECT data FROM reports WHERE root=? AND kind='delivery'
                    AND unixepoch(updated) BETWEEN unixepoch()-86400 AND unixepoch()
                    AND length(data)<=2000000""",
                    (root,),
                ).fetchone()
            if not row:
                return None
            report = json.loads(row[0])
            key = re.compile(r"(?<![\w])" + re.escape(ticket) + r"(?![\w])", re.I)
            matches = set()
            for change in report.get("changes", []):
                if not any(
                    key.search(str(change.get(field) or "")) for field in ("title", "branch")
                ):
                    continue
                repo = (
                    change.get("repository")
                    if report.get("provider") == "discovered"
                    else report.get("repository")
                )
                if not repo:
                    return None
                matches.add(repo.lower())
            if len(matches) != 1:
                return None
            repo = matches.pop()
            return repo.partition("/")[2] if report.get("provider") == "discovered" else repo
        except (sqlite3.Error, ValueError, AttributeError, TypeError):
            return None

    def intent_status(self, root: str) -> dict:
        """Read only this project's scheduling policy and daily reservations."""
        if not self.path.exists():
            return {"enabled": False}
        with self.open() as db:
            row = db.execute(
                "SELECT policy,enabled_at FROM projects WHERE root=?", (root,)
            ).fetchone()
            if not row:
                return {"enabled": False}
            policy = ProjectPolicy.model_validate_json(row[0])
            counts = dict(
                db.execute(
                    "SELECT status,count(*) FROM calls WHERE root=? AND day=? GROUP BY status",
                    (root, now()[:10]),
                )
            )
        enabled = bool(policy.agent and policy.daily_budget and not policy.expired(row[1]))
        return {
            "enabled": enabled,
            "runner": policy.agent,
            "stop_utc": policy.deadline(row[1]),
            "daily_budget": policy.daily_budget,
            "calls_today": sum(counts.values()),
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
            if kind in ("intent", "inferred"):
                pilot = db.execute(
                    "SELECT data FROM reports WHERE root=? AND kind='decision_pilot'", (root,)
                ).fetchone()
                sealed = set(json.loads(pilot[0])["roots"]) if pilot else set()
                if kind == "inferred" and sealed and out.get("seal") != sorted(sealed):
                    out = {
                        k: v
                        for k, v in out.items()
                        if k in {"updated", "source_generation", "generation", "comparisons"}
                    }
                    out["decision_coverage"] = {"sealed": len(sealed)}
                out.pop("seal", None)
            if kind == "intent":
                rows = db.execute(
                    """SELECT data FROM tasks WHERE root=? AND
                    (? IS NULL OR json_extract(data,'$.session')=?) ORDER BY started DESC LIMIT ?""",
                    (root, session, session, limit),
                )
                out["tasks"] = [
                    t
                    for (data,) in rows
                    if (t := json.loads(data)).get("root_session") not in sealed
                ]
                out["calls_today"] = db.execute(
                    "SELECT count(*) FROM calls WHERE root=? AND day=?", (root, now()[:10])
                ).fetchone()[0]
                out["attempts"] = []
                for state, usage in db.execute(
                    "SELECT status,usage FROM calls WHERE root=? AND day=?", (root, now()[:10])
                ):
                    receipt = json.loads(usage) if usage else None
                    # Older ledger entries stored only the native token counters.
                    if not isinstance(receipt, dict) or "usage" not in receipt:
                        receipt = {"usage": receipt}
                    out["attempts"].append({"status": state, **receipt})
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

    def decisions(self, root, report, *, db=None):
        if db is None:
            with self.open() as conn:
                return self.decisions(root, report, db=conn)
        from reflect import decision_discovery
        from reflect.store.snapshots import PublishedSnapshotStore

        current = PublishedSnapshotStore(self.db_path).current()
        row = db.execute(
            """SELECT p.policy, p.enabled_at, r.updated,
                          json_extract(r.data,'$.source_generation'),json_extract(r.data,'$.decision_suggestions')
                          FROM projects p LEFT JOIN reports r ON p.root=r.root AND r.kind='inferred'
                          WHERE p.root=?""",
            (root,),
        ).fetchone()
        policy = ProjectPolicy.model_validate_json(row[0]) if row else None
        same = bool(
            row
            and row[2]
            and row[3] == report.get("source_generation")
            and report.get("updated", row[2]) == row[2]
        )
        stale = bool(
            report.get("updated") and (not current or not same or current.generation != row[3])
        )
        enabled = bool(policy and policy.agent and not policy.expired(row[1]))
        coverage = dict(report.get("decision_coverage", {})) if same else {}
        outdated = same and coverage.get("validator") != decision_discovery.VALIDATOR_VERSION
        latest = db.execute(
            """SELECT status FROM calls WHERE root=? AND
                          COALESCE(json_extract(usage,'$.kind'),'intent')='intent'
                          ORDER BY day DESC,rowid DESC LIMIT 1""",
            (root,),
        ).fetchone()
        last_status = latest[0] if latest else None
        counts = dict(
            db.execute(
                """SELECT status,count(*) FROM calls WHERE root=? AND day=?
                    AND COALESCE(json_extract(usage,'$.kind'),'intent')='intent' GROUP BY status""",
                (root, now()[:10]),
            )
        )
        failures = counts.get("failed", 0) + counts.get("interrupted", 0)
        cards = []
        dismissed = 0
        if (
            same
            and current
            and current.generation == row[3]
            and enabled
            and not outdated
            and not coverage.get("sealed")
            and row[4]
        ):
            for card in json.loads(row[4]):
                vote = db.execute(
                    "SELECT data FROM reports WHERE root=? AND kind=?",
                    (root, "decision:" + card["id"] + ":" + card["revision"]),
                ).fetchone()
                if vote and json.loads(vote[0])["action"] == "dismiss":
                    dismissed += 1
                else:
                    cards.append(dict(card, useful=bool(vote)))
        if stale or not enabled or coverage.get("sealed") or outdated:
            status = "missing_coverage"
        elif cards:
            status = (
                "partial"
                if any(
                    coverage.get(k)
                    for k in (
                        "rejected",
                        "withheld_groups",
                        "truncated",
                        "excluded",
                        "stale_sources",
                        "missing",
                        "pending",
                    )
                )
                or failures
                or last_status in {"failed", "interrupted", "reserved"}
                else "supported"
            )
        elif last_status in {"failed", "interrupted"}:
            status = "failed"
        elif last_status == "reserved":
            status = "missing_coverage"
        elif dismissed:
            status = "dismissed"
        elif (
            not coverage.get("examined")
            or coverage.get("stale_sources")
            or coverage.get("excluded", 0) >= coverage["examined"]
            or coverage.get("pending")
        ):
            status = "missing_coverage"
        elif (
            coverage.get("rejected")
            or coverage.get("insufficient_groups")
            or coverage.get("withheld_groups")
        ):
            status = "insufficient"
        else:
            status = "no_recurrence"
        coverage.update(
            status=status,
            validator_outdated=bool(outdated),
            latest_attempt=last_status,
            examined_unit="executions",
            published=len(cards),
            dismissed=dismissed,
            failed_starts_today=failures,
            reserved_today=counts.get("reserved", 0),
        )
        return {"decision_suggestions": cards, "decision_coverage": coverage, "stale": stale}

    def feedback(self, root, identity, revision, action):
        with self.open() as db:
            db.execute("BEGIN IMMEDIATE")
            report = self.read(root, "inferred")
            cards = self.decisions(root, report, db=db)["decision_suggestions"]
            if action not in {"dismiss", "useful"} or not any(
                c["id"] == identity and c["revision"] == revision for c in cards
            ):
                raise ValueError("Suggestion unavailable or changed")
            db.execute(
                "INSERT OR REPLACE INTO reports VALUES(?,?,?,?)",
                (
                    root,
                    "decision:" + identity + ":" + revision,
                    now(),
                    json.dumps({"action": action}),
                ),
            )
