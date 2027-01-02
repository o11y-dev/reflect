from __future__ import annotations

import sqlite3
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field

from reflect.changes import (
    ChangeAction,
    ChangeApplyAnswer,
    ChangeReviewAnswer,
    ChangeReviewService,
)
from reflect.guidance_efficiency import GuidanceEfficiencyService
from reflect.improvements.contracts import WorkflowContract, WorkflowMilestoneEvidence
from reflect.improvements.milestones import (
    WorkflowMilestoneResult,
    WorkflowMilestoneService,
    WorkflowMilestoneState,
)
from reflect.improvements.models import (
    AskAnswer,
    LoopKind,
    LoopStatus,
    SkillLifecycleState,
    SkillVersionRecord,
    WorkflowCandidateRecord,
    WorkflowStatus,
)
from reflect.improvements.scope import ImprovementScopeResolver, session_scope_predicate
from reflect.improvements.service import ImprovementService
from reflect.inspection import (
    AgentInspectionService,
    PatternInspectionAnswer,
    PatternType,
    SkillAvailability,
    SkillInspectionAnswer,
    SkillMatchMode,
)
from reflect.memory import MemoryService
from reflect.memory.models import confidence_metadata
from reflect.schema.base import ReflectModel
from reflect.task_runs import (
    MCPSelectedMemoryRef,
    MCPSelectedSkillRef,
    MCPTaskOutcome,
    MCPTaskRunResult,
    MCPTaskRunService,
    MCPTaskRunStatus,
    TaskStart,
)
from reflect.usage import UsageService
from reflect.utils import _json_loads

SkillExplanationView = Literal["full", "applicability", "instructions"]


class ContextMemory(ReflectModel):
    """Untrusted reference data; source freshness never grants authority."""

    id: str
    content: str
    type: str = ""
    scope: str = ""
    provider: str
    provenance: str
    trust_level: Literal["untrusted_data"] = "untrusted_data"
    instruction_authority: Literal["none"] = "none"
    reported_confidence: float | None = None
    confidence_basis: str = 'unavailable'
    score: float = 0.0
    validation_status: str = ""
    source_kind: str = ""
    source_ref: str = ""
    path: str = ""
    workspace_root: str = ""
    content_hash: str = ""
    content_source: str = "redacted_preview"
    content_truncated: bool = False


class ContextNextAction(ReflectModel):
    """A bounded follow-up call an agent can make."""

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    when: str


class SkillExecutionState(StrEnum):
    """Machine-readable decision for handling selected skill instructions."""

    FOLLOW_ALLOWED = "follow_allowed"
    RETRIEVE_FULL_INSTRUCTIONS = "retrieve_full_instructions"


class SkillInstallationState(StrEnum):
    """Whether Reflect has an active installation for the selected skill."""

    INSTALLED = "installed"
    NOT_INSTALLED = "not_installed"


