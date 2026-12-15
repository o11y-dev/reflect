"""Automatic, model-free completion assessment over canonical evidence.

The canonical writer records immutable receipts; inspection projects a bounded
provenance graph. Neither path authors, deploys or selects executable guidance.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from time import perf_counter
from typing import Literal

from pydantic import Field

from reflect.improvements.measurement_validity import EXECUTION_EVIDENCE_CURRENT_SQL
from reflect.improvements.procedures import procedure_contract
from reflect.improvements.repository import utc_now
from reflect.improvements.skill_maintenance import (
    MaintenanceDecision,
    MaintenanceTarget,
    SkillMaintenancePlanner,
)
from reflect.schema.base import ReflectModel

_POLICY_VERSION = 2
_EVENT = "skill_completion_assessed"
_TASK_LIMIT = 100
_REFERENCE_LIMIT = 60


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class LearningReference(ReflectModel):
    kind: Literal["Session", "Execution", "Check", "Path", "SkillVersion", "Evidence"]
    id: str
    relationship: str
    evidence_class: str
    data: dict = Field(default_factory=dict)


class SkillCompletionAssessment(ReflectModel):
    task_run_id: str
    policy_version: int = _POLICY_VERSION
    assessment_id: str = ""
    input_hash: str = ""
    recorded_at: str | None = None
    reported_outcome: str | None = None
    reported_verification: bool | None = None
    verification_state: str = "unavailable"
    independent_acceptance: Literal["unknown"] = "unknown"
    decisions: list[MaintenanceDecision] = Field(default_factory=list)
    references: list[LearningReference] = Field(default_factory=list)
    references_truncated: bool = False
    authoring_required: bool = False
    authoring_started: Literal[False] = False
    instruction_authority: Literal["none"] = "none"
    trust_level: Literal["untrusted_data"] = "untrusted_data"
    inspection_seconds: float = 0.0


class SkillLearningService:
    """Share completion assessment between inbox projection and evidence refresh."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    @staticmethod
    def _key(task_id: str) -> str:
        return f"skill_learning_current:{task_id}"

    def latest_id(self, task_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM store_metadata WHERE key=?", (self._key(task_id),)
        ).fetchone()
        return str(row[0]) if row else None

    def _collect(
        self, task_id: str, *, packets: dict[str, dict] | None = None
    ) -> SkillCompletionAssessment:
        started = perf_counter()
        row = self.conn.execute(
            """SELECT status,outcome,verification_passed,runtime_session_id,
            runtime_identity_conflict,execution_unit_id,workspace_path,selected_skills_json,
            completed_at FROM mcp_task_runs WHERE id=?""",
            (task_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"MCP task run not found: {task_id}")
        result = SkillCompletionAssessment(
            task_run_id=task_id,
            reported_outcome=row[1],
            reported_verification=None if row[2] is None else bool(row[2]),
        )
        reason = "task_not_completed"
        inputs: dict = {"task": list(row)}
        refs = result.references
        if row[3]:
            refs.append(
                LearningReference(
                    kind="Session",
                    id=row[3],
                    relationship="reported_session",
                    evidence_class="recorded",
                )
            )
        unit = (
            self.conn.execute(
                f"""SELECT eu.session_id,eu.source,eu.eligible,eu.boundary_json,
            ({EXECUTION_EVIDENCE_CURRENT_SQL}) FROM execution_units eu WHERE eu.id=?""",
                (row[5],),
            ).fetchone()
            if row[5]
            else None
        )
        if unit:
            inputs["execution"] = list(unit)
            grouping = self.conn.execute(
                "SELECT task_archetype_id,rule_score,mixed,features_json FROM execution_unit_archetypes WHERE execution_unit_id=?",
                (row[5],),
            ).fetchone()
            inputs["execution_grouping"] = list(grouping) if grouping else None
            try:
                features = json.loads(grouping[3] or '{}') if grouping else {}
                intent = features.get('task_intent') or {}
                intent_summary = {key: intent.get(key) for key in ('state', 'family', 'basis', 'rule_version')}
                rule_version = features.get('rule_version')
            except (ValueError, AttributeError):
                intent_summary, rule_version = {}, None
            refs.append(
                LearningReference(
                    kind="Execution",
                    id=row[5],
                    relationship="linked_execution",
                    evidence_class="recorded",
                    data={
                        "session_id": unit[0],
                        "task_grouping": (
                            {
                                "task_archetype_id": grouping[0],
                                "rule_score": grouping[1],
                                "mixed": bool(grouping[2]),
                                "rule_version": rule_version,
                                "task_intent": intent_summary,
                                "applicability": "unassessed",
                            }
                            if grouping
                            else None
                        ),
                    },
                )
            )
            try:
                assessment = json.loads(unit[3] or "{}").get("assessment") or {}
                if not isinstance(assessment, dict):
                    assessment = {}
                checks = assessment.get("checks", [])
                if (
                    not isinstance(checks, list)
                    or len(checks) > 300
                    or any(not isinstance(item, dict) for item in checks)
                ):
                    assessment = {}
            except (ValueError, AttributeError):
                assessment = {}
            result.verification_state = (
                str(assessment.get("verification") or "unknown") if unit[4] else "pending"
            )
            if unit[1] == "mcp_report":
                result.verification_state = "unavailable"
            else:
                result.references_truncated = self._execution_references(row[5], assessment, refs)
        else:
            assessment = {}
        # Selection is an offer recorded at task start, not proof of use.
        selections = json.loads(row[7] or "[]")
        result.references_truncated |= len(selections) > 20
        for selected in selections[:20]:
            version_id = selected.get("version_id")
            if version_id:
                refs.append(
                    LearningReference(
                        kind="SkillVersion",
                        id=version_id,
                        relationship=(
                            "selected_by_caller"
                            if selected.get("applicability_basis") == "caller_selected"
                            else "recorded_version_offer"
                        ),
                        evidence_class=(
                            "recorded_selection"
                            if selected.get("applicability_basis") == "caller_selected"
                            else "selection_provenance_unknown"
                        ),
                        data={
                            "skill_id": selected.get("skill_id"),
                            "applicability_basis": selected.get("applicability_basis"),
                        },
                    )
                )
        if row[0] == "completed":
            if row[4]:
                reason = "runtime_identity_conflict"
            elif not unit or unit[0] != row[3] or unit[1] == "mcp_report":
                reason = "captured_execution_unavailable"
            elif not unit[4]:
                reason = "execution_evidence_pending"
            elif (
                row[2] is not None
                and result.verification_state in {"passed", "failed"}
                and bool(row[2]) != (result.verification_state == "passed")
            ):
                reason = "reported_and_observed_checks_conflict"
            elif row[1] != "success":
                reason = "task_not_reported_success"
            elif (
                not unit[2]
                or assessment.get("boundary") != "closed"
                or result.verification_state != "passed"
                or assessment.get("pending_check_step_ids")
                or not assessment.get("checks")
                or any(
                    check.get("exit_code") != 0 or check.get("invalidated")
                    for check in assessment["checks"]
                )
            ):
                reason = "current_passing_checks_unavailable"
            else:
                reason = self._procedure_decisions(
                    Path(row[6]), row[5], result, inputs, packets=packets
                )
        if not result.decisions:
            result.decisions = [MaintenanceDecision(action="abstain", reason=reason)]
        result.references_truncated |= len(refs) > _REFERENCE_LIMIT
        result.references = refs[:_REFERENCE_LIMIT]
        # Bind source identities/checks and exact registry snapshots. Exclude
        # global mutation counters, which this receipt itself advances.
        inputs.update(
            policy=_POLICY_VERSION,
            decisions=[item.model_dump(mode="json") for item in result.decisions],
            references=[item.model_dump(mode="json") for item in result.references],
        )
        result.input_hash = hashlib.sha256(_json(inputs).encode()).hexdigest()
        result.assessment_id = (
            "skill_learning_"
            + hashlib.sha256(f"{task_id}:{result.input_hash}".encode()).hexdigest()[:32]
        )
        result.inspection_seconds = perf_counter() - started
        return result

    def _procedure_decisions(
        self,
        path: Path,
        execution_id: str,
        result: SkillCompletionAssessment,
        inputs: dict,
        *,
        packets: dict[str, dict] | None = None,
    ) -> str:
        from reflect.skill_extraction import _project_skill_discovery_evidence

        key = str(path)
        base = packets.get(key) if packets is not None else None
        if base is None:
            base = _project_skill_discovery_evidence(self.conn, path, "all")
            if packets is not None:
                packets[key] = base
        groups = [
            item
            for item in base["procedure_evidence"]["procedures"]
            if execution_id in item["execution_ids"]
        ]
        if len(groups) != 1:
            return "task_not_in_bounded_checked_procedure"
        packet = {
            **base,
            "procedure_evidence": {**base["procedure_evidence"], "procedures": groups},
            "actionable_leads": [],
        }
        prepared, decisions = SkillMaintenancePlanner(self.conn).prepare(packet)
        inputs["procedure"] = prepared["procedure_evidence"]
        # The full snapshot is only hashed. Instruction bodies are never stored
        # in a completion receipt or returned as new executable guidance.
        inputs["registry"] = prepared["maintenance"]
        result.decisions = decisions
        for group in prepared["procedure_evidence"]["procedures"]:
            result.authoring_required = True
            signature = procedure_contract(group).signature_hash
            existing = [
                item
                for item in prepared["maintenance"]["existing_skills"]
                if item["contract_signature"] == signature
            ]
            target = (
                MaintenanceTarget.model_validate(
                    {key: existing[0][key] for key in MaintenanceTarget.model_fields}
                )
                if len(existing) == 1
                else None
            )
            result.decisions.append(
                MaintenanceDecision(
                    action="abstain",
                    reason="proposal_authoring_not_requested",
                    contract_signature=signature,
                    base=target,
                    checked_execution_count=sum(
                        item.get("verification") == "passed" and not item.get("signals_truncated")
                        for item in group["supporting_examples"]
                    ),
                    source_execution_ids=group["execution_ids"],
                    source_session_ids=group["session_ids"],
                )
            )
        for decision in result.decisions:
            if decision.base:
                result.references.append(
                    LearningReference(
                        kind="SkillVersion",
                        id=decision.base.version_id,
                        relationship="assesses_base_version",
                        evidence_class="derived",
                        data=decision.base.model_dump(mode="json"),
                    )
                )
            for uid in decision.source_execution_ids:
                session = self.conn.execute(
                    "SELECT session_id FROM execution_units WHERE id=?", (uid,)
                ).fetchone()
                result.references.append(
                    LearningReference(
                        kind="Execution",
                        id=uid,
                        relationship="procedure_evidence",
                        evidence_class="derived",
                        data={"session_id": session[0] if session else None},
                    )
                )
        return "insufficient_observed_checks"

    def _execution_references(
        self, execution_id: str, assessment: dict, refs: list[LearningReference]
    ) -> bool:
        truncated = len(assessment.get("checks", [])) > 10
        for check in assessment.get("checks", [])[:10]:
            if check.get("step_id"):
                refs.append(
                    LearningReference(
                        kind="Check",
                        id=check["step_id"],
                        relationship="recorded_check",
                        evidence_class="observed_check",
                        data={
                            "execution_unit_id": execution_id,
                            **{key: check.get(key) for key in ("exit_code", "invalidated")},
                        },
                    )
                )
        rows = self.conn.execute(
            """SELECT DISTINCT path.id,path.label FROM execution_unit_steps eus
            JOIN tool_calls tc ON tc.step_id=eus.step_id
            JOIN graph_nodes call ON call.identity_key='tool_call:'||tc.id AND call.kind='ToolCall'
            JOIN graph_edges edge ON edge.source_node_id=call.id AND edge.kind='touched_path'
            JOIN graph_nodes path ON path.id=edge.target_node_id AND path.kind='Path'
            WHERE eus.execution_unit_id=? AND NOT EXISTS(SELECT 1 FROM pending_refresh pending
                WHERE pending.session_id=eus.session_id AND pending.phase='graph')
            ORDER BY path.id LIMIT 21""",
            (execution_id,),
        ).fetchall()
        truncated |= len(rows) > 20
        for identity, label in rows[:20]:
            refs.append(
                LearningReference(
                    kind="Path",
                    id=identity,
                    relationship="captured_file_activity",
                    evidence_class="recorded",
                    data={"label": label, "execution_unit_id": execution_id},
                )
            )
        usages = self.conn.execute(
            """SELECT id,skill_version_id,state,source_kind,source_id
            FROM skill_usage WHERE execution_unit_id=? ORDER BY observed_at DESC,id LIMIT 21""",
            (execution_id,),
        ).fetchall()
        truncated |= len(usages) > 20
        for uid, version, state, source, source_id in usages[:20]:
            refs.append(
                LearningReference(
                    kind="Evidence",
                    id=uid,
                    relationship="captured_skill_reference",
                    evidence_class=state,
                    data={
                        "skill_version_id": version,
                        "source_kind": source,
                        "source_id": source_id,
                        "execution_unit_id": execution_id,
                    },
                )
            )
        return truncated

    def record(self, task_id: str) -> SkillCompletionAssessment:
        """Canonical-writer operation; the caller owns transaction and commit."""
        if not self.conn.execute(
            "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='mcp_task_runs'"
        ).fetchone():
            raise RuntimeError("Skill completion receipts require the canonical writer")
        return self._persist(self._collect(task_id))

    def _persist(self, result: SkillCompletionAssessment) -> SkillCompletionAssessment:
        task_id = result.task_run_id
        if (
            self.conn.execute("SELECT status FROM mcp_task_runs WHERE id=?", (task_id,)).fetchone()[
                0
            ]
            != "completed"
        ):
            raise ValueError("Only completed tasks can record a learning assessment")
        now = utc_now()
        self.conn.execute(
            """INSERT OR IGNORE INTO improvement_events
            (id,entity_type,entity_id,event_type,actor,details_json,created_at) VALUES (?,'mcp_task_run',?,?,'reflect',?,?)""",
            (result.assessment_id, task_id, _EVENT, _json(result.model_dump(mode="json")), now),
        )
        self.conn.execute(
            """INSERT INTO store_metadata(key,value,updated_at) VALUES (?,?,?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at
            WHERE store_metadata.value!=excluded.value""",
            (self._key(task_id), result.assessment_id, now),
        )
        return result

    def refresh(self, session_ids: set[str]) -> dict[str, int]:
        if not session_ids:
            return {"assessed": 0, "truncated": 0}
        # Canonical completion projection drains at most 100 events per batch.
        # Bound refresh work too; older deferred tasks remain explicitly visible.
        rows = self.conn.execute(
            """SELECT id FROM mcp_task_runs WHERE status='completed'
            AND runtime_session_id IN (SELECT value FROM json_each(?))
            ORDER BY completed_at DESC,id LIMIT ?""",
            (_json(sorted(session_ids)), _TASK_LIMIT + 1),
        ).fetchall()
        packets: dict[str, dict] = {}
        for (task_id,) in rows[:_TASK_LIMIT]:
            self._persist(self._collect(task_id, packets=packets))
        return {"assessed": min(len(rows), _TASK_LIMIT), "truncated": int(len(rows) > _TASK_LIMIT)}

    def inspect(self, task_or_assessment_id: str) -> dict | None:
        identity = (
            task_or_assessment_id
            if task_or_assessment_id.startswith("skill_learning_")
            else self.latest_id(task_or_assessment_id)
        )
        row = (
            self.conn.execute(
                """SELECT entity_id,details_json,created_at FROM improvement_events
            WHERE id=? AND event_type=? AND entity_type='mcp_task_run' """,
                (identity, _EVENT),
            ).fetchone()
            if identity
            else None
        )
        if row is None:
            return None
        result = SkillCompletionAssessment.model_validate_json(row[1])
        if result.assessment_id != identity or result.task_run_id != row[0]:
            raise ValueError("Learning receipt identity does not match its source")
        try:
            current = self._collect(row[0])
            current_hash = current.input_hash
        except KeyError:
            current_hash = None
        if current_hash == result.input_hash and current.model_dump(
            exclude={"inspection_seconds", "recorded_at"}
        ) != result.model_dump(exclude={"inspection_seconds", "recorded_at"}):
            raise ValueError("Learning receipt does not match its canonical source assessment")
        nodes = [
            {"id": identity, "kind": "Assessment", "label": "Skill maintenance assessment"},
            {"id": row[0], "kind": "Task", "label": row[0]},
        ]
        edges = [
            {
                "source": identity,
                "target": row[0],
                "kind": "assessed_task",
                "evidence_class": "derived",
            }
        ]
        seen = set()
        truncated = result.references_truncated

        def add_node(kind, source_id, data=None):
            nonlocal truncated
            node_id = f"{kind}:{source_id}"
            if node_id not in seen:
                if len(nodes) >= 64:
                    truncated = True
                    return None
                nodes.append({"id": node_id, "kind": kind, "label": source_id, "data": data or {}})
                seen.add(node_id)
            return node_id

        for ref in result.references:
            node_id = add_node(ref.kind, ref.id, ref.data)
            if node_id is None:
                continue
            source = (
                row[0]
                if ref.relationship
                in {
                    "selected_by_caller",
                    "recorded_version_offer",
                    "reported_session",
                    "linked_execution",
                }
                else identity
            )
            if ref.data.get("execution_unit_id"):
                source = f"Execution:{ref.data['execution_unit_id']}"
            edges.append(
                {
                    "source": source,
                    "target": node_id,
                    "kind": ref.relationship,
                    "evidence_class": ref.evidence_class,
                }
            )
            if ref.kind == "Evidence" and ref.data.get("skill_version_id"):
                version = add_node("SkillVersion", ref.data["skill_version_id"])
                if version:
                    edges.append(
                        {
                            "source": node_id,
                            "target": version,
                            "kind": "references_version",
                            "evidence_class": ref.evidence_class,
                        }
                    )
            if ref.kind == "Execution" and ref.data.get("session_id"):
                session = add_node("Session", ref.data["session_id"])
                if session:
                    edges.append(
                        {
                            "source": node_id,
                            "target": session,
                            "kind": "belongs_to_session",
                            "evidence_class": "recorded",
                        }
                    )
        return {
            **result.model_dump(mode="json"),
            "recorded_at": row[2],
            "evidence_state": (
                "unavailable"
                if current_hash is None
                else "current"
                if current_hash == result.input_hash
                else "stale"
            ),
            "graph": {"nodes": nodes, "edges": edges, "truncated": truncated},
        }
