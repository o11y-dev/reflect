from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any

from reflect.improvements.analysis_scope import AnalysisScope
from reflect.improvements.models import (
    EvidenceRef,
    FindingEvidenceLedger,
    ImprovementScope,
    ImprovementSummary,
    ObservationDraft,
    ObservationRecord,
    ObservationSessionRef,
    ObservationStatus,
    RuleDefinition,
    RuleSummary,
    WorkflowCandidateRecord,
    WorkflowDeploymentState,
    WorkflowEvidenceLedger,
    WorkflowExecutionUnitRecord,
    WorkflowInstallationState,
    WorkflowLifecycleProjection,
    WorkflowMeasurementState,
    WorkflowProposal,
    WorkflowProvenanceSession,
    WorkflowStatus,
)
from reflect.improvements.scope import session_scope_predicate
from reflect.improvements.workflow_identity import WorkflowIdentity
from reflect.store.pending_refresh import analysis_coverage, derived_analysis_state
from reflect.store.sqlite import snapshot_incomplete
from reflect.store.user_state import UserStateSnapshot

_ACTIVE_OBSERVATION_STATUSES = {
    ObservationStatus.NEW.value,
    ObservationStatus.ACKNOWLEDGED.value,
    ObservationStatus.PROPOSAL_READY.value,
    ObservationStatus.APPROVED.value,
    ObservationStatus.ACTIVE.value,
    ObservationStatus.REGRESSED.value,
}

_CANDIDATE_SELECT_SQL = """
    SELECT wc.id, wc.observation_id, wc.action_type, wc.title, wc.hypothesis,
           wc.scope, wc.risk, wc.content_json, wc.contract_signature,
           wc.revision_hash, wc.confidence, wc.target_metric, wc.target_value,
           wc.measurement_window, wc.status, wc.checks_json, wc.provenance_json,
           wc.created_at, wc.updated_at, wc.task_archetype_id,
           (SELECT i.id FROM interventions i
            JOIN workflow_versions wv ON wv.id = i.workflow_version_id
            WHERE wv.candidate_id = wc.id AND i.status = 'active'
            ORDER BY i.created_at DESC LIMIT 1)
    FROM workflow_candidates wc
"""

_CANDIDATE_ORDER_SQL = """
    ORDER BY CASE wc.status
      WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 WHEN 'active' THEN 2 ELSE 3 END,
      wc.confidence DESC, wc.updated_at DESC, wc.id ASC
"""


def utc_now() -> str:
    return datetime.now(tz=UTC).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def _observation_id(draft: ObservationDraft) -> str:
    identity = ":".join(
        (
            draft.rule_id,
            str(draft.rule_version),
            draft.scope_type,
            draft.scope_id,
            draft.fingerprint,
        )
    )
    return f"obs_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24]}"