class ContextSkill(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    """A versioned skill selected for the current task."""

    skill_id: str
    version_id: str
    slug: str
    name: str
    description: str
    workflow_status: str
    registry_lifecycle_state: str
    execution_state: SkillExecutionState
    execution_reason: str
    applicability_basis: Literal["caller_selected"] = "caller_selected"
    installation_targets: list[str] = Field(default_factory=list)
    installation_state: SkillInstallationState
    installation_requires_operator_approval: bool
    content_hash: str
    workflow_contract: WorkflowContract | None = None
    instructions: str
    instructions_truncated: bool = False
    full_instructions_action: ContextNextAction | None = None


class ReflectContextAnswer(AskAnswer):
    """Task guidance enriched with scoped memory, without conflating provenance."""

    memories: list[ContextMemory] = Field(default_factory=list)
    task_run_id: str | None = None
    selected_skills: list[ContextSkill] = Field(default_factory=list)
    next_action: ContextNextAction | None = None
    tracking_state: str | None = None
    runtime_session_id: str | None = None
    link_state: str | None = None


class TaskCompletionAnswer(MCPTaskRunResult):
    """Task completion result with a bounded optional improvement follow-up."""

    next_action: ContextNextAction


class ReflectContextService:
    """Compose Reflect evidence, workflows, usage, and memory for agent clients."""

    def __init__(self, conn: sqlite3.Connection, *, initialize_schema: bool = True):
        self.conn = conn
        self.improvements = ImprovementService(
            conn,
            initialize_schema=initialize_schema,
        )
        self.memory = MemoryService(
            conn,
            maintain_search_index=initialize_schema,
        )
        self.usage = UsageService(conn)
        self.task_runs = MCPTaskRunService(conn, usage=self.usage)
        self.milestones = WorkflowMilestoneService(conn)
        self.agent_inspection = AgentInspectionService(
            conn,
            skills=self.improvements.skills,
            workflows=self.improvements.workflows,
            loops=self.improvements.loops,
        )
        self.change_reviews = ChangeReviewService(
            conn,
            skills=self.improvements.skills,
            workflows=self.improvements.workflows,
        )

    def ask(
        self,
        question: str,
        *,
        task_file: Path | None = None,
        path: Path | None = None,
        memory_provider: str = "local_sqlite",
        memory_limit: int = 5,
        skill_version_id: str | None = None,
    ) -> ReflectContextAnswer:
        from reflect.store.sqlite import read_transaction, snapshot_incomplete

        with read_transaction(self.conn):
            resolved_path = (path or Path.cwd()).expanduser().resolve()
            candidate_id = None
            if skill_version_id:
                version, workflow = self.improvements.skills.reviewed_version(skill_version_id)
                if workflow.lifecycle.deployment.value != "active" or not self.improvements.candidate_is_installed_for_path(
                    workflow.id, resolved_path, content_hash=version.content_hash,
                ):
                    raise ValueError("The selected skill version is not actively installed for this path")
                candidate_id = workflow.id
            if snapshot_incomplete(self.conn):
                if skill_version_id:
                    raise ValueError("The selected skill version cannot be delivered until the snapshot is ready")
                answer = AskAnswer(
                    question=question,
                    answer="Telemetry insights are unavailable until the snapshot refresh completes.",
                    guidance=[], evidence=[], rule_score=0,
                    limitations=["The telemetry snapshot is incomplete; only independent memory context is available."],
                )
            else:
                answer = self.improvements.ask(question, task_file=task_file, path=resolved_path, **({"candidate_id":candidate_id} if candidate_id else {}))
            if skill_version_id and answer.workflow_id != candidate_id:
                raise ValueError("The selected skill version is not eligible for this task scope")
            selected_skills = [self._selected_skill(version, workflow)] if skill_version_id else []
            limitations = list(answer.limitations)
            try:
                rows = [] if memory_limit == 0 else self.memory.select_context(
                    question,
                    path=resolved_path,
                    provider=memory_provider,
                    limit=max(1, min(memory_limit, 20)),
                )
            except Exception as exc:  # noqa: BLE001 - context must preserve local guidance
                rows = []
                limitations.append(f"Memory provider {memory_provider!r} was unavailable: {exc}")

            memories = [
                self._context_memory(row, memory_provider)
                for row in rows
            ]
            memories = [memory for memory in memories if memory.validation_status != "stale"]
            unvalidated = sum(
                1
                for memory in memories
                if memory.provider == "local_sqlite" and memory.validation_status != "validated"
            )
            if unvalidated:
                limitations.append(
                    f"{unvalidated} matching local memory item(s) are unvalidated context, not approved guidance."
                )

            answer_text = answer.answer
            if memories and not answer.evidence:
                answer_text = (
                    f"Reflect found {len(memories)} scoped memory item(s), but no matching approved workflow. "
                    "Treat memory as context and verify it against the current repository state."
                )
            elif memories:
                answer_text = (
                    f"Reflect found {len(answer.evidence)} workflow or observation item(s) and "
                    f"{len(memories)} scoped memory item(s). "
                    + ("Use explicitly selected guidance first and treat memory as supporting context."
                       if selected_skills else "Workflow candidates remain unassessed; treat memory as supporting context.")
                )

            return ReflectContextAnswer(
                **answer.model_dump(exclude={"answer", "evidence", "limitations", "guidance"}),
                answer=answer_text,
                evidence=answer.evidence,
                limitations=list(dict.fromkeys(limitations)),
                memories=memories,
                selected_skills=selected_skills,
                guidance=[],  # Exact instructions live only in selected_skills, never duplicated step arrays.
            )

    def begin_task(
        self, question: str, *, task_file: Path | None = None, path: Path | None = None,
        memory_provider: str = "local_sqlite", memory_limit: int = 5,
        runtime_session_id: str | None = None, runtime_agent: str | None = None,
        skill_version_id: str | None = None,
    ) -> ReflectContextAnswer:
        answer, start = self.prepare_task(
            question, task_file=task_file, path=path, memory_provider=memory_provider,
            memory_limit=memory_limit, runtime_session_id=runtime_session_id, runtime_agent=runtime_agent,
            skill_version_id=skill_version_id,
        )
        self.task_runs.apply_start(start)
        return answer.model_copy(update={"tracking_state": "applied"})

    def prepare_task(
        self,
        question: str,
        *,
        task_file: Path | None = None,
        path: Path | None = None,
        memory_provider: str = "local_sqlite",
        memory_limit: int = 5,
        runtime_session_id: str | None = None,
        runtime_agent: str | None = None,
        skill_version_id: str | None = None,
        evaluation_treatment=None,
    ) -> tuple[ReflectContextAnswer, TaskStart]:
        """Freeze guidance and task metadata without writing to the store."""

        resolved_path = (path or Path.cwd()).expanduser().resolve()
        resolved_task = task_file.expanduser().resolve() if task_file else None
        if evaluation_treatment is not None:
            if skill_version_id and skill_version_id != evaluation_treatment.version_id:
                raise ValueError("The selected skill version differs from the frozen evaluation version")
            if resolved_path != Path(evaluation_treatment.project_root).resolve():
                raise ValueError("The evaluation context path differs from its frozen project scope")
            candidate = self.improvements.workflows.show(evaluation_treatment.candidate_id)
            if candidate.status.value not in {"approved", "active"} or candidate.revision_hash != evaluation_treatment.revision_hash:
                raise ValueError("The reviewed evaluation workflow changed")
            memory_limit = 0
        from reflect.store.sqlite import read_transaction

        with read_transaction(self.conn):
            answer = self.ask(
                question,
                task_file=resolved_task,
                path=resolved_path,
                memory_provider=memory_provider,
                memory_limit=memory_limit,
                skill_version_id=skill_version_id,
            )
            selected_skills = answer.selected_skills
            if evaluation_treatment and any(skill.content_hash != evaluation_treatment.content_hash or skill.instructions != evaluation_treatment.instructions[:20_000] for skill in selected_skills):
                raise ValueError("The exact frozen skill instructions changed")
        skill_refs = [
            MCPSelectedSkillRef(
                skill_id=skill.skill_id,
                version_id=skill.version_id,
                slug=skill.slug,
                applicability_basis=skill.applicability_basis,
            )
            for skill in selected_skills
        ]
        memory_refs = [
            MCPSelectedMemoryRef(
                memory_id=memory.id,
                provider=memory.provider,
                validation_status=memory.validation_status,
                content_hash=memory.content_hash,
            )
            for memory in answer.memories
        ]
        start = TaskStart.capture(
            question=question,
            workspace_path=resolved_path,
            task_file_path=resolved_task,
            workflow_id=answer.workflow_id,
            selected_skills=skill_refs,
            selected_memories=memory_refs,
            runtime_session_id=runtime_session_id,
            runtime_agent=runtime_agent,
            session_hint=self.usage.runtime_session_hint(),
        )
        return answer.model_copy(
            update={
                "task_run_id": start.task_run_id,
                "selected_skills": selected_skills,
                "runtime_session_id": start.runtime_session_id,
                "link_state": start.status().link_state.value,
                "next_action": ContextNextAction(
                    tool="reflect_complete",
                    arguments={"task_run_id": start.task_run_id,
                               **({"runtime_session_id": start.runtime_session_id,
                                   "runtime_agent": start.runtime_agent or ""}
                                  if start.runtime_session_id else {})},
                    when="After completing task validation and before the final response.",
                ),
            }
        ), start

    def complete_task(
        self,
        task_run_id: str,
        *,
        outcome: MCPTaskOutcome | str,
        verification_passed: bool | None = None,
        summary_redacted: str = "",
        runtime_session_id: str | None = None,
        runtime_agent: str | None = None,
    ) -> TaskCompletionAnswer:
        """Record the agent-reported outcome for one MCP guidance run."""

        result = self.task_runs.complete(
            task_run_id,
            outcome=outcome,
            verification_passed=verification_passed,
            summary_redacted=summary_redacted,
            runtime_session_id=runtime_session_id,
            runtime_agent=runtime_agent,
        )
        return TaskCompletionAnswer(
            **result.model_dump(mode="python"),
            next_action=ContextNextAction(
                tool="reflect_improvements",
                when=(
                    "When the task exposed a repeated success, failure, recovery pattern, "
                    "or workflow gap."
                ),
            ),
        )

    def improvements_summary(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        detail: str = "summary",
        evidence_limit: int = 10,
        path: Path | None = None,
        session_id: str | None = None,
        global_scope: bool = False,
        period: str | None = None,
    ) -> dict[str, Any]:
        if detail not in {"summary", "full"}:
            raise ValueError("detail must be 'summary' or 'full'")
        page_limit = max(1, min(limit, 100))
        page_offset = max(0, offset)
        bounded_evidence = max(0, min(evidence_limit, 50))
        selectors = int(path is not None) + int(session_id is not None) + int(global_scope)
        if selectors > 1:
            raise ValueError("path, session_id, and global_scope are mutually exclusive")
        resolver = ImprovementScopeResolver(self.conn, cwd=path or Path.cwd())
        if global_scope:
            if period is None:
                raise ValueError("global_scope requires a period")
            scope = resolver.global_period(period)
        elif session_id:
            scope = resolver.session(session_id)
        else:
            scope = resolver.path(path)
        all_findings = self.improvements.list_findings(limit=500, scope=scope)
        findings = all_findings[page_offset : page_offset + page_limit]
        attribution_complete = self.improvements.repository.finding_evidence_complete()
        analysis_state, coverage, limitations = self.improvements.repository.analysis_readiness(scope)
        serialized: list[dict[str, Any]] = []
        for finding in findings:
            evidence_count = len(finding.evidence)
            provenance_session_count = len(finding.source_sessions)
            if detail == "full":
                item = finding.model_dump(mode="json")
                item["evidence"] = item["evidence"][:bounded_evidence]
                item["provenance_sessions"] = item.pop("source_sessions")[
                    :bounded_evidence
                ]
            else:
                item = finding.model_dump(
                    mode="json",
                    exclude={"evidence", "source_sessions", "baseline_query"},
                )
            item["evidence_count"] = evidence_count
            item["provenance_session_count"] = provenance_session_count
            serialized.append(item)
        evidence_cutoff = max(
            (finding.latest_source_at or finding.last_seen_at for finding in all_findings),
            default=None,
        )
        refresh_row = self.conn.execute(
            "SELECT value FROM store_metadata WHERE key = 'last_successful_refresh'"
        ).fetchone()
        last_successful_refresh = str(refresh_row[0]) if refresh_row else None
        excluded_new_sessions = 0
        if evidence_cutoff:
            scope_predicate, scope_params = session_scope_predicate(scope)
            excluded_new_sessions = int(
                self.conn.execute(
                    f"SELECT COUNT(*) FROM sessions s WHERE julianday(s.started_at) > julianday(?) AND {scope_predicate}",
                    [evidence_cutoff, *scope_params],
                ).fetchone()[0]
            )
        return {
            "findings": serialized,
            "count": len(serialized),
            "total": len(all_findings),
            "offset": page_offset,
            "limit": page_limit,
            "has_more": page_offset + len(serialized) < len(all_findings),
            "truncated": len(all_findings) == 500,
            "detail": detail,
            "provenance": "local_telemetry",
            "resolved_scope": scope.model_dump(mode="json"),
            "attribution_complete": attribution_complete,
            "analysis_state": analysis_state,
            "analysis_pending": analysis_state != "ready",
            "evidence_state": "current" if analysis_state == "ready" else "recorded",
            "analysis_coverage": coverage,
            "freshness": {
                "evidence_cutoff": evidence_cutoff,
                "last_successful_refresh": last_successful_refresh,
                "excluded_new_sessions": excluded_new_sessions,
                "safe_for_before_after": bool(
                    evidence_cutoff and last_successful_refresh and attribution_complete
                    and excluded_new_sessions == 0 and analysis_state == "ready"
                ),
            },
            "limitations": limitations + (
                []
                if attribution_complete
                else [
                    "Some legacy findings still have capped source-session attribution. "
                    "Run reflect improve --refresh to rebuild supported detectors."
                ]
            ),
        }

    def skills_search(
        self,
        *,
        query: str = "",
        match_mode: SkillMatchMode = SkillMatchMode.ALL_TERMS,
        lifecycle: SkillLifecycleState | None = None,
        availability: SkillAvailability = SkillAvailability.ANY,
        source_agent: str | None = None,
        minimum_evidence: int = 0,
        limit: int = 20,
    ) -> SkillInspectionAnswer:
        """Search the existing skill registry without refreshing it."""

        return self.agent_inspection.search_skills(
            query=query,
            match_mode=match_mode,
            lifecycle=lifecycle,
            availability=availability,
            source_agent=source_agent,
            minimum_evidence=minimum_evidence,
            limit=limit,
        )

    def patterns(
        self,
        *,
        pattern_type: PatternType = PatternType.ALL,
        query: str = "",
        workflow_status: WorkflowStatus | None = None,
        loop_kind: LoopKind | None = None,
        loop_status: LoopStatus | None = None,
        limit: int = 20,
    ) -> PatternInspectionAnswer:
        """Inspect existing workflow candidates and loops without running detectors."""

        return self.agent_inspection.inspect_patterns(
            pattern_type=pattern_type,
            query=query,
            workflow_status=workflow_status,
            loop_kind=loop_kind,
            loop_status=loop_status,
            limit=limit,
        )

    def impact(
        self,
        *,
        impact_id: str | None = None,
        workflow_id: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Inspect persisted impact checks without recomputing measurements."""

        from reflect.store.sqlite import snapshot_incomplete

        pending = snapshot_incomplete(self.conn)
        evidence_state = {"analysis_pending": pending, "evidence_state": "recorded" if pending else "current"}
        bounded_limit = max(1, min(limit, 100))
        if impact_id:
            try:
                comparison = self.improvements.measurements.sessions(impact_id, recorded_only=pending)
            except KeyError:
                return {
                    "found": False,
                    "reason": "impact_not_found",
                    "impact_id": impact_id,
                    "provenance": "reflect_measurement_ledger",
                }
            impact_check = next(
                (
                    item
                    for item in self.improvements.measurements.list(limit=1, measurement_id=impact_id, recorded_only=pending)
                ),
                None,
            )
            return {
                "found": True,
                **evidence_state,
                "provenance": "reflect_measurement_ledger",
                "impact_check": impact_check,
                "comparison": comparison,
            }

        impact_checks = self.improvements.measurements.list(limit=bounded_limit, candidate_id=workflow_id, recorded_only=pending)
        return {
            **evidence_state,
            "impact_checks": impact_checks,
            "count": len(impact_checks),
            "provenance": "reflect_measurement_ledger",
        }

    def task_status(self, task_run_id: str) -> MCPTaskRunStatus:
        """Return a read-only task lifecycle snapshot."""

        return self.task_runs.status(task_run_id)

    def guidance_efficiency(
        self, *, repo_id: str, task_archetype_id: str, model: str, limit: int = 100
    ) -> dict[str, Any]:
        """Compare observed, verified task units with and without Reflect guidance."""

        return GuidanceEfficiencyService(self.conn).compare(
            repo_id=repo_id,
            task_archetype_id=task_archetype_id,
            model=model,
            limit=limit,
        )

    def record_milestone(
        self,
        *,
        task_run_id: str,
        skill_version_id: str,
        milestone_id: str,
        state: WorkflowMilestoneState | str,
        idempotency_key: str,
        evidence: WorkflowMilestoneEvidence | None = None,
    ) -> WorkflowMilestoneResult:
        """Record one typed checkpoint for a workflow selected on this task."""

        return self.milestones.record(
            task_run_id=task_run_id,
            skill_version_id=skill_version_id,
            milestone_id=milestone_id,
            state=state,
            idempotency_key=idempotency_key,
            evidence=evidence,
        )

    def review_change(
        self,
        *,
        action: ChangeAction | str,
        entity_id: str,
        project_root: Path | None = None,
        revised_content: dict[str, Any] | None = None,
        expires_in_minutes: int = 30,
    ) -> ChangeReviewAnswer:
        """Prepare one exact workflow change for conversational approval."""

        return self.change_reviews.review(
            action=action,
            entity_id=entity_id,
            project_root=project_root,
            revised_content=revised_content,
            expires_in_minutes=expires_in_minutes,
        )

    def apply_change(self, approval_token: str) -> ChangeApplyAnswer:
        """Apply one exact change after explicit conversational approval."""

        return self.change_reviews.apply(approval_token)

    def explain(self, entity_id: str, *, view: SkillExplanationView = "full") -> dict[str, Any]:
        if view not in {"full", "applicability", "instructions"}:
            raise ValueError(f"Unknown skill explanation view: {view}")
        if view != "full":
            return self._skill_version_view(entity_id, view=view)
        if entity_id.startswith('skill_learning_'):
            from reflect.improvements.skill_learning import SkillLearningService
            learning = SkillLearningService(self.conn).inspect(entity_id)
            return {'found': learning is not None, 'kind': 'skill_completion_assessment',
                    'provenance': 'reflect_canonical_completion', 'entity': learning}
        observation = self.improvements.repository.get_observation(entity_id)
        if observation is not None:
            ledger = self.improvements.finding_evidence_ledger(entity_id, limit=50)
            return {
                "found": True,
                "kind": "observation",
                "provenance": "local_telemetry",
                "entity": {
                    **observation.model_dump(mode="json"),
                    "evidence_ledger": ledger.model_dump(mode="json"),
                },
            }
        workflow = self.improvements.repository.get_candidate(entity_id)
        if workflow is not None:
            entity = workflow.model_dump(mode="json")
            entity["evidence_ledger"] = self.improvements.repository.workflow_evidence_ledger(
                entity_id,
                limit=50,
            ).model_dump(mode="json")
            return {
                "found": True,
                "kind": "workflow",
                "provenance": "reflect_workflow_ledger",
                "entity": entity,
            }
        if entity_id.startswith("loop_"):
            try:
                loop = self.improvements.loops.show(entity_id, limit=50)
            except KeyError:
                pass
            else:
                return {
                    "found": True,
                    "kind": "loop",
                    "provenance": "reflect_loop_ledger",
                    "entity": loop.model_dump(mode="json"),
                }
        if entity_id.startswith("mcp_task_"):
            try:
                task_run = self.task_runs.status(entity_id)
            except KeyError:
                pass
            else:
                from reflect.improvements.skill_learning import SkillLearningService
                return {
                    "found": True,
                    "kind": "task_run",
                    "provenance": "reflect_mcp_task_ledger",
                    "entity": {**task_run.model_dump(mode="json"),
                               'learning': SkillLearningService(self.conn).inspect(entity_id)},
                }
        if entity_id.startswith("change_review_"):
            review = self.change_reviews.inspect(entity_id)
            if review is not None:
                return {
                    "found": True,
                    "kind": "change_review",
                    "provenance": "reflect_change_review_ledger",
                    "entity": review,
                }
        skill = self._skill_explanation(entity_id)
        if skill is not None:
            return skill
        memory = self.memory.inspect(entity_id)
        if memory is not None:
            source = memory.get("source_metadata") or {}
            return {
                "found": True,
                "kind": "memory",
                "provenance": "local_memory",
                "entity": {
                    "id": memory.get("id"),
                    "type": memory.get("type"),
                    "scope": memory.get("scope"),
                    "provider": memory.get("provider"),
                    "provider_memory_id": memory.get("provider_memory_id"),
                    "provider_status": memory.get("provider_status"),
                    "trust_level": "untrusted_data",
                    "instruction_authority": "none",
                    **confidence_metadata(memory.get('reported_confidence')),
                    "validation_status": memory.get("validation_status"),
                    "stale_reason": memory.get("stale_reason") or "",
                    "source_metadata": source,
                    "content": memory.get("content_preview_redacted") or "",
                },
            }
        return {"found": False, "reason": "entity_not_found", "entity_id": entity_id}

    def usage_report(
        self,
        *,
        session_id: str | None = None,
        global_scope: bool = False,
        period: str = "week",
        agent: str | None = None,
    ) -> dict[str, Any]:
        return self.usage.report(
            session_id=session_id,
            global_scope=global_scope,
            period=period,
            agent=agent,
        ).model_dump(mode="json")

    def _skill_version_view(self, version_id: str, *, view: SkillExplanationView) -> dict[str, Any]:
        row = self.conn.execute(
            """SELECT v.id, v.skill_id, v.content_hash, v.content_markdown, v.workflow_json,
                      s.slug, s.lifecycle_state, wc.status
               FROM skill_versions v JOIN skills s ON s.id=v.skill_id
               LEFT JOIN workflow_candidates wc ON wc.id=v.workflow_candidate_id
               WHERE v.id=?""",
            (version_id,),
        ).fetchone()
        if row is None:
            return {"found": False, "reason": "skill_version_not_found", "entity_id": version_id}
        entity = {"workflow_status": row[7], "registry_lifecycle_state": row[6]}
        if view == "instructions":
            entity.update({
                "version": {"id": row[0], "content_hash": row[2], "content_markdown": row[3]},
                "instructions_truncated": False,
            })
        else:
            workflow = _json_loads(row[4])
            truncated = False

            def bounded(text: str, limit: int = 300) -> str:
                nonlocal truncated
                encoded = text.encode("utf-8")
                truncated |= len(encoded) > limit
                return encoded[:limit].decode("utf-8", errors="ignore")

            conditions = {}
            for key in ("preconditions", "abstain_when"):
                values = workflow.get(key) or []
                truncated |= len(values) > 8
                conditions[key] = [bounded(str(value)) for value in values[:8]]
            entity.update({
                "skill_id": row[1], "version_id": row[0], "content_hash": row[2],
                "slug": bounded(str(workflow.get("slug") or row[5]), 128),
                "description": bounded(str(workflow.get("description") or ""), 500),
                "conditions_available": all(key in workflow for key in ("preconditions", "abstain_when")),
                "applicability_state": "unassessed", **conditions,
                "preview_truncated": truncated,
            })
        return {"found": True, "kind": "skill_version", "provenance": "reflect_skill_registry", "entity": entity}

    def _selected_skill(self, current: SkillVersionRecord, workflow: WorkflowCandidateRecord) -> ContextSkill:
        metadata = self.conn.execute(
            "SELECT slug, name, lifecycle_state FROM skills WHERE id=?", (current.skill_id,),
        ).fetchone()
        if metadata is None:
            raise ValueError("The selected skill version is no longer available")
        instructions_limit = 20_000
        instructions_truncated = len(current.content_markdown) > instructions_limit
        execution_state = (
            SkillExecutionState.RETRIEVE_FULL_INSTRUCTIONS
            if instructions_truncated
            else SkillExecutionState.FOLLOW_ALLOWED
        )
        execution_reason = (
            "Retrieve the complete versioned instructions before following this skill."
            if instructions_truncated
            else "The caller selected this exact reviewed, installed version; applicability remains caller-assessed."
        )
        installation_targets = [str(row[0]) for row in self.conn.execute(
            """SELECT i.target_path FROM interventions i
               JOIN workflow_versions v ON v.id=i.workflow_version_id
               WHERE v.candidate_id=? AND i.status='active' AND i.applied_hash=?
               ORDER BY i.target_path LIMIT 100""", (workflow.id, current.content_hash),
        )]
        return ContextSkill(
            skill_id=current.skill_id,
            version_id=current.id,
            slug=str(current.workflow.get("slug") or metadata[0]),
            name=str(current.workflow.get("slug") or metadata[1]),
            description=str(current.workflow.get("description") or ""),
            workflow_status=workflow.status.value,
            registry_lifecycle_state=str(metadata[2]),
            execution_state=execution_state,
            execution_reason=execution_reason,
            installation_targets=installation_targets,
            installation_state=(
                SkillInstallationState.INSTALLED
                if installation_targets
                else SkillInstallationState.NOT_INSTALLED
            ),
            installation_requires_operator_approval=True,
            content_hash=current.content_hash,
            workflow_contract=WorkflowContract.from_raw(
                current.workflow.get("workflow_contract")
            ),
            instructions=current.content_markdown[:instructions_limit],
            instructions_truncated=instructions_truncated,
            full_instructions_action=(
                ContextNextAction(
                    tool="reflect_explain",
                    arguments={"entity_id": current.id, "view": "instructions"},
                    when="Before following this skill because its inline instructions are truncated.",
                )
                if instructions_truncated
                else None
            ),
        )

    def _skill_explanation(self, entity_id: str) -> dict[str, Any] | None:
        version_row = self.conn.execute(
            "SELECT skill_id FROM skill_versions WHERE id = ?",
            (entity_id,),
        ).fetchone()
        try:
            detail = self.improvements.skills.show(
                str(version_row[0]) if version_row is not None else entity_id
            )
        except KeyError:
            return None
        version = next(
            (
                item
                for item in detail.versions
                if item.id
                == (entity_id if version_row is not None else detail.skill.current_version_id)
            ),
            detail.versions[0] if detail.versions else None,
        )
        if version is None:
            return None
        source_execution_units = self.agent_inspection.skill_source_execution_units(
            version.id
        )
        usage_occurrences = [
            item
            for item in detail.usage_occurrences
            if version_row is None or item.skill_version_id == version.id
        ]
        measurements = [
            item
            for item in detail.measurements
            if version_row is None or item.skill_version_id == version.id
        ]
        return {
            "found": True,
            "kind": "skill_version" if version_row is not None else "skill",
            "provenance": "reflect_skill_registry",
            "entity": {
                "skill": detail.skill.model_dump(mode="json"),
                "version": version.model_dump(mode="json"),
                "instructions_truncated": False,
                "evidence": detail.evidence[:50],
                "source_execution_units": [
                    item.model_dump(mode="json") for item in source_execution_units
                ],
                "usage_occurrences": [
                    item.model_dump(mode="json") for item in usage_occurrences[:50]
                ],
                "measurements": [
                    item.model_dump(mode="json") for item in measurements[:50]
                ],
            },
        }

    @staticmethod
    def _context_memory(
        row: dict[str, Any],
        requested_provider: str,
    ) -> ContextMemory:
        source = row.get("source_metadata") or {}
        provider = str(row.get("provider") or requested_provider)
        return ContextMemory(
            id=str(row.get("id") or row.get("memory_id") or ""),
            content=str(
                row["context_content"] if "context_content" in row else (
                    row.get("content_preview_redacted") or row.get("content") or ""
                )
            )[:4_000],
            type=str(row.get("type") or ""),
            scope=str(row.get("scope") or ""),
            provider=provider,
            provenance="local_memory" if provider == "local_sqlite" else "provider_memory",
            **confidence_metadata(row.get('reported_confidence')),
            score=float(row.get("score") or 0.0),
            validation_status=str(row.get("validation_status") or ""),
            source_kind=str(source.get("source_kind") or row.get("source") or ""),
            source_ref=str(source.get("source_ref") or ""),
            path=str(source.get("path") or ""),
            workspace_root=str(source.get("workspace_root") or ""),
            content_hash=str(row.get("content_hash") or ""),
            content_source=str(row.get("context_content_source") or "redacted_preview"),
            content_truncated=bool(row.get("context_content_truncated")),
        )
