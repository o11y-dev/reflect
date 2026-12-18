from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import ConfigDict, Field

from reflect.heuristics import GROUPING_BASIS
from reflect.schema.base import ReflectModel


class ObservationStatus(StrEnum):
    NEW = "new"
    ACKNOWLEDGED = "acknowledged"
    PROPOSAL_READY = "proposal_ready"
    APPROVED = "approved"
    ACTIVE = "active"
    MEASURED = "measured"
    REJECTED = "rejected"
    DISMISSED = "dismissed"
    REGRESSED = "regressed"
    ROLLED_BACK = "rolled_back"
    RESOLVED = "resolved"


class WorkflowStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    STALE = "stale"
    REJECTED = "rejected"


class WorkflowDeploymentState(StrEnum):
    NOT_DEPLOYED = "not_deployed"
    ACTIVE = "active"
    STALE = "stale"
    ROLLED_BACK = "rolled_back"


class WorkflowInstallationState(StrEnum):
    NOT_INSTALLED = "not_installed"
    INSTALLED = "installed"
    STALE = "stale"
    REMOVED = "removed"


class WorkflowMeasurementState(StrEnum):
    NOT_STARTED = "not_started"
    COLLECTING = "collecting"
    IMPROVED = "improved"
    NO_EFFECT = "no_effect"
    REGRESSED = "regressed"


class WorkflowBehaviorType(StrEnum):
    LOOP = "loop"
    RECOVERY = "recovery"
    VERIFICATION = "verification"
    EXPLORATION = "exploration"
    PROVEN_PATTERN = "proven_pattern"


class WorkflowSourceKind(StrEnum):
    """Authorship boundary for a workflow candidate."""

    RULE_BLUEPRINT = "rule_blueprint"
    AGENT_AUTHORED = "agent_authored"
    USER_AUTHORED = "user_authored"
    MANUAL_SKILL_FILE = "manual_skill_file"


class WorkflowArtifactKind(StrEnum):
    """Artifact renderer suggested by a workflow definition."""

    SKILL = "skill"


class SkillOrigin(StrEnum):
    RULE_BLUEPRINT = "rule_blueprint"
    AGENT_AUTHORED = "agent_authored"
    USER_AUTHORED = "user_authored"
    IMPORTED = "imported"


class SkillLifecycleState(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    STALE = "stale"
    RETIRED = "retired"
    REJECTED = "rejected"


class SkillVersionStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    STALE = "stale"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


class LoopKind(StrEnum):
    AGENT_NATIVE = "agent_native"
    STALLED = "stalled"
    PRODUCTIVE = "productive"


class LoopStatus(StrEnum):
    DETECTED = "detected"
    ACKNOWLEDGED = "acknowledged"
    PROMOTED = "promoted"
    DISMISSED = "dismissed"
    RESOLVED = "resolved"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ImprovementScopeKind(StrEnum):
    PATH = "path"
    SESSION = "session"
    GLOBAL = "global"


class ImprovementScope(ReflectModel):
    kind: ImprovementScopeKind
    label: str
    path: str | None = None
    workspace_id: str | None = None
    repo_id: str | None = None
    root_session_id: str | None = None
    period: str | None = None
    since: str | None = None
    eligible_session_count: int = Field(default=0, ge=0)
    matched: bool = True


class RuleDefinition(ReflectModel):
    id: str
    version: int = Field(ge=1)
    category: str
    title: str
    description: str
    detector_config: dict[str, Any] = Field(default_factory=dict)
    required_signals: list[str] = Field(default_factory=list)
    lifecycle_state: str = "active"


class RuleSummary(RuleDefinition):
    observation_count: int = Field(default=0, ge=0)
    open_observation_count: int = Field(default=0, ge=0)
    candidate_count: int = Field(default=0, ge=0)
    last_evaluated_at: str | None = None


class EvidenceRef(ReflectModel):
    entity_type: str
    entity_id: str
    summary_redacted: str
    polarity: str = "supporting"
    session_id: str | None = None
    step_id: str | None = None
    tool_call_id: str | None = None
    llm_call_id: str | None = None
    file_id: str | None = None
    memory_id: str | None = None
    rule_score: float = Field(default=1.0, ge=0, le=1, description='Uncalibrated evidence rule weight, not a probability')
    attrs: dict[str, Any] = Field(default_factory=dict)


class TaskIntent(ReflectModel):
    family: str | None = None
    source_refs: list[EvidenceRef] = Field(default_factory=list)
    target_refs: list[str] = Field(default_factory=list)
    state: Literal["identified", "inferred", "mixed", "unknown"] = "unknown"
    basis: Literal['declared', 'keyword_rules', 'unknown'] = 'unknown'
    rule_version: int | None = None
    matched_terms: list[str] = Field(default_factory=list)
    reason: str


class ProcedureStep(ReflectModel):
    action: str
    target_parameter: str
    evidence_required: str
    decision: str = ""
    source_kind: Literal["observed", "user_instruction", "proposed"]
    source_refs: list[EvidenceRef] = Field(default_factory=list)


class ProcedureDefinition(ReflectModel):
    task_intent: TaskIntent
    applicability: dict[str, str]
    inputs: list[str]
    steps: list[ProcedureStep]
    stop_conditions: list[str]
    expected_output: str


class ObservationSessionRef(ReflectModel):
    session_id: str
    occurrence_count: int = Field(default=1, ge=1)
    summary_redacted: str = ""
    focus_entity_type: str | None = None
    focus_entity_id: str | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)