class ImprovementRepository:
    """SQLite persistence for the versioned improvement ledger."""

    def __init__(self, conn: sqlite3.Connection, *, review_state: UserStateSnapshot | None = None):
        self.conn = conn
        from reflect.store.snapshots import active_review_state
        self.review_state = review_state if review_state is not None else active_review_state(conn)
        self._has_state_attachment = self.review_state is not None and any(
            row[1] == 'user_state' for row in conn.execute('PRAGMA database_list')
        )

    def sync_rule_definitions(self, definitions: Iterable[RuleDefinition], *, now: str) -> None:
        for definition in definitions:
            self.conn.execute(
                """
                INSERT INTO rule_definitions(
                  id, version, category, title, description, detector_config_json,
                  required_signals_json, lifecycle_state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id, version) DO UPDATE SET
                  category = excluded.category,
                  title = excluded.title,
                  description = excluded.description,
                  detector_config_json = excluded.detector_config_json,
                  required_signals_json = excluded.required_signals_json,
                  lifecycle_state = excluded.lifecycle_state,
                  updated_at = excluded.updated_at
                """,
                (
                    definition.id,
                    definition.version,
                    definition.category,
                    definition.title,
                    definition.description,
                    _json(definition.detector_config),
                    _json(definition.required_signals),
                    definition.lifecycle_state,
                    now,
                    now,
                ),
            )

    def retire_rule(self, rule_id: str, *, now: str) -> int:
        """Retire a detector while retaining its historical evidence."""

        self.conn.execute(
            """
            UPDATE rule_definitions
            SET lifecycle_state = 'retired', updated_at = ?
            WHERE id = ?
            """,
            (now, rule_id),
        )
        cursor = self.conn.execute(
            f"""
            UPDATE observations
            SET status = 'resolved', updated_at = ?, last_evaluated_at = ?
            WHERE rule_id = ?
              AND status IN ({",".join("?" for _ in _ACTIVE_OBSERVATION_STATUSES)})
            """,
            (now, now, rule_id, *_ACTIVE_OBSERVATION_STATUSES),
        )
        self.conn.execute(
            """
            UPDATE workflow_candidates
            SET status = 'stale',
                checks_json = json_set(
                  COALESCE(NULLIF(checks_json, ''), '{}'),
                  '$.stale_reason',
                  'source_rule_retired'
                ),
                updated_at = ?
            WHERE status = 'pending'
              AND observation_id IN (
                SELECT id FROM observations WHERE rule_id = ?
              )
            """,
            (now, rule_id),
        )
        return int(cursor.rowcount or 0)

    def list_rule_summaries(self) -> list[RuleSummary]:
        rows = self.conn.execute(
            """
            SELECT rd.id, rd.version, rd.category, rd.title, rd.description,
                   rd.detector_config_json, rd.required_signals_json, rd.lifecycle_state,
                   COUNT(DISTINCT o.id) AS observation_count,
                   COUNT(DISTINCT CASE
                     WHEN o.status IN ('new', 'acknowledged', 'proposal_ready', 'approved', 'active', 'regressed')
                     THEN o.id END) AS open_observation_count,
                   COUNT(DISTINCT json_extract(wc.content_json, '$.slug')) AS candidate_count,
                   MAX(o.last_evaluated_at) AS last_evaluated_at
            FROM rule_definitions rd
            LEFT JOIN observations o ON o.rule_id = rd.id AND o.rule_version = rd.version
            LEFT JOIN workflow_candidates wc ON wc.observation_id = o.id
            GROUP BY rd.id, rd.version
            ORDER BY rd.category, rd.title, rd.version DESC
            """
        ).fetchall()
        return [
            RuleSummary(
                id=row[0],
                version=int(row[1]),
                category=row[2],
                title=row[3],
                description=row[4],
                detector_config=_loads(row[5], {}),
                required_signals=_loads(row[6], []),
                lifecycle_state=row[7],
                observation_count=int(row[8]),
                open_observation_count=int(row[9]),
                candidate_count=int(row[10]),
                last_evaluated_at=row[11],
            )
            for row in rows
        ]

    def upsert_observation(self, draft: ObservationDraft, *, now: str) -> str:
        observation_id = _observation_id(draft)
        source_sessions = draft.source_sessions or self._session_refs_from_evidence(draft.evidence)
        source_times = self._session_source_times(source_sessions)
        source_seen_at = max(source_times.values(), default=now)
        self.conn.execute(
            """
            INSERT INTO observations(
              id, rule_id, rule_version, scope_type, scope_id, repo_id, category,
              title, summary, metric_name, metric_value, metric_unit, metric_direction,
              baseline_value, baseline_query_json, impact_score, severity, confidence,
              first_seen_at, last_seen_at, last_evaluated_at, occurrence_count,
              affected_session_count, status, actionability, fingerprint, created_at, updated_at
            ) VALUES (
              ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
              'new', ?, ?, ?, ?
            )
            ON CONFLICT(id) DO UPDATE SET
              repo_id = excluded.repo_id,
              category = excluded.category,
              title = excluded.title,
              summary = excluded.summary,
              metric_name = excluded.metric_name,
              metric_value = excluded.metric_value,
              metric_unit = excluded.metric_unit,
              metric_direction = excluded.metric_direction,
              baseline_value = excluded.baseline_value,
              baseline_query_json = excluded.baseline_query_json,
              impact_score = excluded.impact_score,
              severity = excluded.severity,
              confidence = excluded.confidence,
              last_seen_at = excluded.last_seen_at,
              last_evaluated_at = excluded.last_evaluated_at,
              occurrence_count = excluded.occurrence_count,
              affected_session_count = excluded.affected_session_count,
              status = CASE WHEN observations.status = 'resolved' THEN 'new' ELSE observations.status END,
              actionability = excluded.actionability,
              updated_at = excluded.updated_at
            """,
            (
                observation_id,
                draft.rule_id,
                draft.rule_version,
                draft.scope_type,
                draft.scope_id,
                draft.repo_id,
                draft.category,
                draft.title,
                draft.summary,
                draft.metric_name,
                draft.metric_value,
                draft.metric_unit,
                draft.metric_direction,
                draft.baseline_value,
                _json(draft.baseline_query),
                draft.impact_score,
                draft.severity.value,
                draft.confidence,
                source_seen_at,
                source_seen_at,
                now,
                draft.occurrence_count,
                draft.affected_session_count,
                draft.actionability,
                draft.fingerprint,
                now,
                now,
            ),
        )
        self._replace_evidence(observation_id, draft.evidence[:20], now=now)
        self._replace_observation_sessions(
            observation_id,
            source_sessions,
            source_times=source_times,
            now=now,
        )
        return observation_id

    def resolve_missing(
        self,
        definition: RuleDefinition,
        seen_ids: set[str],
        *,
        now: str,
        scope: AnalysisScope | None = None,
    ) -> int:
        if scope is not None and scope.session_ids == set():
            return 0
        placeholders = ",".join("?" for _ in seen_ids)
        query = """
            UPDATE observations
            SET status = 'resolved', last_evaluated_at = ?, updated_at = ?
            WHERE rule_id = ? AND rule_version = ?
              AND status IN ({statuses})
        """.format(statuses=",".join("?" for _ in _ACTIVE_OBSERVATION_STATUSES))
        params: list[Any] = [
            now,
            now,
            definition.id,
            definition.version,
            *_ACTIVE_OBSERVATION_STATUSES,
        ]
        if seen_ids:
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(seen_ids))
        scope_predicate = scope.observation_predicate() if scope else "1=1"
        query += f" AND {scope_predicate}"
        resolved = self.conn.execute(query, params).rowcount
        self.conn.execute(
            f"""
            UPDATE workflow_candidates
            SET status = 'stale',
                checks_json = json_set(
                  COALESCE(NULLIF(checks_json, ''), '{{}}'),
                  '$.stale_reason',
                  'source_observation_resolved'
                ),
                updated_at = ?
            WHERE status = 'pending'
              AND observation_id IN (
                SELECT id FROM observations
                WHERE rule_id = ? AND rule_version = ? AND status = 'resolved'
                  AND last_evaluated_at = ? AND {scope_predicate}
              )
            """,
            (now, definition.id, definition.version, now),
        )
        return resolved

    def ensure_candidate(
        self,
        observation_id: str,
        *,
        proposal: WorkflowProposal,
        now: str,
    ) -> str:
        row = self.conn.execute(
            """
            SELECT rule_id, occurrence_count, affected_session_count, confidence,
                   scope_type, scope_id
            FROM observations WHERE id = ?
            """,
            (observation_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Observation not found: {observation_id}")
        rule_id, occurrence_count, affected_session_count, confidence, scope_type, scope_id = row
        existing = self.conn.execute(
            """
            SELECT id, status, checks_json, provenance_json
            FROM workflow_candidates
            WHERE observation_id = ? AND action_type = ?
            """,
            (observation_id, proposal.action_type),
        ).fetchone()
        source_kind = str((proposal.content.get("source") or {}).get("kind") or "rule_blueprint")
        identity = WorkflowIdentity.from_content(proposal.title, proposal.content)
        provenance = {
            "observation_id": observation_id,
            "rule_id": rule_id,
            "source": source_kind,
        }
        if existing:
            if _loads(existing[3], {}).get("source") == "user_authored":
                # A later detector proposal cannot replace explicit user instructions.
                return str(existing[0])
            checks = _loads(existing[2], {})
            if existing[1] == WorkflowStatus.STALE.value and checks.get("stale_reason") == "source_observation_resolved":
                checks.pop("stale_reason", None)
                self.conn.execute(
                    """
                    UPDATE workflow_candidates
                    SET status = 'pending', checks_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (_json(checks), now, existing[0]),
                )
                self.conn.execute(
                    """
                    UPDATE observations
                    SET status = 'proposal_ready', updated_at = ?
                    WHERE id = ? AND status = 'new'
                    """,
                    (now, observation_id),
                )
            if existing[1] == WorkflowStatus.PENDING.value:
                self.conn.execute(
                    """
                    UPDATE workflow_candidates
                    SET title = ?, hypothesis = ?, risk = ?, content_json = ?,
                        contract_signature = ?, revision_hash = ?, confidence = ?,
                        target_metric = ?, target_value = ?, measurement_window = ?,
                        provenance_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        proposal.title,
                        proposal.hypothesis,
                        proposal.risk,
                        _json(proposal.content),
                        identity.contract_signature,
                        identity.revision_hash,
                        float(confidence or 0),
                        proposal.target_metric,
                        proposal.target_value,
                        proposal.measurement_window,
                        _json(provenance),
                        now,
                        existing[0],
                    ),
                )
            return str(existing[0])
        candidate_id = f"wf_{hashlib.sha256((observation_id + ':workflow').encode('utf-8')).hexdigest()[:24]}"
        self.conn.execute(
            """
            INSERT INTO workflow_candidates(
              id, observation_id, action_type, title, hypothesis, scope, risk,
              content_json, contract_signature, revision_hash, confidence,
              target_metric, target_value, measurement_window, status, checks_json,
              provenance_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                candidate_id,
                observation_id,
                proposal.action_type,
                proposal.title,
                proposal.hypothesis,
                f"{scope_type}:{scope_id}",
                proposal.risk,
                _json(proposal.content),
                identity.contract_signature,
                identity.revision_hash,
                float(confidence or 0),
                proposal.target_metric,
                proposal.target_value,
                proposal.measurement_window,
                _json({"schema": "valid", "review_required": True}),
                _json(provenance),
                now,
                now,
            ),
        )
        self.conn.execute(
            """
            UPDATE observations
            SET status = CASE WHEN status = 'new' THEN 'proposal_ready' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (now, observation_id),
        )
        self.record_event(
            entity_type="workflow_candidate",
            entity_id=candidate_id,
            event_type="created_pending",
            details={"observation_id": observation_id},
            now=now,
        )
        return candidate_id

    def stage_candidate(
        self,
        observation_id: str,
        *,
        title: str,
        hypothesis: str,
        content: dict[str, Any],
        confidence: float,
        target_metric: str,
        scope: str = "user:local",
        now: str,
    ) -> str:
        candidate_id = f"wf_{hashlib.sha256((observation_id + ':workflow').encode('utf-8')).hexdigest()[:24]}"
        identity = WorkflowIdentity.from_content(title, content)
        self.conn.execute(
            """
            INSERT INTO workflow_candidates(
              id, observation_id, action_type, title, hypothesis, scope, risk,
              content_json, contract_signature, revision_hash, confidence, target_metric,
              measurement_window, status, checks_json, provenance_json, created_at, updated_at
            ) VALUES (?, ?, 'workflow', ?, ?, ?, 'low', ?, ?, ?, ?, ?, 10, 'pending', ?, ?, ?, ?)
            ON CONFLICT(observation_id, action_type) DO UPDATE SET
              title = CASE WHEN workflow_candidates.status = 'pending' THEN excluded.title ELSE workflow_candidates.title END,
              hypothesis = CASE WHEN workflow_candidates.status = 'pending' THEN excluded.hypothesis ELSE workflow_candidates.hypothesis END,
              content_json = CASE WHEN workflow_candidates.status = 'pending' THEN excluded.content_json ELSE workflow_candidates.content_json END,
              contract_signature = CASE WHEN workflow_candidates.status = 'pending' THEN excluded.contract_signature ELSE workflow_candidates.contract_signature END,
              revision_hash = CASE WHEN workflow_candidates.status = 'pending' THEN excluded.revision_hash ELSE workflow_candidates.revision_hash END,
              confidence = MAX(workflow_candidates.confidence, excluded.confidence),
              updated_at = excluded.updated_at
            """,
            (
                candidate_id,
                observation_id,
                title,
                hypothesis,
                scope,
                _json(content),
                identity.contract_signature,
                identity.revision_hash,
                confidence,
                target_metric,
                _json({"schema": "valid", "review_required": True}),
                _json(
                    {
                        "observation_id": observation_id,
                        "source": (content.get("source") or {}).get("kind", "skill_extraction"),
                    }
                ),
                now,
                now,
            ),
        )
        self.conn.execute(
            """
            UPDATE observations
            SET status = CASE WHEN status = 'new' THEN 'proposal_ready' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (now, observation_id),
        )
        # A new evidence variant must not resurrect a dismissed inventory row.
        dismissal = self.conn.execute(
            """SELECT json_extract(checks_json, '$.dismissal.batch') FROM workflow_candidates
               WHERE contract_signature=? AND status='rejected'
                 AND json_extract(checks_json, '$.dismissal.batch') IS NOT NULL LIMIT 1""",
            (identity.contract_signature,),
        ).fetchone()
        if dismissal:
            observation_status = self.conn.execute(
                "SELECT status FROM observations WHERE id=?", (observation_id,),
            ).fetchone()[0]
            changed = self.conn.execute(
                """UPDATE workflow_candidates SET status='rejected',
                   checks_json=json_set(checks_json, '$.dismissal', json(?))
                   WHERE id=? AND status='pending'""",
                (_json({"batch": dismissal[0], "previous_status": "pending",
                        "observation_status": observation_status}), candidate_id),
            ).rowcount
            if changed:
                self.conn.execute("UPDATE observations SET status='rejected' WHERE id=?", (observation_id,))
        return candidate_id

    def list_observations(
        self,
        *,
        limit: int = 50,
        status: str | None = None,
        include_resolved: bool = False,
        scope: ImprovementScope | None = None,
    ) -> list[ObservationRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("o.status = ?")
            params.append(status)
        elif not include_resolved:
            clauses.append("o.status NOT IN ('resolved', 'dismissed', 'rejected', 'rolled_back')")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        if scope is None:
            rows = self.conn.execute(
                f"""
                SELECT o.id, o.rule_id, o.rule_version, o.scope_type, o.scope_id, o.repo_id,
                       o.fingerprint, o.category, o.title, o.summary, o.metric_name,
                       o.metric_value, o.metric_unit, o.metric_direction, o.baseline_value,
                       o.baseline_query_json, o.impact_score, o.severity, o.confidence,
                       o.occurrence_count, o.affected_session_count, o.actionability,
                       o.status, o.first_seen_at, o.last_seen_at, o.last_evaluated_at,
                       o.suppression_reason, o.suppressed_until, wc.id, wc.status
                FROM observations o
                LEFT JOIN workflow_candidates wc ON wc.observation_id = o.id
                {where}
                ORDER BY o.impact_score DESC, o.last_seen_at DESC
                LIMIT ?
                """,
                (*params, max(1, min(limit, 500))),
            ).fetchall()
            return [self._observation_from_row(row) for row in rows]

        session_predicate, session_params = session_scope_predicate(scope, alias="s")
        rows = self.conn.execute(
            f"""
            SELECT o.id, o.rule_id, o.rule_version, o.scope_type, o.scope_id, o.repo_id,
                   o.fingerprint, o.category, o.title, o.summary, o.metric_name,
                   o.metric_value, o.metric_unit, o.metric_direction, o.baseline_value,
                   o.baseline_query_json, o.impact_score, o.severity, o.confidence,
                   o.occurrence_count, o.affected_session_count, o.actionability,
                   o.status, o.first_seen_at, o.last_seen_at, o.last_evaluated_at,
                   o.suppression_reason, o.suppressed_until, wc.id, wc.status,
                   scoped.affected_sessions, scoped.occurrences, scoped.latest_source_at
            FROM observations o
            LEFT JOIN workflow_candidates wc ON wc.observation_id = o.id
            JOIN (
              SELECT os.observation_id,
                     COUNT(DISTINCT os.session_id) AS affected_sessions,
                     COALESCE(SUM(os.occurrence_count), 0) AS occurrences,
                     MAX(os.latest_source_at) AS latest_source_at
              FROM observation_sessions os
              JOIN sessions s ON s.id = os.session_id
              WHERE {session_predicate}
              GROUP BY os.observation_id
            ) scoped ON scoped.observation_id = o.id
            {where}
            ORDER BY
              CASE o.status
                WHEN 'regressed' THEN 0
                WHEN 'active' THEN 1
                WHEN 'approved' THEN 2
                WHEN 'proposal_ready' THEN 3
                WHEN 'acknowledged' THEN 4
                WHEN 'new' THEN 5
                ELSE 9
              END,
              CASE WHEN wc.id IS NULL THEN 1 ELSE 0 END,
              scoped.affected_sessions DESC,
              scoped.latest_source_at DESC,
              o.confidence DESC,
              o.impact_score DESC
            LIMIT ?
            """,
            (*session_params, *params, max(1, min(limit, 500))),
        ).fetchall()
        eligible = scope.eligible_session_count
        scoped: list[ObservationRecord] = []
        for row in rows:
            observation = self._observation_from_row(row)
            affected = int(row[30] or 0)
            summary = observation.summary
            if affected != observation.affected_session_count:
                summary = (
                    f"{affected} supporting session(s) match {scope.label}; "
                    f"the durable observation contains "
                    f"{observation.affected_session_count} session(s) overall. {summary}"
                )
            scoped.append(
                observation.model_copy(
                    update={
                        "summary": summary,
                        "scope_affected_session_count": affected,
                        "scope_occurrence_count": int(row[31] or 0),
                        "eligible_session_count": eligible,
                        "affected_session_ratio": (
                            float(affected) / eligible if eligible else 0.0
                        ),
                        "latest_source_at": str(row[32]) if row[32] else None,
                        "resolved_scope": scope,
                    }
                )
            )
        return scoped

    def get_observation(self, observation_id: str) -> ObservationRecord | None:
        query = """
            SELECT o.id, o.rule_id, o.rule_version, o.scope_type, o.scope_id, o.repo_id,
                   o.fingerprint, o.category, o.title, o.summary, o.metric_name,
                   o.metric_value, o.metric_unit, o.metric_direction, o.baseline_value,
                   o.baseline_query_json, o.impact_score, o.severity, o.confidence,
                   o.occurrence_count, o.affected_session_count, o.actionability,
                   o.status, o.first_seen_at, o.last_seen_at, o.last_evaluated_at,
                   o.suppression_reason, o.suppressed_until, wc.id, wc.status
            FROM observations o
            LEFT JOIN workflow_candidates wc ON wc.observation_id = o.id
            WHERE o.id = ?
            """
        rows = self.conn.execute(query, (observation_id,)).fetchall()
        if not rows and self._has_state_attachment:
            query = query.replace('FROM observations o', 'FROM user_state.observations o').replace(
                'LEFT JOIN workflow_candidates wc', 'LEFT JOIN user_state.workflow_candidates wc')
            rows = self.conn.execute(query, (observation_id,)).fetchall()
        return self._observation_from_row(rows[0]) if rows else None

    def observation_provenance_session_count(self, observation_ids: Iterable[str]) -> int:
        ids = sorted({str(item) for item in observation_ids if str(item)})
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        return int(
            self.conn.execute(
                f"SELECT COUNT(DISTINCT session_id) FROM observation_sessions WHERE observation_id IN ({placeholders})",
                ids,
            ).fetchone()[0]
        )

    def finding_evidence_ledger(
        self,
        observation_id: str,
        observation_ids: Iterable[str],
        *,
        candidate_id: str | None = None,
        scope: ImprovementScope | None = None,
        limit: int = 50,
    ) -> FindingEvidenceLedger:
        if self.get_observation(observation_id) is None:
            raise KeyError(f"Observation not found: {observation_id}")
        return self._build_finding_evidence_ledger(
            observation_id,
            observation_ids,
            candidate_id=candidate_id,
            scope=scope,
            limit=limit,
        )

    def _build_finding_evidence_ledger(
        self,
        observation_id: str,
        observation_ids: Iterable[str],
        *,
        candidate_id: str | None,
        scope: ImprovementScope | None,
        limit: int,
    ) -> FindingEvidenceLedger:
        ids = sorted(
            {
                str(item)
                for item in observation_ids
                if str(item)
            }
        )
        if not ids:
            raise KeyError(f"Finding not found: {observation_id}")
        placeholders = ",".join("?" for _ in ids)
        clauses = [f"os.observation_id IN ({placeholders})"]
        params: list[object] = list(ids)
        if scope is not None:
            predicate, scope_params = session_scope_predicate(scope, alias="s")
            clauses.append(f"({predicate})")
            params.extend(scope_params)
        bounded_limit = max(1, min(limit, 200))
        support_count, support_units = self._support_execution_units(
            ids,
            scope=scope,
            limit=bounded_limit,
        )
        rows = self.conn.execute(
            f"""
            SELECT s.id, s.title, a.name, s.started_at, s.status,
                   SUM(os.occurrence_count) AS occurrence_count,
                   GROUP_CONCAT(NULLIF(os.summary_redacted, ''), ' | ') AS summaries,
                   MAX(COALESCE(os.focus_entity_id, '')) AS focus_id,
                   COALESCE(w.root_path, r.full_name, '') AS workspace
            FROM observation_sessions os
            JOIN sessions s ON s.id = os.session_id
            LEFT JOIN agents a ON a.id = s.agent_id
            LEFT JOIN workspaces w ON w.id = s.workspace_id
            LEFT JOIN repos r ON r.id = s.repo_id
            WHERE {' AND '.join(clauses)}
            GROUP BY s.id, s.title, a.name, s.started_at, s.status,
                     w.root_path, r.full_name
            ORDER BY occurrence_count DESC, MAX(os.latest_source_at) DESC
            LIMIT ?
            """,
            (*params, bounded_limit),
        ).fetchall()
        count = int(
            self.conn.execute(
                f"""
                SELECT COUNT(DISTINCT os.session_id)
                FROM observation_sessions os
                JOIN sessions s ON s.id = os.session_id
                WHERE {' AND '.join(clauses)}
                """,
                params,
            ).fetchone()[0]
        )
        return FindingEvidenceLedger(
            observation_id=observation_id,
            observation_ids=ids,
            candidate_id=candidate_id,
            support_execution_unit_count=support_count,
            support_execution_units=support_units,
            provenance_session_count=count,
            provenance_sessions=[
                WorkflowProvenanceSession(
                    session_id=str(row[0]),
                    relationship="source",
                    title=row[1],
                    agent=row[2],
                    started_at=str(row[3]),
                    status=str(row[4]),
                    workspace=str(row[8] or ""),
                    evidence_count=int(row[5] or 0),
                    evidence_summaries=[
                        item.strip()
                        for item in str(row[6] or "").split(" | ")
                        if item.strip()
                    ][:4],
                    evidence_focus_id=str(row[7] or "") or None,
                )
                for row in rows
            ],
            resolved_scope=scope,
        )

    def _support_execution_units(
        self,
        observation_ids: list[str],
        *,
        scope: ImprovementScope | None,
        limit: int,
        recorded_only: bool = False,
    ) -> tuple[int, list[WorkflowExecutionUnitRecord]]:
        placeholders = ",".join("?" for _ in observation_ids)
        scope_sql = ""
        params: list[object] = list(observation_ids)
        if scope is not None:
            predicate, scope_params = session_scope_predicate(scope, alias="s")
            scope_sql = f"AND ({predicate})"
            params.extend(scope_params)
        rows = self.conn.execute(
            f"""
            WITH selected_evidence AS (
              SELECT * FROM observation_evidence
              WHERE observation_id IN ({placeholders}) AND polarity = 'supporting'
            ), evidence_links AS (
              SELECT oe.id AS evidence_id, oe.summary_redacted, eu.id AS execution_unit_id
              FROM selected_evidence oe
              JOIN execution_units eu
                ON oe.entity_type = 'execution_unit' AND eu.id = oe.entity_id
              UNION
              SELECT oe.id, oe.summary_redacted, eus.execution_unit_id
              FROM selected_evidence oe
              JOIN execution_unit_steps eus ON eus.step_id = oe.step_id
              WHERE oe.entity_type <> 'execution_unit'
              UNION
              SELECT oe.id, oe.summary_redacted, eus.execution_unit_id
              FROM selected_evidence oe
              JOIN tool_calls tc ON tc.id = oe.tool_call_id
              JOIN execution_unit_steps eus ON eus.step_id = tc.step_id
              WHERE oe.entity_type <> 'execution_unit' AND oe.step_id IS NULL
              UNION
              SELECT oe.id, oe.summary_redacted, eu.id
              FROM selected_evidence oe
              JOIN execution_units eu
                ON eu.session_id = oe.session_id AND eu.source = 'session_fallback'
              WHERE oe.entity_type <> 'execution_unit'
                AND oe.step_id IS NULL
                AND oe.tool_call_id IS NULL
            ), unit_summary AS (
              SELECT eu.id, eu.session_id, s.title, a.name, eu.started_at,
                     eu.ended_at, eu.status, eu.outcome, eu.verification_passed,
                     COALESCE(w.root_path, r.full_name, '') AS workspace,
                     eu.source, COUNT(DISTINCT el.evidence_id) AS evidence_count,
                     GROUP_CONCAT(DISTINCT NULLIF(el.summary_redacted, '')) AS summaries
              FROM evidence_links el
              JOIN execution_units eu ON eu.id = el.execution_unit_id
              JOIN sessions s ON s.id = eu.session_id
              LEFT JOIN agents a ON a.id = eu.agent_id
              LEFT JOIN workspaces w ON w.id = eu.workspace_id
              LEFT JOIN repos r ON r.id = eu.repo_id
              WHERE {"1" if recorded_only else "eu.eligible = 1"} {scope_sql}
              GROUP BY eu.id, eu.session_id, s.title, a.name, eu.started_at,
                       eu.ended_at, eu.status, eu.outcome, eu.verification_passed,
                       w.root_path, r.full_name, eu.source
            )
            SELECT unit_summary.*, COUNT(*) OVER() AS total_count
            FROM unit_summary
            ORDER BY evidence_count DESC, started_at DESC, id
            LIMIT ?
            """,
            (*params, max(1, min(limit, 200))),
        ).fetchall()
        total = int(rows[0][13]) if rows else 0
        return total, [
            WorkflowExecutionUnitRecord(
                execution_unit_id=str(row[0]),
                session_id=str(row[1]),
                relationship="support",
                title=row[2],
                agent=row[3],
                started_at=str(row[4]),
                ended_at=str(row[5]) if row[5] else None,
                status=str(row[6]),
                outcome=str(row[7]) if row[7] and not recorded_only else None,
                verification_passed=None if recorded_only or row[8] is None else bool(row[8]),
                workspace=str(row[9] or ""),
                source=str(row[10]),
                evidence_count=int(row[11] or 0),
                evidence_summaries=[
                    item.strip()
                    for item in str(row[12] or "").split(",")
                    if item.strip()
                ][:4],
            )
            for row in rows
        ]

    def _candidate_select(self) -> str:
        if not self._has_state_attachment:
            return _CANDIDATE_SELECT_SQL
        # Saved candidates survive source pruning. This union is deliberately
        # restricted to workflow navigation, never canonical aggregate queries.
        return _CANDIDATE_SELECT_SQL.replace('FROM workflow_candidates wc', '''FROM (
            SELECT * FROM main.workflow_candidates
            UNION ALL
            SELECT saved.* FROM user_state.workflow_candidates saved
            JOIN user_state.workflow_review_ownership owned ON owned.candidate_id=saved.id
            WHERE NOT EXISTS (SELECT 1 FROM main.workflow_candidates current WHERE current.id=saved.id)
        ) wc''')

    def list_candidates(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[WorkflowCandidateRecord]:
        rows = self.conn.execute(
            f"{self._candidate_select()} {_CANDIDATE_ORDER_SQL} LIMIT ? OFFSET ?",
            (max(1, min(limit, 500)), max(0, offset)),
        ).fetchall()
        return [self._candidate_from_row(row) for row in rows]

    def iter_candidates(self, *, page_size: int = 500) -> Iterator[WorkflowCandidateRecord]:
        """Iterate through every candidate without an implicit ledger-size cutoff."""
        bounded_page_size = max(1, min(page_size, 500))
        offset = 0
        while True:
            page = self.list_candidates(limit=bounded_page_size, offset=offset)
            yield from page
            if len(page) < bounded_page_size:
                return
            offset += len(page)

    def list_candidates_by_contract(
        self,
        contract_signature: str,
    ) -> list[WorkflowCandidateRecord]:
        if self.review_state is not None:
            return [candidate for candidate in self.iter_candidates()
                    if candidate.contract_signature == contract_signature]
        rows = self.conn.execute(
            f"""
            {self._candidate_select()}
            WHERE wc.contract_signature = ?
            {_CANDIDATE_ORDER_SQL}
            """,
            (contract_signature,),
        ).fetchall()
        return [self._candidate_from_row(row) for row in rows]

    def get_candidate(self, candidate_id: str) -> WorkflowCandidateRecord | None:
        row = self.conn.execute(
            f"{self._candidate_select()} WHERE wc.id = ?",
            (candidate_id,),
        ).fetchone()
        return self._candidate_from_row(row) if row else None

    def _provenance_session_records(
        self,
        observation_ids: list[str],
        *,
        limit: int,
    ) -> list[WorkflowProvenanceSession]:
        observation_placeholders = ", ".join("?" for _ in observation_ids)
        source_rows = self.conn.execute(
            f"""
            SELECT s.id, s.title, a.name, s.started_at, s.status,
                   COUNT(oe.id) AS evidence_count,
                   MAX(oe.confidence) AS evidence_confidence
            FROM observation_evidence oe
            JOIN sessions s ON s.id = oe.session_id
            LEFT JOIN agents a ON a.id = s.agent_id
            WHERE oe.observation_id IN ({observation_placeholders})
            GROUP BY s.id, s.title, a.name, s.started_at, s.status
            ORDER BY evidence_count DESC, evidence_confidence DESC, s.started_at DESC
            LIMIT ?
            """,
            (*observation_ids, limit),
        ).fetchall()
        return [
            WorkflowProvenanceSession(
                session_id=str(row[0]),
                relationship="source",
                title=row[1],
                agent=row[2],
                started_at=row[3],
                status=row[4],
                workspace=self._session_workspace(str(row[0])),
                evidence_count=int(row[5]),
                evidence_summaries=self._session_evidence_summaries(
                    observation_ids,
                    str(row[0]),
                ),
                evidence_focus_id=self._session_evidence_focus_id(
                    observation_ids,
                    str(row[0]),
                ),
            )
            for row in source_rows
        ]

    def workflow_evidence_ledger(
        self,
        candidate_id: str,
        *,
        limit: int = 50,
        recorded_only: bool = False,
    ) -> WorkflowEvidenceLedger:
        candidate = self.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"Workflow candidate not found: {candidate_id}")
        return self.group_evidence_ledger(
            candidate, self.list_candidates_by_contract(candidate.contract_signature),
            limit=limit, recorded_only=recorded_only,
        )

    def group_evidence_ledger(
        self, candidate: WorkflowCandidateRecord, members: list[WorkflowCandidateRecord],
        *, limit: int, recorded_only: bool,
    ) -> WorkflowEvidenceLedger:
        slug = str(candidate.content.get("slug") or candidate.id)
        grouped_candidates = [item for item in members if item.status.value != "rejected"]
        current_candidates = [
            item for item in grouped_candidates if item.status.value != "stale"
        ]
        evidence_candidates = current_candidates or grouped_candidates or [candidate]
        candidate_ids = [item.id for item in evidence_candidates]
        observation_ids = [item.observation_id for item in evidence_candidates]
        # Server-owned provenance retains the grouped finding's context. It does
        # not widen the observation/cohort used for impact measurement.
        observation_ids = sorted(set(observation_ids) | {
            observation_id for item in evidence_candidates
            for observation_id in item.provenance.get("finding_observation_ids", [])
            if self.get_observation(observation_id) is not None
        })
        observation_placeholders = ", ".join("?" for _ in observation_ids)
        candidate_placeholders = ", ".join("?" for _ in candidate_ids)
        bounded_limit = max(1, min(limit, 200))
        provenance_sessions = self._provenance_session_records(
            observation_ids,
            limit=bounded_limit,
        )
        support_count, support_units = self._support_execution_units(
            observation_ids,
            scope=None,
            limit=bounded_limit,
            recorded_only=recorded_only,
        )
        exposure_rows = self.conn.execute(
            f"""
            SELECT eu.id, eu.session_id, s.title, a.name, eu.started_at,
                   eu.ended_at, eu.status, eu.outcome, eu.verification_passed,
                   COALESCE(w.root_path, r.full_name, ''), eu.source,
                   we.state, we.evidence_json
            FROM workflow_exposures we
            JOIN interventions i ON i.id = we.intervention_id
            JOIN workflow_versions wv ON wv.id = i.workflow_version_id
            JOIN execution_units eu ON eu.id = we.execution_unit_id
            JOIN sessions s ON s.id = eu.session_id
            LEFT JOIN agents a ON a.id = eu.agent_id
            LEFT JOIN workspaces w ON w.id = eu.workspace_id
            LEFT JOIN repos r ON r.id = eu.repo_id
            WHERE wv.candidate_id IN ({candidate_placeholders})
            ORDER BY eu.started_at DESC
            LIMIT ?
            """,
            (*candidate_ids, bounded_limit),
        ).fetchall()
        exposed_units = [
            WorkflowExecutionUnitRecord(
                execution_unit_id=str(row[0]),
                session_id=str(row[1]),
                relationship="exposure",
                title=row[2],
                agent=row[3],
                started_at=str(row[4]),
                ended_at=str(row[5]) if row[5] else None,
                status=str(row[6]),
                outcome=str(row[7]) if row[7] and not recorded_only else None,
                verification_passed=None if recorded_only or row[8] is None else bool(row[8]),
                workspace=str(row[9] or ""),
                source=str(row[10]),
                evidence_count=1,
                evidence_summaries=self._exposure_summaries(row[11], row[12], recorded_only=recorded_only),
                exposure_state=None if recorded_only else str(row[11]),
            )
            for row in exposure_rows
        ]
        provenance_count = int(
            self.conn.execute(
                f"SELECT COUNT(DISTINCT session_id) FROM observation_evidence WHERE observation_id IN ({observation_placeholders})",
                observation_ids,
            ).fetchone()[0]
        )
        exposure_count = int(
            self.conn.execute(
                f"""
                SELECT COUNT(DISTINCT we.execution_unit_id)
                FROM workflow_exposures we
                JOIN interventions i ON i.id = we.intervention_id
                JOIN workflow_versions wv ON wv.id = i.workflow_version_id
                WHERE wv.candidate_id IN ({candidate_placeholders})
                """,
                candidate_ids,
            ).fetchone()[0]
        )
        return WorkflowEvidenceLedger(
            candidate_id=candidate.id,
            contract_signature=candidate.contract_signature,
            observation_id=candidate.observation_id,
            observation_ids=observation_ids,
            skill_slug=slug,
            support_execution_unit_count=support_count,
            support_execution_units=support_units,
            provenance_session_count=provenance_count,
            provenance_sessions=provenance_sessions,
            exposed_execution_unit_count=exposure_count,
            exposed_execution_units=exposed_units,
        )

    def record_feedback(
        self,
        session_id: str,
        outcome: str,
        *,
        reason_redacted: str | None,
        actor: str = "local_operator",
        now: str | None = None,
    ) -> str:
        allowed_outcomes = {"good", "bad", "no-change-correct", "corrected"}
        if outcome not in allowed_outcomes:
            raise ValueError(f"Unsupported feedback outcome: {outcome}")
        if reason_redacted is not None:
            reason_redacted = reason_redacted.strip()[:500] or None
        timestamp = now or utc_now()
        exists = self.conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not exists:
            raise KeyError(f"Session not found: {session_id}")
        feedback_id = f"feedback_{uuid.uuid4().hex}"
        self.conn.execute(
            """
            INSERT INTO operator_feedback(id, session_id, outcome, reason_redacted, actor, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (feedback_id, session_id, outcome, reason_redacted, actor, timestamp),
        )
        # Human feedback is durable here; canonical outcomes are projected by
        # the evidence writer, never through an immutable attached publication.
        if self.conn.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='session_outcomes'").fetchone():
            self.project_feedback_outcome(session_id, outcome, feedback_id, reason_redacted, timestamp)
        self.record_event(
            entity_type="session",
            entity_id=session_id,
            event_type="feedback_recorded",
            actor=actor,
            details={"outcome": outcome, "feedback_id": feedback_id},
            now=timestamp,
        )
        self.conn.commit()
        return feedback_id

    def project_feedback_outcome(self, session_id, outcome, feedback_id, reason_redacted, timestamp):
        self.conn.execute(
            """
            INSERT INTO session_outcomes(
              id, session_id, outcome, source, confidence, verification_json, created_at, updated_at
            ) VALUES (?, ?, ?, 'operator_feedback', 1, ?, ?, ?)
            ON CONFLICT(session_id, source) DO UPDATE SET
              outcome = excluded.outcome,
              confidence = excluded.confidence,
              verification_json = excluded.verification_json,
              updated_at = excluded.updated_at
            WHERE session_outcomes.verification_json != excluded.verification_json
            """,
            (
                f"outcome_{hashlib.sha256((session_id + ':operator').encode()).hexdigest()[:24]}",
                session_id,
                outcome,
                _json({"feedback_id": feedback_id, "has_reason": bool(reason_redacted)}),
                timestamp,
                timestamp,
            ),
        )

    def analysis_readiness(
        self, scope: ImprovementScope | None = None,
    ) -> tuple[str, dict[str, dict[str, int]], list[str]]:
        """Keep retained findings visibly pending within the selected session scope."""
        session_ids = None
        if scope is not None:
            predicate, params = session_scope_predicate(scope)
            session_ids = {str(row[0]) for row in self.conn.execute(
                f"SELECT s.id FROM sessions s WHERE {predicate}", params,
            )}
        coverage = analysis_coverage(self.conn, session_ids)
        state = derived_analysis_state(coverage, snapshot_ready=not snapshot_incomplete(self.conn))
        limitations = []
        if state != "ready":
            reason = "retained history in this scope" if state == "historical_pending" else "this scope"
            limitations.append(
                f"Derived analysis is pending for {reason}. Retained findings are not ready "
                "for before/after comparison; refresh the selected sessions or all history."
            )
        return state, coverage, limitations

    def summary(
        self,
        *,
        limit: int = 50,
        scope: ImprovementScope | None = None,
    ) -> ImprovementSummary:
        observations = self.list_observations(limit=limit, scope=scope)
        counts = Counter(
            str(row[0]) for row in self.conn.execute("SELECT status FROM observations").fetchall()
        )
        pending = int(self.conn.execute(
            """
            SELECT COUNT(DISTINCT pending.contract_signature)
            FROM workflow_candidates pending
            WHERE pending.status = 'pending'
              AND NOT EXISTS (
                SELECT 1
                FROM workflow_candidates deployed
                JOIN workflow_versions wv ON wv.candidate_id = deployed.id
                JOIN interventions i ON i.workflow_version_id = wv.id
                WHERE deployed.contract_signature = pending.contract_signature
                  AND i.status = 'active'
              )
            """
        ).fetchone()[0])
        active = int(
            self.conn.execute("SELECT COUNT(*) FROM interventions WHERE status = 'active'").fetchone()[0]
        )
        from reflect.improvements.measurement import MeasurementService

        measured = Counter(item["verdict"] for item in MeasurementService(self.conn).iter_results()
                           if item["verdict"] != "insufficient_data")
        rate = measured["improved"] / measured.total() if measured.total() else None
        analysis_state, coverage, limitations = self.analysis_readiness(scope)
        return ImprovementSummary(
            generated_at=utc_now(),
            observations=observations,
            counts_by_status=dict(counts),
            pending_workflows=pending,
            active_interventions=active,
            verified_improvement_rate=rate,
            resolved_scope=scope,
            eligible_session_count=scope.eligible_session_count if scope else 0,
            attribution_complete=self.finding_evidence_complete(),
            analysis_state=analysis_state,
            analysis_coverage=coverage,
            limitations=limitations,
        )

    def finding_evidence_complete(self) -> bool:
        """Return whether every reviewable workflow has eligible execution evidence."""

        row = self.conn.execute(
            """
            SELECT 1
            FROM workflow_candidates wc
            WHERE wc.status IN ('pending', 'approved')
              AND NOT EXISTS (
                SELECT 1
                FROM observation_evidence oe
                LEFT JOIN execution_unit_steps eus ON eus.step_id = oe.step_id
                LEFT JOIN execution_units explicit_unit
                  ON oe.entity_type = 'execution_unit'
                 AND explicit_unit.id = oe.entity_id
                 AND explicit_unit.eligible = 1
                LEFT JOIN execution_units step_unit
                  ON step_unit.id = eus.execution_unit_id
                 AND step_unit.eligible = 1
                LEFT JOIN execution_units fallback_unit
                  ON fallback_unit.session_id = oe.session_id
                 AND fallback_unit.source = 'session_fallback'
                 AND fallback_unit.eligible = 1
                WHERE oe.observation_id = wc.observation_id
                  AND oe.polarity = 'supporting'
                  AND COALESCE(explicit_unit.id, step_unit.id, fallback_unit.id) IS NOT NULL
              )
            LIMIT 1
            """
        ).fetchone()
        return row is None

    def record_event(
        self,
        *,
        entity_type: str,
        entity_id: str,
        event_type: str,
        details: dict[str, Any],
        now: str,
        actor: str = "reflect",
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO improvement_events(id, entity_type, entity_id, event_type, actor, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (f"event_{uuid.uuid4().hex}", entity_type, entity_id, event_type, actor, _json(details), now),
        )

    def _replace_evidence(self, observation_id: str, evidence: list[EvidenceRef], *, now: str) -> None:
        self.conn.execute("DELETE FROM observation_evidence WHERE observation_id = ?", (observation_id,))
        for item in evidence:
            evidence_id = "evidence_" + hashlib.sha256(
                f"{observation_id}:{item.entity_type}:{item.entity_id}:{item.polarity}".encode()
            ).hexdigest()[:24]
            self.conn.execute(
                """
                INSERT INTO observation_evidence(
                  id, observation_id, polarity, entity_type, entity_id, session_id,
                  step_id, tool_call_id, llm_call_id, file_id, memory_id,
                  summary_redacted, confidence, attrs_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    observation_id,
                    item.polarity,
                    item.entity_type,
                    item.entity_id,
                    item.session_id,
                    item.step_id,
                    item.tool_call_id,
                    item.llm_call_id,
                    item.file_id,
                    item.memory_id,
                    item.summary_redacted,
                    item.confidence,
                    _json(item.attrs),
                    now,
                ),
            )

    def _replace_observation_sessions(
        self,
        observation_id: str,
        source_sessions: list[ObservationSessionRef],
        *,
        source_times: dict[str, str],
        now: str,
    ) -> None:
        self.conn.execute(
            "DELETE FROM observation_sessions WHERE observation_id = ?",
            (observation_id,),
        )
        for item in source_sessions:
            source_at = source_times.get(item.session_id)
            if source_at is None:
                continue
            self.conn.execute(
                """
                INSERT INTO observation_sessions(
                  observation_id, session_id, occurrence_count, summary_redacted,
                  focus_entity_type, focus_entity_id, latest_source_at, attrs_json,
                  created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    observation_id,
                    item.session_id,
                    item.occurrence_count,
                    item.summary_redacted,
                    item.focus_entity_type,
                    item.focus_entity_id,
                    source_at,
                    _json(item.attrs),
                    now,
                    now,
                ),
            )

    @staticmethod
    def _session_refs_from_evidence(
        evidence: list[EvidenceRef],
    ) -> list[ObservationSessionRef]:
        grouped: dict[str, list[EvidenceRef]] = {}
        for item in evidence:
            if item.session_id:
                grouped.setdefault(item.session_id, []).append(item)
        return [
            ObservationSessionRef(
                session_id=session_id,
                occurrence_count=len(items),
                summary_redacted=items[0].summary_redacted,
                focus_entity_type=items[0].entity_type,
                focus_entity_id=items[0].entity_id,
            )
            for session_id, items in grouped.items()
        ]

    def _session_source_times(
        self,
        source_sessions: list[ObservationSessionRef],
    ) -> dict[str, str]:
        ids = sorted({item.session_id for item in source_sessions if item.session_id})
        if not ids:
            return {}
        source_times: dict[str, str] = {}
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT id, COALESCE(last_observed_at, ended_at, started_at)
                FROM sessions
                WHERE id IN ({placeholders})
                """,
                chunk,
            ).fetchall()
            source_times.update(
                {
                    str(row[0]): str(row[1])
                    for row in rows
                    if row[0] is not None and row[1] is not None
                }
            )
        return source_times

    def with_scope_stats(
        self,
        observation: ObservationRecord,
        scope: ImprovementScope,
    ) -> ObservationRecord:
        predicate, params = session_scope_predicate(scope, alias="s")
        row = self.conn.execute(
            f"""
            SELECT COUNT(DISTINCT os.session_id), COALESCE(SUM(os.occurrence_count), 0),
                   MAX(os.latest_source_at)
            FROM observation_sessions os
            JOIN sessions s ON s.id = os.session_id
            WHERE os.observation_id = ?
              AND ({predicate})
            """,
            (observation.id, *params),
        ).fetchone()
        affected = int(row[0] or 0)
        eligible = scope.eligible_session_count
        ratio = float(affected) / eligible if eligible else 0.0
        summary = observation.summary
        if affected != observation.affected_session_count:
            summary = (
                f"{affected} supporting session(s) match {scope.label}; "
                f"the durable observation contains {observation.affected_session_count} session(s) overall. "
                f"{summary}"
            )
        return observation.model_copy(
            update={
                "summary": summary,
                "scope_affected_session_count": affected,
                "scope_occurrence_count": int(row[1] or 0),
                "eligible_session_count": eligible,
                "affected_session_ratio": ratio,
                "latest_source_at": str(row[2]) if row[2] else None,
                "resolved_scope": scope,
            }
        )

    @staticmethod
    def _timestamp(value: str | None) -> float:
        if not value:
            return 0.0
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0

    def _evidence(self, observation_id: str) -> list[EvidenceRef]:
        rows = self.conn.execute(
            """
            SELECT entity_type, entity_id, summary_redacted, polarity, session_id,
                   step_id, tool_call_id, llm_call_id, file_id, memory_id,
                   confidence, attrs_json
            FROM observation_evidence
            WHERE observation_id = ?
            ORDER BY confidence DESC, created_at DESC
            """,
            (observation_id,),
        ).fetchall()
        return [
            EvidenceRef(
                entity_type=row[0],
                entity_id=row[1],
                summary_redacted=row[2],
                polarity=row[3],
                session_id=row[4],
                step_id=row[5],
                tool_call_id=row[6],
                llm_call_id=row[7],
                file_id=row[8],
                memory_id=row[9],
                confidence=float(row[10]),
                attrs=_loads(row[11], {}),
            )
            for row in rows
        ]

    def _session_workspace(self, session_id: str) -> str | None:
        canonical = self.conn.execute(
            """
            SELECT w.root_path
            FROM sessions s
            JOIN workspaces w ON w.id = s.workspace_id
            WHERE s.id = ?
            """,
            (session_id,),
        ).fetchone()
        if canonical and canonical[0]:
            return str(canonical[0])
        row = self.conn.execute(
            """
            SELECT workspace
            FROM (
              SELECT COALESCE(
                       NULLIF(json_extract(raw_attrs_json, '$."gen_ai.client.workspace"'), ''),
                       NULLIF(json_extract(raw_attrs_json, '$."gen_ai.client.cwd"'), '')
                     ) AS workspace,
                     COUNT(*) AS occurrences
              FROM steps
              WHERE session_id = ? AND json_valid(raw_attrs_json)
              GROUP BY workspace
            )
            WHERE workspace IS NOT NULL
            ORDER BY occurrences DESC, workspace
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    def _session_evidence_summaries(
        self,
        observation_ids: list[str],
        session_id: str,
    ) -> list[str]:
        placeholders = ", ".join("?" for _ in observation_ids)
        return [
            str(row[0])
            for row in self.conn.execute(
                f"""
                SELECT summary_redacted
                FROM observation_evidence
                WHERE observation_id IN ({placeholders}) AND session_id = ?
                ORDER BY confidence DESC, created_at DESC
                LIMIT 4
                """,
                (*observation_ids, session_id),
            ).fetchall()
        ]

    def _session_evidence_focus_id(
        self,
        observation_ids: list[str],
        session_id: str,
    ) -> str | None:
        placeholders = ", ".join("?" for _ in observation_ids)
        row = self.conn.execute(
            f"""
            SELECT COALESCE(step_id, tool_call_id, entity_id)
            FROM observation_evidence
            WHERE observation_id IN ({placeholders}) AND session_id = ?
            ORDER BY confidence DESC, created_at DESC
            LIMIT 1
            """,
            (*observation_ids, session_id),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    @staticmethod
    def _exposure_summaries(state: str, evidence_json: str, *, recorded_only: bool = False) -> list[str]:
        evidence = _loads(evidence_json, {})
        details = [f"Workflow exposure classified as {state}."]
        if evidence.get("slug_observed"):
            details.append("The workflow slug was observed in session telemetry.")
        if evidence.get("verification_observed"):
            details.append("Verification activity was observed after workflow use.")
        return [f"Recorded classification (current validation pending): {detail}" for detail in details] if recorded_only else details

    def _observation_from_row(self, row: tuple[Any, ...]) -> ObservationRecord:
        return ObservationRecord(
            id=row[0],
            rule_id=row[1],
            rule_version=int(row[2]),
            scope_type=row[3],
            scope_id=row[4],
            repo_id=row[5],
            fingerprint=row[6],
            category=row[7],
            title=row[8],
            summary=row[9],
            metric_name=row[10],
            metric_value=float(row[11]),
            metric_unit=row[12],
            metric_direction=row[13],
            baseline_value=None if row[14] is None else float(row[14]),
            baseline_query=_loads(row[15], {}),
            impact_score=float(row[16]),
            severity=row[17],
            confidence=float(row[18]),
            occurrence_count=int(row[19]),
            affected_session_count=int(row[20]),
            actionability=row[21],
            status=row[22],
            first_seen_at=row[23],
            last_seen_at=row[24],
            last_evaluated_at=row[25],
            suppression_reason=row[26],
            suppressed_until=row[27],
            candidate_id=row[28],
            candidate_status=row[29],
            evidence=self._evidence(str(row[0])),
        )

    def _candidate_from_row(self, row: tuple[Any, ...]) -> WorkflowCandidateRecord:
        exposure_counts = {
            str(state): int(count)
            for state, count in self.conn.execute(
                """
                SELECT we.state, COUNT(*)
                FROM workflow_exposures we
                JOIN interventions i ON i.id = we.intervention_id
                JOIN workflow_versions wv ON wv.id = i.workflow_version_id
                WHERE wv.candidate_id = ?
                GROUP BY we.state
                """,
                (row[0],),
            ).fetchall()
        }
        lifecycle = self._workflow_lifecycle(str(row[0]), WorkflowStatus(row[14]))
        candidate = WorkflowCandidateRecord(
            id=row[0],
            observation_id=row[1],
            action_type=row[2],
            title=row[3],
            hypothesis=row[4],
            scope=row[5],
            risk=row[6],
            content=_loads(row[7], {}),
            contract_signature=str(row[8]),
            revision_hash=str(row[9]),
            confidence=float(row[10]),
            target_metric=row[11],
            target_value=None if row[12] is None else float(row[12]),
            measurement_window=int(row[13]),
            status=row[14],
            checks=_loads(row[15], {}),
            provenance=_loads(row[16], {}),
            created_at=row[17],
            updated_at=row[18],
            task_archetype_id=row[19],
            exposure_counts=exposure_counts,
            active_intervention_id=row[20],
            lifecycle=lifecycle,
        )

        return self.review_state.overlay(candidate) if self.review_state else candidate

    def _workflow_lifecycle(
        self,
        candidate_id: str,
        review: WorkflowStatus,
    ) -> WorkflowLifecycleProjection:
        intervention = self.conn.execute(
            """
            SELECT i.status
            FROM interventions i
            JOIN workflow_versions wv ON wv.id = i.workflow_version_id
            WHERE wv.candidate_id = ?
            ORDER BY i.created_at DESC LIMIT 1
            """,
            (candidate_id,),
        ).fetchone()
        deployment = WorkflowDeploymentState.NOT_DEPLOYED
        if intervention and str(intervention[0]) in {
            state.value for state in WorkflowDeploymentState
        }:
            deployment = WorkflowDeploymentState(str(intervention[0]))

        installation = self.conn.execute(
            """
            SELECT si.status
            FROM skill_installations si
            JOIN skill_versions sv ON sv.skill_id = si.skill_id
            WHERE sv.workflow_candidate_id = ?
            ORDER BY si.updated_at DESC LIMIT 1
            """,
            (candidate_id,),
        ).fetchone()
        installation_state = WorkflowInstallationState.NOT_INSTALLED
        if installation:
            raw_installation = str(installation[0])
            installation_state = (
                WorkflowInstallationState.INSTALLED
                if raw_installation == "active"
                else WorkflowInstallationState.STALE
                if raw_installation == "stale"
                else WorkflowInstallationState.REMOVED
            )

        from reflect.improvements.measurement import MeasurementService

        measurements = MeasurementService(self.conn).list(
            limit=1, candidate_id=candidate_id, recorded_only=snapshot_incomplete(self.conn),
        )
        measurement = measurements[0] if measurements else None
        measurement_state = WorkflowMeasurementState.NOT_STARTED
        if deployment is WorkflowDeploymentState.ACTIVE:
            measurement_state = WorkflowMeasurementState.COLLECTING
        if measurement:
            measurement_state = {
                "improved": WorkflowMeasurementState.IMPROVED,
                "unchanged": WorkflowMeasurementState.NO_EFFECT,
                "regressed": WorkflowMeasurementState.REGRESSED,
            }.get(measurement["verdict"], WorkflowMeasurementState.COLLECTING)

        display = (
            review.value
            if review in {WorkflowStatus.PENDING, WorkflowStatus.STALE, WorkflowStatus.REJECTED}
            else measurement_state.value
            if measurement_state
            in {
                WorkflowMeasurementState.IMPROVED,
                WorkflowMeasurementState.NO_EFFECT,
                WorkflowMeasurementState.REGRESSED,
            }
            else deployment.value
            if deployment is not WorkflowDeploymentState.NOT_DEPLOYED
            else installation_state.value
            if installation_state is not WorkflowInstallationState.NOT_INSTALLED
            else review.value
        )
        return WorkflowLifecycleProjection(
            review=review,
            deployment=deployment,
            installation=installation_state,
            measurement=measurement_state,
            display=display,
        )
