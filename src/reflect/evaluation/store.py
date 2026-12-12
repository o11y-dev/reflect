"""Canonical evidence for one local evaluation artifact; no telemetry-store writes."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from reflect.evaluation.models import EvaluationAssignment, EvaluationAttempt, EvaluationPlan


class EvaluationStore:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.path = self.root / "evidence.sqlite3"

    @contextmanager
    def _connection(self, *, readonly=False):
        if readonly and not self.path.is_file():
            raise ValueError("Evaluation evidence.sqlite3 was not found")
        try:
            target = self.path.as_uri() + "?mode=ro" if readonly else str(self.path)
            with closing(sqlite3.connect(target, uri=readonly)) as conn:
                yield conn
        except sqlite3.Error as exc:
            raise ValueError("Invalid or incomplete evaluation evidence: " + str(exc)) from exc

    @classmethod
    def create(cls, root: Path, plan: EvaluationPlan) -> EvaluationStore:
        store = cls(root)
        if store.root.exists():
            raise ValueError(
                "Choose a new evaluation output directory; existing results are never overwritten"
            )
        store.root.mkdir(parents=True)
        with store._connection() as conn:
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

    def read_plan(self) -> EvaluationPlan:
        with self._connection(readonly=True) as conn:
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
        if assignment not in self.read_plan().assignment_order:
            raise ValueError("Attempt does not belong to this evaluation plan")
        attempt = EvaluationAttempt(
            **assignment.model_dump(),
            directory=f"trials/{assignment.ordinal:04d}-{assignment.scenario_id}-{assignment.variant}",
        )
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO attempts VALUES (?,?,?)",
                (attempt.id, attempt.ordinal, attempt.model_dump_json()),
            )
            conn.commit()
        return attempt

    def finish_attempt(self, attempt: EvaluationAttempt) -> None:
        if attempt.status == "started":
            raise ValueError("A finished attempt needs an explicit terminal state")
        attempt.validate_evidence()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT record_json FROM attempts WHERE id=?", (attempt.id,)
            ).fetchone()
            previous = EvaluationAttempt.model_validate_json(row[0]) if row else None
            if previous is None or previous.status != "started":
                raise ValueError("Only a started attempt can be completed")
            immutable = {*EvaluationAssignment.model_fields, "directory"}
            if any(getattr(previous, key) != getattr(attempt, key) for key in immutable):
                raise ValueError("Incompatible evaluation attempt identity")
            conn.execute(
                "UPDATE attempts SET record_json=? WHERE id=?",
                (attempt.model_dump_json(), attempt.id),
            )
            conn.commit()

    def read_attempts(self) -> list[EvaluationAttempt]:
        assignments = {item.id: item for item in self.read_plan().assignment_order}
        attempts = []
        with self._connection(readonly=True) as conn:
            for key, ordinal, raw in conn.execute(
                "SELECT id,ordinal,record_json FROM attempts ORDER BY ordinal"
            ):
                attempt = EvaluationAttempt.model_validate_json(raw)
                if key != attempt.id or ordinal != attempt.ordinal:
                    raise ValueError("Incompatible evaluation row identity")
                expected = assignments.get(key)
                if expected is None or any(
                    getattr(attempt, field) != value
                    for field, value in expected.model_dump().items()
                ):
                    raise ValueError("Evaluation contains incompatible attempt evidence")
                attempt.validate_evidence()
                attempts.append(attempt)
        return attempts
