"""Canonical evidence for one local evaluation artifact; no telemetry-store writes."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from reflect.evaluation.preflight import ComparisonPreflightRecord

from reflect.evaluation.models import (
    EvaluationAssignment,
    EvaluationAttempt,
    EvaluationPlan,
    content_hash,
)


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
        store.root.mkdir(parents=True, mode=0o700)
        with store._connection() as conn:
            conn.executescript("""
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE attempts(id TEXT PRIMARY KEY,ordinal INTEGER NOT NULL UNIQUE,record_json TEXT NOT NULL);
                CREATE TABLE invocation_reservations(id TEXT PRIMARY KEY,phase TEXT NOT NULL);
            """)
            conn.executemany(
                "INSERT INTO metadata VALUES (?,?)",
                [
                    ("schema_version", "2"),
                    ("plan", plan.model_dump_json()),
                    ("plan_hash", plan.plan_hash),
                ],
            )
            conn.executemany(
                "INSERT INTO invocation_reservations VALUES (?,?)",
                [(item.id, item.kind) for item in plan.acquisition if item.invoked],
            )
            conn.commit()
        (store.root / "plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        return store

    def read_plan(self) -> EvaluationPlan:
        with self._connection(readonly=True) as conn:
            metadata = dict(conn.execute("SELECT key,value FROM metadata"))
        if metadata.get("schema_version") != "2":
            raise ValueError("Unsupported evaluation evidence version; run evaluate migrate first")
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
            delivery_scope=plan.delivery_scope,
            directory=f"trials/{assignment.ordinal:04d}-{assignment.scenario_id}-{assignment.variant}",
        )
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM invocation_reservations").fetchone()[0]
            if count >= plan.invocation_limit:
                raise ValueError("The invocation budget is exhausted")
            conn.execute(
                "INSERT INTO invocation_reservations VALUES (?, 'trial')", (assignment.id,)
            )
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
        plan = self.read_plan()
        assignments = {item.id: item for item in plan.assignment_order}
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
                if attempt.delivery_scope != plan.delivery_scope:
                    raise ValueError("Incompatible evaluation delivery scope")
                attempt.validate_evidence()
                attempts.append(attempt)
        return attempts

    def invocation_count(self) -> int:
        with self._connection(readonly=True) as conn:
            return conn.execute("SELECT COUNT(*) FROM invocation_reservations").fetchone()[0]

    @staticmethod
    def _validate_preflight(plan: EvaluationPlan, record: ComparisonPreflightRecord) -> None:
        assignments = {item.id: item for item in plan.assignment_order}
        if record.plan_hash != plan.plan_hash or record.purpose != plan.comparison_purpose:
            raise ValueError("Preflight does not belong to the frozen plan")
        if record.assignment_id is not None and (
            record.assignment_id not in assignments or assignments[record.assignment_id].variant != 'guided'
        ):
            raise ValueError("Preflight must reference a guided assignment")
        expected = [assignments[record.assignment_id].scenario_id] if record.assignment_id else [case.id for case in plan.scenarios]
        if [item.scenario_id for item in record.checks] != expected:
            raise ValueError('Preflight coverage differs from the frozen cases')

    def record_preflight(self, record: ComparisonPreflightRecord) -> None:
        """Append an immutable availability receipt without reserving an invocation."""
        self._validate_preflight(self.read_plan(), record)
        import json

        with self._connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if record.phase == 'initial' and conn.execute('SELECT 1 FROM attempts LIMIT 1').fetchone():
                raise ValueError('Initial availability must precede every attempt')
            count = conn.execute("SELECT COUNT(*) FROM metadata WHERE key LIKE 'comparison_preflight:%'").fetchone()[0]
            if record.phase == 'initial' and count >= 64:
                raise ValueError('This plan reached its preflight limit; prepare a new evaluation')
            if record.assignment_id and not conn.execute('SELECT 1 FROM attempts WHERE id=?', (record.assignment_id,)).fetchone():
                raise ValueError('Delivery preflight requires a started assignment')
            record.sequence = count + 1
            payload = record.model_dump(mode='json', round_trip=True)
            key = f'comparison_preflight:{record.sequence:06d}'
            conn.execute('INSERT INTO metadata VALUES (?,?)',
                         (key, json.dumps({'record': payload, 'hash': content_hash(payload)})))
            conn.commit()

    def read_preflights(self) -> list[ComparisonPreflightRecord]:
        import json

        from reflect.evaluation.preflight import ComparisonPreflightRecord

        plan = self.read_plan()
        records = []
        with self._connection(readonly=True) as conn:
            for key, raw in conn.execute("SELECT key,value FROM metadata WHERE key LIKE 'comparison_preflight:%' ORDER BY key"):
                envelope = json.loads(raw)
                record = ComparisonPreflightRecord.model_validate(envelope['record'])
                self._validate_preflight(plan, record)
                if (content_hash(envelope['record']) != envelope['hash']
                        or key != f'comparison_preflight:{record.sequence:06d}'
                        or record.sequence != len(records) + 1):
                    raise ValueError('The retained comparison preflight changed')
                records.append(record)
        return records

    def migrate(self) -> None:
        """One-way schema 1 upgrade, preserving the entire original SQLite evidence."""
        with self._connection(readonly=True) as conn:
            metadata = dict(conn.execute("SELECT key,value FROM metadata"))
            rows = conn.execute("SELECT id,ordinal,record_json FROM attempts").fetchall()
            if metadata.get("schema_version") == "2":
                return
            if metadata.get("schema_version") != "1":
                raise ValueError("Unsupported evaluation evidence version")
            import json

            original = json.loads(metadata["plan"])
            if content_hash(original) != metadata["plan_hash"]:
                raise ValueError("The original evaluation plan changed")
            plan = EvaluationPlan.model_validate({**original, "schema_version": 2})
            assignments = {item.id: item for item in plan.assignment_order}
            attempts = []
            for key, ordinal, raw in rows:
                value = json.loads(raw)
                if value.get("plan_hash") != metadata["plan_hash"]:
                    raise ValueError("Incompatible original attempt plan")
                value["plan_hash"] = plan.plan_hash
                attempt = EvaluationAttempt.model_validate(value)
                expected = assignments.get(key)
                if (
                    key != attempt.id
                    or ordinal != attempt.ordinal
                    or expected is None
                    or any(
                        getattr(attempt, name) != item
                        for name, item in expected.model_dump().items()
                    )
                ):
                    raise ValueError("Incompatible original attempt identity")
                attempt.validate_evidence()
                attempts.append(attempt)
            backup = self.root / "evidence.schema1.sqlite3"
            if backup.exists():
                raise ValueError("A schema 1 backup already exists; inspect it before migrating")
            with closing(sqlite3.connect(backup)) as target:
                conn.backup(target)
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE invocation_reservations(id TEXT PRIMARY KEY,phase TEXT NOT NULL)"
            )
            conn.executemany(
                "INSERT INTO invocation_reservations VALUES (?, 'trial')",
                [(item.id,) for item in attempts],
            )
            conn.executemany(
                "UPDATE attempts SET record_json=? WHERE id=?",
                [(item.model_dump_json(), item.id) for item in attempts],
            )
            conn.executemany(
                "INSERT OR REPLACE INTO metadata VALUES (?,?)",
                [
                    ("original_plan", metadata["plan"]),
                    ("original_plan_hash", metadata["plan_hash"]),
                    ("schema_version", "2"),
                    ("plan", plan.model_dump_json()),
                    ("plan_hash", plan.plan_hash),
                ],
            )
            conn.commit()
        (self.root / "plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
