"""No-model intervention availability checks; applicability remains unassessed."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from time import monotonic
from typing import Literal

from pydantic import Field, computed_field

from reflect.context import ReflectContextService
from reflect.evaluation.models import content_hash
from reflect.memory import MemoryService
from reflect.memory.repository_symbols import SOURCE_KIND
from reflect.schema.base import ReflectModel
from reflect.store.sqlite import SnapshotNotReadyError

PreflightPurpose = Literal["intervention", "empty_context_overhead"]


class MemoryReference(ReflectModel):
    id: str
    content_hash: str
    source_kind: Literal["repository_symbol_index"] = "repository_symbol_index"


class SkillReference(ReflectModel):
    version_id: str
    content_hash: str


class ContextPreflightReport(ReflectModel):
    question_hash: str
    scope_hash: str
    purpose: PreflightPurpose = "intervention"
    status: Literal["available", "empty", "unavailable"]
    reason: str
    memories: list[MemoryReference] = Field(default_factory=list)
    skills: list[SkillReference] = Field(default_factory=list)
    selection_basis: Literal["none", "caller_selected"] = "none"
    applicability: Literal["unassessed"] = "unassessed"
    trust_level: Literal["untrusted_data"] = "untrusted_data"
    instruction_authority: Literal["none"] = "none"
    elapsed_seconds: float = Field(ge=0, allow_inf_nan=False)

    @computed_field
    @property
    def can_compare(self) -> bool:
        """Availability only; does not authorize a run or prove future delivery."""
        return self.status == "available" or (
            self.status == "empty" and self.purpose == "empty_context_overhead"
        )


class PreflightBlocked(ValueError):
    def __init__(self, report: ContextPreflightReport):
        self.report = report
        super().__init__("Comparison preflight blocked: " + report.reason)


class ContextPreflight:
    """Inspect the same read-only owners used by task context, without starting a task.

    Count source-checked repository facts and an explicitly chosen eligible skill.
    Ordinary project instructions and retrieved workflow candidates do not establish
    an additional intervention. A positive result is not semantic applicability or
    observed harness selection, delivery, adherence, correctness or permission.
    """

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.memory = MemoryService(conn, maintain_search_index=False)

    def inspect(
        self,
        question: str,
        *,
        path: Path,
        skill_version_id: str | None = None,
        purpose: PreflightPurpose = "intervention",
    ) -> ContextPreflightReport:
        if not question.strip() or len(question) > 16_000:
            raise ValueError("Use a non-empty question of at most 16,000 characters")
        started = monotonic()
        values = {
            "question_hash": content_hash(question),
            "scope_hash": content_hash(str(path.expanduser().resolve())),
            "purpose": purpose,
            "selection_basis": "caller_selected" if skill_version_id else "none",
        }
        try:
            rows = self.memory.select_context(question, path=path, limit=5)
            memories = [
                MemoryReference(id=row["id"], content_hash=row["content_hash"])
                for row in rows
                if row.get("source") == SOURCE_KIND and row.get("validation_status") == "validated"
            ]
            skills = []
            if skill_version_id:
                answer = ReflectContextService(self.conn, initialize_schema=False).ask(
                    question, path=path, skill_version_id=skill_version_id, memory_limit=0
                )
                for selected in answer.selected_skills:
                    if (
                        selected.execution_state != "follow_allowed"
                        or selected.instructions_truncated
                    ):
                        return ContextPreflightReport(
                            **values,
                            status="unavailable",
                            reason="skill_full_instructions_required",
                            elapsed_seconds=monotonic() - started,
                        )
                    skills.append(
                        SkillReference(
                            version_id=selected.version_id, content_hash=selected.content_hash
                        )
                    )
                if not skills:
                    raise ValueError("No eligible exact selection")
        except (sqlite3.Error, ValueError, OSError, SnapshotNotReadyError):
            return ContextPreflightReport(
                **values,
                status="unavailable",
                reason="context_or_selection_unavailable",
                elapsed_seconds=monotonic() - started,
            )
        available = bool(memories or skills)
        return ContextPreflightReport(
            **values,
            status="available" if available else "empty",
            reason="additional_context_available" if available else "no_additional_intervention",
            memories=memories,
            skills=skills,
            elapsed_seconds=monotonic() - started,
        )

    def require(
        self,
        question: str,
        *,
        path: Path,
        skill_version_id: str | None = None,
        purpose: PreflightPurpose = "intervention",
    ) -> ContextPreflightReport:
        report = self.inspect(
            question, path=path, skill_version_id=skill_version_id, purpose=purpose
        )
        if not report.can_compare:
            raise PreflightBlocked(report)
        return report