class ObservationDraft(ReflectModel):
    rule_id: str
    rule_version: int = Field(ge=1)
    scope_type: str
    scope_id: str
    fingerprint: str
    category: str
    title: str
    summary: str
    metric_name: str
    metric_value: float
    metric_unit: str
    metric_direction: str
    baseline_value: float | None = None
    baseline_query: dict[str, Any] = Field(default_factory=dict)
    impact_score: float = Field(ge=0, le=100)
    severity: Severity
    rule_score: float = Field(ge=0, le=1)
    occurrence_count: int = Field(default=1, ge=0)
    affected_session_count: int = Field(default=1, ge=0)
    actionability: str = "review"
    repo_id: str | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    source_sessions: list[ObservationSessionRef] = Field(default_factory=list)


class WorkflowDefinition(ReflectModel):
    """Rule-owned, renderer-agnostic definition of an actionable workflow."""

    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    behavior_type: WorkflowBehaviorType
    steps: list[str] = Field(min_length=1)
    description: str | None = None
    abstain_when: list[str] = Field(
        default_factory=lambda: [
            "The linked evidence does not match the current task.",
            "The operator has explicitly accepted the observed behavior.",
        ]
    )
    verification: list[str] = Field(
        default_factory=lambda: [
            "Confirm the intended artifact or behavior exists.",
            "Record the exact focused validation command and result.",
        ]
    )
    risk: str = "low"
    measurement_window: int = Field(default=10, ge=1)
    suggested_artifact: WorkflowArtifactKind = WorkflowArtifactKind.SKILL


class WorkflowProposal(ReflectModel):
    action_type: str = "workflow"
    title: str
    hypothesis: str
    risk: str
    content: dict[str, Any]
    target_metric: str
    target_value: float | None = None
    measurement_window: int = Field(default=10, ge=1)


class ObservationRecord(ObservationDraft):
    id: str
    status: ObservationStatus
    first_seen_at: str
    last_seen_at: str
    last_evaluated_at: str
    suppression_reason: str | None = None
    suppressed_until: str | None = None
    candidate_id: str | None = None
    candidate_status: WorkflowStatus | None = None
    scope_affected_session_count: int | None = Field(default=None, ge=0)
    scope_occurrence_count: int | None = Field(default=None, ge=0)
    eligible_session_count: int | None = Field(default=None, ge=0)
    affected_session_ratio: float | None = Field(default=None, ge=0, le=1)
    latest_source_at: str | None = None
    resolved_scope: ImprovementScope | None = None


class FindingRecord(ObservationRecord):
    """Presentation-safe group of equivalent open observations."""

    observation_count: int = Field(default=1, ge=1)
    variant_count: int = Field(default=1, ge=1)
    source_scope_count: int = Field(default=1, ge=1)
    source_scopes: list[str] = Field(default_factory=list)


