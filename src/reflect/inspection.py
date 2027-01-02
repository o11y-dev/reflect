from __future__ import annotations

import re
import sqlite3
from enum import StrEnum
from typing import Literal

from pydantic import Field

from reflect.improvements.loops import LoopService
from reflect.improvements.models import (
    LoopKind,
    LoopRecord,
    LoopStatus,
    SkillLifecycleState,
    SkillRecord,
    WorkflowCandidateRecord,
    WorkflowStatus,
)
from reflect.improvements.skills import SkillRegistryService
from reflect.improvements.workflows import WorkflowService
from reflect.schema.base import ReflectModel
from reflect.store.sqlite import snapshot_incomplete


class SkillAvailability(StrEnum):
    """Installation availability filter for agent-facing skill discovery."""

    ANY = "any"
    INSTALLED = "installed"
    NOT_INSTALLED = "not_installed"


class SkillMatchMode(StrEnum):
    """Explicit lexical retrieval modes; neither assesses applicability."""

    ALL_TERMS = "all_terms"
    ANY_TERMS = "any_terms"


class PatternType(StrEnum):
    """Evidence-backed pattern families exposed through MCP."""

    ALL = "all"
    WORKFLOW = "workflow"
    LOOP = "loop"


class SkillInspectionAnswer(ReflectModel):
    """Bounded, typed skill registry search result."""

    query: str = ""
    match_mode: SkillMatchMode = SkillMatchMode.ALL_TERMS
    applicability_state: Literal["unassessed"] = "unassessed"
    matched_query_terms: dict[str, list[str]] = Field(default_factory=dict)
    lifecycle: SkillLifecycleState | None = None
    availability: SkillAvailability = SkillAvailability.ANY
    source_agent: str | None = None
    minimum_evidence: int = Field(default=0, ge=0)
    skills: list[SkillRecord] = Field(default_factory=list)
    count: int = Field(default=0, ge=0)
    truncated: bool = False
    analysis_state: str = "ready"
    analysis_pending: bool = False
    evidence_state: str = "current"
    limitations: list[str] = Field(default_factory=list)


class SkillSourceExecutionUnit(ReflectModel):
    """Bounded task-level provenance for one skill version."""

    execution_unit_id: str
    session_id: str
    relationship: str
    rule_score: float = Field(ge=0, le=1)
    source: str
    title: str | None = None
    agent: str | None = None
    started_at: str
    status: str
    outcome: str | None = None
    workspace: str | None = None


class PatternInspectionAnswer(ReflectModel):
    """Bounded workflow-candidate and loop inspection result."""

    pattern_type: PatternType
    query: str = ""
    workflows: list[WorkflowCandidateRecord] = Field(default_factory=list)
    loops: list[LoopRecord] = Field(default_factory=list)
    workflow_count: int = Field(default=0, ge=0)
    loop_count: int = Field(default=0, ge=0)
    truncated: bool = False
    analysis_state: str = "ready"
    analysis_pending: bool = False
    evidence_state: str = "current"
    limitations: list[str] = Field(default_factory=list)


class _SkillQuery:
    """Normalized query and ranking strategy for one bounded registry search."""

    def __init__(self, query: str, mode: SkillMatchMode):
        self.text = query.strip().casefold()
        self.mode = mode
        terms = re.findall(r"\w+", self.text) if mode is SkillMatchMode.ANY_TERMS else self.text.split()
        self.terms = tuple(dict.fromkeys(terms))

    def matched_terms(self, skill: SkillRecord) -> list[str]:
        if not self.terms:
            return []
        metadata = " ".join((skill.id, skill.slug, skill.name, skill.description, skill.source_agent or "")).casefold()
        if self.mode is SkillMatchMode.ANY_TERMS:
            words = set(re.findall(r"\w+", metadata))
            return [term for term in self.terms if term in words]
        return [term for term in self.terms if term in metadata]

    def accepts(self, matched: list[str]) -> bool:
        return not self.text or bool(matched) and (
            self.mode is SkillMatchMode.ANY_TERMS or len(matched) == len(self.terms)
        )

    def sort_key(self, skill: SkillRecord, matched: list[str]) -> tuple[int, int, int, str, str]:
        slug = skill.slug.casefold()
        name = skill.name.casefold()
        rank = 0 if slug == self.text else 1 if slug.startswith(self.text) else 2 if name.startswith(self.text) else 3
        return (rank, -len(matched), -skill.evidence_count, skill.slug, skill.id)


