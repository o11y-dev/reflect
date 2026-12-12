"""Canonical evidence for one local evaluation artifact; no telemetry-store writes."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from reflect.evaluation.models import EvaluationAssignment, EvaluationAttempt, EvaluationPlan


class EvaluationStore:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.path = self.root / "evidence.sqlite3"

    @classmethod
    def create(cls, root: Path, plan: EvaluationPlan) -> EvaluationStore:
        store = cls(root)
        if store.root.exists():
            raise ValueError(
                "Choose a new evaluation output directory; existing results are never overwritten"
            )
        store.root.mkdir(parents=True)
        with closing(sqlite3.connect(store.path)) as conn:
            conn.executescript("""
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE attempts(id TEXT PRIMARY KEY,ordinal INTEGER NOT NULL UNIQUE,record_json TEXT NOT NULL);
            """)
            conn.executemany(
                "INSERT INTO metadata VALUES (?,?)",
                [
                    ("schema_version", "1"),
                    ("plan", plan.model_dump_json()),
                    ("plan_hash", plan.plan_hash),
                ],
            )
            conn.commit()
        (store.root / "plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        return store

    def _read(self):
        if not self.path.is_file():
            raise ValueError("Evaluation evidence.sqlite3 was not found")
        return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)

    def read_plan(self) -> EvaluationPlan:
        with closing(self._read()) as conn:
            metadata = dict(conn.execute("SELECT key,value FROM metadata"))
        if metadata.get("schema_version") != "1":
            raise ValueError("Unsupported evaluation evidence version")
        plan = EvaluationPlan.model_validate_json(metadata.get("plan", "{}"))
        if plan.plan_hash != metadata.get("plan_hash"):
            raise ValueError(
                "Evaluation manifest changed; its evidence is not a matched experiment"
            )
        return plan

    def start_attempt(self, assignment: EvaluationAssignment) -> EvaluationAttempt:
        plan = self.read_plan()
        if assignment not in plan.assignment_order:
            raise ValueError("Attempt does not belong to this evaluation plan")
        attempt = EvaluationAttempt(
            **assignment.model_dump(),
            directory=f"trials/{assignment.ordinal:04d}-{assignment.scenario_id}-{assignment.variant}",
        )
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(
                "INSERT INTO attempts VALUES (?,?,?)",
                (attempt.id, attempt.ordinal, attempt.model_dump_json()),
            )
            conn.commit()
        return attempt

    def finish_attempt(self, attempt: EvaluationAttempt) -> None:
        if attempt.status == "started":
            raise ValueError("A finished attempt needs an explicit terminal state")
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute(
                "SELECT record_json FROM attempts WHERE id=?", (attempt.id,)
            ).fetchone()
            if row is None or EvaluationAttempt.model_validate_json(row[0]).status != "started":
                raise ValueError("Only a started attempt can be completed")
            conn.execute(
                "UPDATE attempts SET record_json=? WHERE id=?",
                (attempt.model_dump_json(), attempt.id),
            )
            conn.commit()

    def read_attempts(self) -> list[EvaluationAttempt]:
        plan = self.read_plan()
        assignments = {item.id: item for item in plan.assignment_order}
        with closing(self._read()) as conn:
            attempts = [
                EvaluationAttempt.model_validate_json(row[0])
                for row in conn.execute("SELECT record_json FROM attempts ORDER BY ordinal")
            ]
        for attempt in attempts:
            expected = assignments.get(attempt.id)
            if expected is None or any(
                getattr(attempt, key) != value for key, value in expected.model_dump().items()
            ):
                raise ValueError("Evaluation contains incompatible attempt evidence")
        return attempts