class WorkflowLifecycleProjection(ReflectModel):
    review: WorkflowStatus
    deployment: WorkflowDeploymentState = WorkflowDeploymentState.NOT_DEPLOYED
    installation: WorkflowInstallationState = WorkflowInstallationState.NOT_INSTALLED
    measurement: WorkflowMeasurementState = WorkflowMeasurementState.NOT_STARTED
    display: str


class WorkflowCandidateRecord(ReflectModel):
    grouping_basis: dict[str, Any] = Field(default_factory=lambda: dict(GROUPING_BASIS))
    id: str
    observation_id: str
    action_type: str
    title: str
    hypothesis: str
    scope: str
    risk: str
    content: dict[str, Any]
    contract_signature: str
    revision_hash: str
    support_execution_unit_count: int = Field(default=0, ge=0)
    rule_score: float = Field(ge=0, le=1)
    target_metric: str
    target_value: float | None = None
    measurement_window: int = Field(default=10, ge=1)
    status: WorkflowStatus
    checks: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str
    task_archetype_id: str | None = None
    exposure_counts: dict[str, int] = Field(default_factory=dict)
    active_intervention_id: str | None = None
    lifecycle: WorkflowLifecycleProjection
    variant_count: int = Field(default=1, ge=1)
    supporting_observation_count: int = Field(default=1, ge=1)
    source_scopes: list[str] = Field(default_factory=list)


class WorkflowProvenanceSession(ReflectModel):
    session_id: str
    relationship: str
    title: str | None = None
    agent: str | None = None
    started_at: str
    status: str
    workspace: str | None = None
    evidence_count: int = Field(default=0, ge=0)
    evidence_summaries: list[str] = Field(default_factory=list)
    evidence_focus_id: str | None = None
    exposure_state: str | None = None


class WorkflowExecutionUnitRecord(ReflectModel):
    execution_unit_id: str
    session_id: str
    relationship: str
    title: str | None = None
    agent: str | None = None
    started_at: str
    ended_at: str | None = None
    status: str
    outcome: str | None = None
    verification_passed: bool | None = None
    workspace: str | None = None
    source: str = "unknown"
    evidence_count: int = Field(default=0, ge=0)
    evidence_summaries: list[str] = Field(default_factory=list)
    exposure_state: str | None = None


class WorkflowEvidenceLedger(ReflectModel):
    candidate_id: str
    contract_signature: str
    observation_id: str
    observation_ids: list[str] = Field(default_factory=list)
    skill_slug: str = ""
    support_execution_unit_count: int = Field(default=0, ge=0)
    support_execution_units: list[WorkflowExecutionUnitRecord] = Field(default_factory=list)
    provenance_session_count: int = Field(default=0, ge=0)
    provenance_sessions: list[WorkflowProvenanceSession] = Field(default_factory=list)
    exposed_execution_unit_count: int = Field(default=0, ge=0)
    exposed_execution_units: list[WorkflowExecutionUnitRecord] = Field(default_factory=list)


class FindingEvidenceLedger(ReflectModel):
    observation_id: str
    observation_ids: list[str] = Field(default_factory=list)
    candidate_id: str | None = None
    support_execution_unit_count: int = Field(default=0, ge=0)
    support_execution_units: list[WorkflowExecutionUnitRecord] = Field(default_factory=list)
    provenance_session_count: int = Field(default=0, ge=0)
    provenance_sessions: list[WorkflowProvenanceSession] = Field(default_factory=list)
    resolved_scope: ImprovementScope | None = None


class SkillRecord(ReflectModel):
    id: str
    slug: str
    name: str
    description: str
    origin: SkillOrigin
    lifecycle_state: SkillLifecycleState
    current_version_id: str | None = None
    current_version: int | None = None
    current_version_status: SkillVersionStatus | None = None
    pending_workflow_candidate_id: str | None = None
    pending_workflow_candidate_status: WorkflowStatus | None = None
    source_agent: str | None = None
    version_count: int = Field(default=0, ge=0)
    evidence_count: int = Field(default=0, ge=0)
    installation_count: int = Field(default=0, ge=0)
    installation_targets: list[str] = Field(default_factory=list)
    usage_count: int = Field(default=0, ge=0)
    measurement_count: int = Field(default=0, ge=0)
    first_seen_at: str
    last_seen_at: str
    updated_at: str


