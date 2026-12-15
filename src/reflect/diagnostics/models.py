from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import ConfigDict, Field, field_validator

from reflect.evaluation.models import content_hash
from reflect.schema.base import ReflectModel


class DiagnosticConfig(ReflectModel):
    model: str = Field(min_length=1, max_length=128)
    base_url: str = 'https://api.openai.com/v1'
    timeout_seconds: float = Field(default=60, gt=0, le=120, allow_inf_nan=False)
    max_output_tokens: int = Field(default=2048, ge=256, le=4096, strict=True)
    reasoning_effort: Literal['low', 'medium'] = 'low'

    @field_validator('base_url')
    @classmethod
    def endpoint(cls, value: str) -> str:
        url = urlsplit(value)
        if (not url.hostname or url.username or url.password or url.query or url.fragment
                or (url.scheme != 'https' and not
                    (url.scheme == 'http' and url.hostname in {'localhost', '127.0.0.1', '::1'}))):
            raise ValueError('Use an HTTPS API base URL without credentials or a loopback test endpoint')
        return value.rstrip('/')


class DiagnosticHypothesis(ReflectModel):
    observed_behavior: str = Field(min_length=1, max_length=1200)
    suspected_mechanism: str = Field(min_length=1, max_length=1600)
    prerequisites: list[str] = Field(max_length=8)
    supporting_execution_ids: list[str] = Field(min_length=1, max_length=12)
    counterexample_execution_ids: list[str] = Field(max_length=12)
    proposed_verification: str = Field(min_length=1, max_length=1600)


class DiagnosticSkillProposal(ReflectModel):
    proposed_action: Literal['reuse', 'update', 'create', 'abstain']
    base_version_id: str | None
    mechanism: str = Field(min_length=1, max_length=1200)
    prerequisites: list[str] = Field(max_length=8)
    source_execution_ids: list[str] = Field(max_length=12)
    rationale: str = Field(min_length=1, max_length=1600)


class DiagnosticModelAnswer(ReflectModel):
    summary: str = Field(min_length=1, max_length=1600)
    hypotheses: list[DiagnosticHypothesis] = Field(max_length=4)
    skill_proposals: list[DiagnosticSkillProposal] = Field(max_length=8)


class DiagnosticPlan(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    schema_version: Literal[1] = 1
    id: str = Field(pattern=r'^diagnostic_[a-f0-9]{32}$')
    database_path: str
    project_root: str
    question: str = Field(min_length=1, max_length=2000)
    config: DiagnosticConfig
    created_at: str
    evidence_hash: str
    prompt_hash: str
    request_hash: str
    preparation_seconds: float = Field(ge=0, allow_inf_nan=False)
    max_invocations: Literal[1] = 1
    transport: Literal['openai_responses_text_only'] = 'openai_responses_text_only'
    tools_enabled: Literal[False] = False

    @property
    def plan_hash(self) -> str:
        return content_hash(self.model_dump(mode='json'))