class AgentInspectionService:
    """Read-only discovery over Reflect's durable skill and pattern ledgers."""

    _SOURCE_LIMIT = 500

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        skills: SkillRegistryService | None = None,
        workflows: WorkflowService | None = None,
        loops: LoopService | None = None,
    ) -> None:
        self.conn = conn
        self.skills_registry = skills or SkillRegistryService(conn)
        self.workflows = workflows or WorkflowService(conn)
        self.loops = loops or LoopService(conn)

    def search_skills(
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
        """Search already-indexed skills without refreshing or mutating the registry."""

        pending = snapshot_incomplete(self.conn)
        bounded_limit = max(1, min(limit, 100))
        search = _SkillQuery(query, match_mode)
        normalized_agent = source_agent.strip().casefold() if source_agent else None
        records = self.skills_registry.list(
            lifecycle=lifecycle,
            include_stale=True,
            limit=self._SOURCE_LIMIT,
        )
        filtered: list[tuple[SkillRecord, list[str]]] = []
        for skill in records:
            if not self._eligible_skill(
                skill,
                availability=availability,
                source_agent=normalized_agent,
                minimum_evidence=max(0, minimum_evidence),
            ):
                continue
            matched = search.matched_terms(skill)
            if search.accepts(matched):
                filtered.append((skill, matched))
        if search.text:
            filtered.sort(key=lambda item: search.sort_key(*item))
        visible = filtered[:bounded_limit]
        return SkillInspectionAnswer(
            analysis_state="pending" if pending else "ready",
            analysis_pending=pending, evidence_state="recorded" if pending else "current",
            limitations=["Stored usage, evidence, and impact have not been revalidated during the active refresh."] if pending else [],
            query=query.strip(),
            match_mode=match_mode,
            matched_query_terms={skill.id: matched for skill, matched in visible if matched},
            lifecycle=lifecycle,
            availability=availability,
            source_agent=source_agent.strip() if source_agent else None,
            minimum_evidence=max(0, minimum_evidence),
            skills=[skill for skill, _matched in visible],
            count=len(filtered),
            truncated=len(filtered) > bounded_limit or len(records) == self._SOURCE_LIMIT,
        )

    def inspect_patterns(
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

        pending = snapshot_incomplete(self.conn)
        bounded_limit = max(1, min(limit, 100))
        normalized_query = query.strip().casefold()
        workflows: list[WorkflowCandidateRecord] = []
        loops: list[LoopRecord] = []
        workflow_source_count = 0
        loop_source_count = 0

        if pattern_type in {PatternType.ALL, PatternType.WORKFLOW}:
            workflows = self.workflows.list(
                limit=self._SOURCE_LIMIT,
                statuses={workflow_status.value} if workflow_status else None,
                recorded_only=pending,
            )
            workflow_source_count = len(workflows)
            workflows = [
                item
                for item in workflows
                if self._matches_text(
                    normalized_query,
                    item.id,
                    item.title,
                    item.hypothesis,
                    item.scope,
                    str(item.content.get("slug") or ""),
                    str(item.content.get("description") or ""),
                )
            ]
        if pattern_type in {PatternType.ALL, PatternType.LOOP}:
            loops = self.loops.list(
                kind=loop_kind,
                status=loop_status,
                limit=self._SOURCE_LIMIT,
            )
            loop_source_count = len(loops)
            loops = [
                item
                for item in loops
                if self._matches_text(
                    normalized_query,
                    item.id,
                    item.title,
                    item.summary,
                    item.scope_type,
                    item.scope_id,
                    item.tool_name or "",
                )
            ]

        workflow_count = len(workflows)
        loop_count = len(loops)
        return PatternInspectionAnswer(
            analysis_state="pending" if pending else "ready",
            analysis_pending=pending, evidence_state="recorded" if pending else "current",
            limitations=["Stored procedures and evidence references are available; current comparability and impact validation are pending."] if pending else [],
            pattern_type=pattern_type,
            query=query.strip(),
            workflows=workflows[:bounded_limit],
            loops=loops[:bounded_limit],
            workflow_count=workflow_count,
            loop_count=loop_count,
            truncated=(
                workflow_count > bounded_limit
                or loop_count > bounded_limit
                or workflow_source_count == self._SOURCE_LIMIT
                or loop_source_count == self._SOURCE_LIMIT
            ),
        )

    def skill_source_execution_units(
        self,
        skill_version_id: str,
        *,
        limit: int = 50,
    ) -> list[SkillSourceExecutionUnit]:
        """Resolve version-specific task evidence without exposing raw event content."""

        rows = self.conn.execute(
            """
            SELECT eu.id, eu.session_id, e.relationship, e.confidence, eu.source,
                   s.title, a.name, eu.started_at, eu.status, eu.outcome, w.root_path
            FROM skill_evidence e
            JOIN execution_units eu ON eu.id = e.entity_id
            JOIN sessions s ON s.id = eu.session_id
            LEFT JOIN agents a ON a.id = COALESCE(eu.agent_id, s.agent_id)
            LEFT JOIN workspaces w ON w.id = COALESCE(eu.workspace_id, s.workspace_id)
            WHERE e.skill_version_id = ? AND e.entity_type = 'execution_unit'
            ORDER BY eu.started_at DESC, eu.id
            LIMIT ?
            """,
            (skill_version_id, max(1, min(limit, 100))),
        ).fetchall()
        return [
            SkillSourceExecutionUnit(
                execution_unit_id=str(row[0]),
                session_id=str(row[1]),
                relationship=str(row[2]),
                rule_score=float(row[3]),
                source=str(row[4]),
                title=str(row[5]) if row[5] else None,
                agent=str(row[6]) if row[6] else None,
                started_at=str(row[7]),
                status=str(row[8]),
                outcome=str(row[9]) if row[9] else None,
                workspace=str(row[10]) if row[10] else None,
            )
            for row in rows
        ]

    @staticmethod
    def _eligible_skill(
        skill: SkillRecord,
        *,
        availability: SkillAvailability,
        source_agent: str | None,
        minimum_evidence: int,
    ) -> bool:
        if availability is SkillAvailability.INSTALLED and not skill.installation_count:
            return False
        if availability is SkillAvailability.NOT_INSTALLED and skill.installation_count:
            return False
        if source_agent and str(skill.source_agent or "").casefold() != source_agent:
            return False
        return skill.evidence_count >= minimum_evidence

    @staticmethod
    def _matches_text(query: str, *values: str) -> bool:
        if not query:
            return True
        haystack = " ".join(values).casefold()
        return all(token in haystack for token in query.split())