class SkillVersionRecord(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    id: str
    skill_id: str
    version: int = Field(ge=1)
    content_markdown: str
    content_hash: str
    workflow: dict[str, Any] = Field(default_factory=dict)
    source_kind: str
    source_agent: str | None = None
    source_loop_id: str | None = None
    source_workflow_id: str | None = None
    workflow_candidate_id: str | None = None
    status: SkillVersionStatus
    created_at: str
    updated_at: str


class SkillInstallationRecord(ReflectModel):
    id: str
    skill_id: str
    skill_version_id: str | None = None
    target_kind: str
    target_ref: str
    path: str
    installed_hash: str | None = None
    status: str
    first_seen_at: str
    last_seen_at: str


class SkillMeasurementRecord(ReflectModel):
    id: str
    skill_id: str
    skill_version_id: str | None = None
    metric_name: str
    before_value: float | None = None
    after_value: float | None = None
    verdict: str
    measured_at: str
    details: dict[str, Any] = Field(default_factory=dict)


class SkillUsageOccurrenceRecord(ReflectModel):
    usage_id: str = ""
    execution_unit_id: str | None = None
    source_kind: str = "legacy"
    source_id: str = ""
    session_id: str
    skill_version_id: str | None = None
    title: str | None = None
    agent: str | None = None
    started_at: str
    status: str
    workspace: str | None = None
    state: str
    outcome: str | None = None
    rule_score: float = Field(default=0, ge=0, le=1, description='Uncalibrated usage rule weight, not a probability')
    observed_at: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class SkillDetail(ReflectModel):
    skill: SkillRecord
    versions: list[SkillVersionRecord] = Field(default_factory=list)
    installations: list[SkillInstallationRecord] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    usage_occurrences: list[SkillUsageOccurrenceRecord] = Field(default_factory=list)
    measurements: list[SkillMeasurementRecord] = Field(default_factory=list)


class LoopRecord(ReflectModel):
    id: str
    fingerprint: str
    kind: LoopKind
    title: str
    summary: str
    scope_type: str
    scope_id: str
    repo_id: str | None = None
    tool_name: str | None = None
    occurrence_count: int = Field(default=0, ge=0)
    affected_session_count: int = Field(default=0, ge=0)
    state_change_count: int = Field(default=0, ge=0)
    rule_score: float = Field(default=0, ge=0, le=1)
    status: LoopStatus
    evidence: dict[str, Any] = Field(default_factory=dict)
    first_seen_at: str
    last_seen_at: str
    updated_at: str


class LoopOccurrenceRecord(ReflectModel):
    id: str
    loop_id: str
    session_id: str
    tool_name: str
    input_hash: str | None = None
    repeat_count: int = Field(default=0, ge=0)
    error_count: int = Field(default=0, ge=0)
    state_changed: bool = False
    outcome: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class LoopDetail(ReflectModel):
    loop: LoopRecord
    occurrences: list[LoopOccurrenceRecord] = Field(default_factory=list)


class ImprovementSummary(ReflectModel):
    generated_at: str
    observations: list[ObservationRecord]
    counts_by_status: dict[str, int]
    pending_workflows: int
    active_interventions: int
    verified_improvement_rate: float | None = None
    resolved_scope: ImprovementScope | None = None
    eligible_session_count: int = Field(default=0, ge=0)
    attribution_complete: bool = True
    analysis_state: str = "ready"
    analysis_coverage: dict[str, dict[str, int]] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class AskEvidence(ReflectModel):
    kind: str
    id: str
    summary: str
    rule_score: float = Field(ge=0, le=1)


class AskAnswer(ReflectModel):
    question: str
    answer: str
    guidance: list[str]
    evidence: list[AskEvidence]
    rule_score: float = Field(ge=0, le=1)
    workflow_id: str | None = None
    freshness: str | None = None
    constraints: list[str] = Field(default_factory=list)
    verification: list[str] = Field(default_factory=list)
    fallback: str | None = None
    limitations: list[str] = Field(default_factory=list)
