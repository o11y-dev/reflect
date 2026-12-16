from __future__ import annotations

import hashlib
import json
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from reflect.schema.base import ReflectModel


def content_hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or "\\" in value
        or "\x00" in value
        or path.is_absolute()
        or any(part in {".", "..", ".git"} for part in value.split("/"))
        or str(path) != value
    ):
        raise ValueError(f"Expected a normalized relative file path: {value!r}")
    return value


class Scenario(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    title: str = Field(min_length=1)
    value_question: str = Field(min_length=1)
    audiences: list[Literal["engineers", "teams"]]
    editable_paths: list[str]
    task: str = Field(min_length=1)
    guidance: str = Field(min_length=1)
    files: dict[str, str]
    reference_files: dict[str, str]
    oracle: str = Field(min_length=1)
    acceptance_protocol: Literal["exit_code", "unittest_receipt"] = "exit_code"

    @field_validator("editable_paths")
    @classmethod
    def valid_edits(cls, values: list[str]) -> list[str]:
        return [relative_path(value) for value in values]

    @field_validator("files", "reference_files")
    @classmethod
    def valid_files(cls, values: dict[str, str]) -> dict[str, str]:
        for name in values:
            relative_path(name)
        return values

    @model_validator(mode="after")
    def valid_reference(self):
        for name, text in self.reference_files.items():
            if name not in self.editable_paths and self.files.get(name) != text:
                raise ValueError("A reference cannot change protected scenario inputs")
        return self

    @property
    def input_hash(self) -> str:
        return content_hash({"task": self.task, "files": self.files})

    @property
    def guidance_hash(self) -> str:
        return content_hash(self.guidance)

    @property
    def scenario_hash(self) -> str:
        return content_hash(self.model_dump())

    def materialize(self, workspace: Path) -> None:
        workspace.mkdir(parents=True, exist_ok=False)
        for name, text in self.files.items():
            target = workspace / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")


class EvaluationUsage(ReflectModel):
    input_tokens: int | None = Field(default=None, ge=0, strict=True)
    cached_input_tokens: int | None = Field(default=None, ge=0, strict=True)
    output_tokens: int | None = Field(default=None, ge=0, strict=True)
    complete: bool = False
    provenance: str = "not_reported"

    @model_validator(mode="after")
    def consistent_complete_usage(self):
        if self.complete and (
            self.input_tokens is None
            or self.cached_input_tokens is None
            or self.output_tokens is None
            or self.cached_input_tokens > self.input_tokens
        ):
            raise ValueError("Complete usage requires consistent native counters")
        return self

    @property
    def total_tokens(self) -> int | None:
        if not self.complete or self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


class EvaluationRateCard(ReflectModel):
    model: str = Field(min_length=1)
    input_per_million: float = Field(ge=0, allow_inf_nan=False, strict=True)
    cached_input_per_million: float = Field(ge=0, allow_inf_nan=False, strict=True)
    output_per_million: float = Field(ge=0, allow_inf_nan=False, strict=True)
    source: str = Field(min_length=1)


class EvaluationAgentSpec(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    kind: Literal["codex", "external", "reference"]
    command: list[str]
    requested_model: str | None = None
    output_format: Literal["plain", "codex_jsonl"] = "plain"
    isolation: list[str] = Field(default_factory=list)
    configuration: dict = Field(default_factory=dict)


class EvaluationCaseRef(ReflectModel):
    id: str
    title: str
    value_question: str
    scenario_hash: str
    input_hash: str
    guidance_hash: str

    @classmethod
    def from_scenario(cls, case: Scenario) -> EvaluationCaseRef:
        return cls(
            id=case.id,
            title=case.title,
            value_question=case.value_question,
            scenario_hash=case.scenario_hash,
            input_hash=case.input_hash,
            guidance_hash=case.guidance_hash,
        )


class EvaluationAssignment(ReflectModel):
    id: str
    ordinal: int = Field(ge=0)
    scenario_id: str
    repetition: int = Field(ge=1)
    variant: Literal["baseline", "guided"]
    plan_hash: str
    scenario_hash: str
    input_hash: str
    delivered_guidance_hash: str | None


class AcquisitionReceipt(ReflectModel):
    """Private evidence of one source/discovery invocation, including failures."""

    id: str
    kind: Literal["source", "discovery"]
    status: Literal["started", "completed", "failed", "interrupted", "blocked"]
    invoked: bool = True
    requested_model: str | None
    configuration_hash: str
    evidence_hash: str | None = None
    prompt_hash: str
    output_hash: str | None = None
    session_ids: list[str] = Field(default_factory=list)
    usage: EvaluationUsage = Field(default_factory=EvaluationUsage)
    elapsed_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    exit_code: int | None = None
    reason: str = ""
    source_accepted: bool | None = None


class EvaluationTreatment(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    skill_id: str
    version_id: str
    candidate_id: str
    revision_hash: str
    content_hash: str
    instructions: str
    project_root: str
    provenance: dict = Field(default_factory=dict)
    review: dict
    discovery_receipt_id: str | None = None

    @model_validator(mode="after")
    def exact_content(self):
        if hashlib.sha256(self.instructions.encode("utf-8")).hexdigest() != self.content_hash:
            raise ValueError("The treatment content hash does not match its exact instructions")
        if self.review.get("status") not in {"approved", "active"}:
            raise ValueError("A treatment must bind an approved review")
        return self

    @property
    def snapshot_hash(self) -> str:
        return content_hash(self.model_dump())


class RepositorySpec(ReflectModel):
    source_root: str
    revision: str = Field(pattern=r"^[a-f0-9]{40,64}$")
    project_root: str
    owner_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class EvaluationPlan(ReflectModel):
    design: Literal["paired", "source"] = "paired"
    repository: RepositorySpec | None = None
    method: Literal["curated_guidance", "skill_mcp"] = "curated_guidance"
    treatment: EvaluationTreatment | None = None
    acquisition: list[AcquisitionReceipt] = Field(default_factory=list)
    max_invocations: int | None = Field(default=None, ge=1, le=4096)
    runner_version: str = Field(default_factory=lambda: version("o11y-reflect"))
    schema_version: Literal[2] = 2
    mode: Literal["agent", "demo"]
    scenarios: list[EvaluationCaseRef] = Field(min_length=1, max_length=64)
    agent: EvaluationAgentSpec
    repeats: int = Field(default=1, ge=1, le=20)
    seed: int = 20261212
    timeout_seconds: float = Field(default=180, gt=0, le=3600, allow_inf_nan=False)
    rate_card: EvaluationRateCard | None = None
    delivery_scope: Literal["additional_scenario_guidance", "additional_reflect_guidance"] = (
        "additional_scenario_guidance"
    )

    @model_validator(mode="after")
    def distinct_cases(self):
        if len({case.id for case in self.scenarios}) != len(self.scenarios):
            raise ValueError("Choose each scenario once; use repeats for repetitions")
        if (self.mode == "demo") != (self.agent.kind == "reference"):
            raise ValueError("The reference runner must remain a demonstration")
        if self.rate_card and self.rate_card.model != self.agent.requested_model:
            raise ValueError("The rate card must name the requested model exactly")
        if (self.method == "skill_mcp") != (self.treatment is not None):
            raise ValueError("A skill MCP evaluation must bind one reviewed treatment")
        if self.comparison_purpose not in ("intervention", "empty_context_overhead"):
            raise ValueError("Declare intervention or empty_context_overhead before freezing the plan")
        authentication = self.agent.configuration.get('authentication')
        if authentication not in (None, 'current', 'openai_api_key') or (
            authentication == 'openai_api_key' and self.agent.kind != 'codex'
        ):
            raise ValueError('API-key authentication requires the native Codex adapter')
        if self.treatment:
            object.__setattr__(self, "delivery_scope", "additional_reflect_guidance")
        if len({receipt.id for receipt in self.acquisition}) != len(self.acquisition):
            raise ValueError("Acquisition receipt IDs must be unique")
        if self.max_invocations is not None and self.planned_invocations > self.max_invocations:
            raise ValueError("The evaluation exceeds its invocation budget")
        return self

    @property
    def comparison_purpose(self) -> Literal["intervention", "empty_context_overhead"]:
        return self.agent.configuration.get("comparison_purpose", "intervention")

    @property
    def planned_invocations(self) -> int:
        return len(self.scenarios) * self.repeats * (1 if self.design == "source" else 2) + sum(
            receipt.invoked for receipt in self.acquisition
        )

    @property
    def invocation_limit(self) -> int:
        return (
            self.max_invocations if self.max_invocations is not None else self.planned_invocations
        )

    @property
    def plan_hash(self) -> str:
        return content_hash(self.model_dump())

    @property
    def assignment_order(self) -> list[EvaluationAssignment]:
        import random

        rng = random.Random(self.seed)
        plan_hash = self.plan_hash
        result = []
        for repetition in range(1, self.repeats + 1):
            for case in self.scenarios:
                variants = ["baseline"] if self.design == "source" else ["baseline", "guided"]
                rng.shuffle(variants)
                for variant in variants:
                    result.append(
                        EvaluationAssignment(
                            id=f"{case.id}:{repetition}:{variant}",
                            ordinal=len(result),
                            scenario_id=case.id,
                            repetition=repetition,
                            variant=variant,
                            plan_hash=plan_hash,
                            scenario_hash=case.scenario_hash,
                            input_hash=case.input_hash,
                            delivered_guidance_hash=(
                                self.treatment.content_hash
                                if self.treatment
                                else case.guidance_hash
                            )
                            if variant == "guided"
                            else None,
                        )
                    )
        return result


class EvaluationAttempt(EvaluationAssignment):
    model_config = ConfigDict(str_strip_whitespace=False)

    directory: str
    status: Literal[
        "started",
        "completed",
        "agent_error",
        "timed_out",
        "output_limit",
        "guard_failed",
        "interrupted",
        "setup_error",
        "acceptance_error",
    ] = "started"
    acceptance: Literal["passed", "failed", "unavailable"] = "unavailable"
    delivery_scope: Literal["additional_scenario_guidance", "additional_reflect_guidance"] = (
        "additional_scenario_guidance"
    )
    elapsed_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    check_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    total_elapsed_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    exit_code: int | None = None
    usage: EvaluationUsage = Field(default_factory=EvaluationUsage)
    reason: str = ""
    guard_violations: list[str] = Field(default_factory=list)
    native_thread_id: str | None = None
    task_run_ids: list[str] = Field(default_factory=list)
    delivery: Literal["not_applicable", "missing", "partial", "delivered", "unverified"] = (
        "not_applicable"
    )
    completion_recorded: bool = False
    native_sources: list[str] = Field(default_factory=list)

    def validate_evidence(self) -> None:
        relative_path(self.directory)
        inconsistent = (
            (
                self.status == "completed"
                and (self.exit_code != 0 or self.acceptance == "unavailable")
            )
            or (self.status != "completed" and self.acceptance != "unavailable")
            or (bool(self.guard_violations) != (self.status == "guard_failed"))
            or (
                self.status == "started"
                and (
                    self.exit_code is not None
                    or self.elapsed_seconds is not None
                    or self.check_seconds is not None
                    or self.total_elapsed_seconds is not None
                    or self.usage != EvaluationUsage()
                    or self.reason
                )
            )
        )
        if inconsistent:
            raise ValueError("Inconsistent evaluation attempt state")

    @property
    def accepted(self) -> bool | None:
        if self.status in {"agent_error", "timed_out", "output_limit", "guard_failed"}:
            return False
        if self.status == "completed" and self.acceptance != "unavailable":
            return self.acceptance == "passed"
        return None


class EvaluationDistribution(ReflectModel):
    count: int
    total: float | None = None
    median: float | None = None
    p90: float | None = None


class EvaluationVariant(ReflectModel):
    planned: int
    recorded: int
    accepted: int
    failed: int
    unknown: int
    statuses: dict[str, int]
    agent_seconds: EvaluationDistribution
    check_seconds: EvaluationDistribution
    total_seconds: EvaluationDistribution
    usage_known: int
    known_tokens: int | None
    total_tokens: int | None
    priced: int
    known_cost_usd: float | None
    total_cost_usd: float | None
    cost_per_accepted_usd: float | None


class EvaluationPairs(ReflectModel):
    planned: int
    complete: int
    unknown: int
    both_accepted: int
    baseline_only: int
    guided_only: int
    neither_accepted: int


class EvaluationCaseReport(ReflectModel):
    id: str
    title: str
    value_question: str
    scenario_hash: str
    input_hash: str
    guidance_hash: str
    variants: dict[str, EvaluationVariant]
    pairs: EvaluationPairs


class EvaluationSetup(ReflectModel):
    planned: int = 0
    usage_known: int = 0
    known_tokens: int | None = None
    total_tokens: int | None = None
    priced: int = 0
    known_cost_usd: float | None = None
    total_cost_usd: float | None = None
    statuses: dict[str, int] = Field(default_factory=dict)
    seconds: EvaluationDistribution = Field(default_factory=lambda: EvaluationDistribution(count=0))


class EvaluationTreatmentSummary(ReflectModel):
    skill_id: str
    version_id: str
    candidate_id: str
    revision_hash: str
    content_hash: str
    snapshot_hash: str
    discovery_receipt_id: str | None = None
    source_session_ids: list[str] = Field(default_factory=list)


class EvaluationLifecycleCoverage(ReflectModel):
    planned: int
    recorded: int
    delivery: dict[str, int]
    completion_recorded: int


class EvaluationReport(ReflectModel):
    native_authentication: Literal['current', 'openai_api_key'] | None = None
    api_base_url_hash: str | None = None
    preflight: list[dict] = Field(default_factory=list)
    preflight_setup_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    lifecycle: dict[str, EvaluationLifecycleCoverage] = Field(default_factory=dict)
    method: Literal["curated_guidance", "skill_mcp"] = "curated_guidance"
    setup: EvaluationSetup = Field(default_factory=EvaluationSetup)
    setup_phases: dict[str, EvaluationSetup] = Field(default_factory=dict)
    treatment: EvaluationTreatmentSummary | None = None
    design: Literal["paired", "source"] = "paired"
    schema_version: Literal[2] = 2
    reflect_version: str
    mode: Literal["agent", "demo"]
    plan_hash: str
    requested_model: str | None
    agent_kind: str
    seed: int
    repeats: int
    timeout_seconds: float
    planned_attempts: int
    recorded_attempts: int
    scope: str = "Baseline receives no additional scenario guidance from this runner; other provider context is unverified."
    interpretation: str = "Selected local cases only; acceptance is independently checked. No automatic winner or causal certainty."
    price_basis: str = "Optional user-supplied rate estimate, not a provider bill; inclusive input is split into uncached and cached input."
    rate_card_hash: str | None
    rate_card: dict[str, float] | None
    variants: dict[str, EvaluationVariant]
    pairs: EvaluationPairs
    case_mean_acceptance: dict[str, float | None]
    cases: list[EvaluationCaseReport]
