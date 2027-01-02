"""Conservative, read-only routing of skill maintenance proposals.

An exact scoped procedure contract is a structural guard, not a semantic proof.
Every changed instruction still needs operator review and later task selection.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from typing import Literal

from pydantic import BaseModel, Field

from reflect.improvements.procedures import independent_session, procedure_contract
from reflect.improvements.skill_drafting import prepare_skill_draft, skill_artifact_identity
from reflect.improvements.skills import SkillRegistryService, _normalize_slug

_PROCEDURE_LIMIT = 8
_VERSION_LIMIT = 100
_INSTRUCTION_BYTE_LIMIT = 8_000


class MaintenanceTarget(BaseModel):
    skill_id: str
    version_id: str
    version: int
    content_hash: str
    candidate_id: str
    candidate_revision_hash: str
    review_status: str
    version_status: str


class MaintenanceDecision(BaseModel):
    action: Literal["reuse", "update", "create", "abstain"]
    reason: str
    base: MaintenanceTarget | None = None
    contract_signature: str | None = None
    proposed_revision_hash: str | None = None
    checked_execution_count: int = 0
    source_execution_ids: list[str] = Field(default_factory=list)
    source_session_ids: list[str] = Field(default_factory=list)
    source_pattern_ids: list[str] = Field(default_factory=list)
    new_checked_roots: list[str] = Field(default_factory=list)
    requires_review: bool = True
    semantic_compatibility: Literal["unassessed"] = "unassessed"
    instruction_authority: Literal["none"] = "none"


class SkillMaintenancePlanner:
    """Bind proposals to canonical checks and the exact registry snapshot inspected."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.registry = SkillRegistryService(conn, initialize_schema=False)

    def _existing(self, signature: str) -> tuple[list[dict], str | None]:
        rows = self.conn.execute(
            """SELECT s.id,sv.id,sv.version,sv.content_hash,sv.workflow_candidate_id,sv.status,
                      length(CAST(sv.workflow_json AS BLOB))
               FROM skills s JOIN skill_versions sv ON sv.id=s.current_version_id
               WHERE json_valid(sv.workflow_json) AND
                     json_extract(sv.workflow_json,'$.workflow_contract.signature_hash')=?
               ORDER BY s.id,sv.id LIMIT ?""",
            (signature, _VERSION_LIMIT + 1),
        ).fetchall()
        if len(rows) > _VERSION_LIMIT:
            return [], "inventory_limit"
        if (
            not rows
            and self.conn.execute(
                "SELECT 1 FROM workflow_candidates WHERE contract_signature=? LIMIT 1",
                (signature,),
            ).fetchone()
        ):
            return [], "base_unavailable"
        snapshots = []
        for skill_id, version_id, version, content_hash, candidate_id, status, size in rows:
            if size > 32_000:
                return [], "base_requires_inspection"
            candidate = self.registry.repository.get_candidate(candidate_id or "")
            if candidate is None:
                return [], "base_unavailable"
            identity = skill_artifact_identity(candidate.title, candidate.content)
            if identity.contract_signature != signature:
                return [], "base_changed"
            instructions = {
                key: candidate.content.get(key)
                for key in (
                    "slug",
                    "behavior_type",
                    "description",
                    "source_markdown",
                    "steps",
                    "preconditions",
                    "checkpoints",
                    "verification",
                    "abstain_when",
                )
            }
            if (
                len(json.dumps(instructions, ensure_ascii=False).encode("utf-8"))
                > _INSTRUCTION_BYTE_LIMIT
            ):
                return [], "base_requires_inspection"
            target = MaintenanceTarget(
                skill_id=skill_id,
                version_id=version_id,
                version=version,
                content_hash=content_hash,
                candidate_id=candidate.id,
                candidate_revision_hash=candidate.revision_hash,
                review_status=candidate.status.value,
                version_status=status,
            )
            if (
                hashlib.sha256(
                    self.registry.workflows._render_skill(candidate).encode("utf-8")
                ).hexdigest()
                != content_hash
            ):
                return [], "base_changed"
            try:
                self.registry.reviewed_version(version_id)
                reviewed = True
            except ValueError:
                reviewed = False
            snapshots.append(
                {
                    **target.model_dump(mode="json"),
                    "contract_signature": signature,
                    "artifact_revision_hash": identity.revision_hash,
                    "review_eligible": reviewed,
                    "instructions": instructions,
                    "evidence": candidate.content.get("evidence") or {},
                }
            )
        return snapshots, None

    def enrich(self, packet: dict) -> dict:
        """Attach bounded, complete current-version snapshots before authoring."""
        shown = copy.deepcopy(packet)
        procedures = shown.get("procedure_evidence", {}).get("procedures", [])[:_PROCEDURE_LIMIT]
        inventory, errors = [], {}
        for procedure in procedures:
            signature = procedure_contract(procedure).signature_hash
            existing, error = self._existing(signature)
            inventory.extend(existing)
            if error:
                errors[signature] = error
        shown["maintenance"] = {
            "source": "registry_snapshot",
            "instruction_authority": "none",
            "semantic_compatibility": "unassessed",
            "existing_skills": inventory,
            "errors": errors,
        }
        return shown

    def _checked_roots(self, evidence: dict) -> set[str]:
        return {
            root
            for example in evidence.get("examples", [])
            if example.get("verification") == "passed" and not example.get("signals_truncated")
            if (root := independent_session(self.conn, example["session_id"])) is not None
        }

    def _previous_evidence(self, base: dict) -> dict:
        from reflect.skill_extraction import _validate_skill_draft_evidence

        # Current discovery samples a few recent examples. Recheck the exact old
        # citations separately so a new example cannot evict its own baseline.
        # Historical fields remain untrusted: the validator rereads canonical
        # scope, fingerprints, checks and operations before counting any root.
        candidate = self.registry.repository.get_candidate(base["candidate_id"])
        if candidate is None or candidate.revision_hash != base["candidate_revision_hash"]:
            raise ValueError("Base evidence changed")
        procedure = candidate.content.get("procedure")
        if (
            not procedure
            or procedure_contract(procedure).signature_hash != base["contract_signature"]
        ):
            raise ValueError("Base procedure scope is unavailable")
        previous, _ = _validate_skill_draft_evidence(
            self.conn,
            {"evidence": base["evidence"]},
            session_ids=base["evidence"].get("session_ids", []),
            evidence_bundle={"procedure_evidence": {"procedures": [procedure]}},
        )
        return previous

    def prepare(self, packet: dict) -> tuple[dict, list[MaintenanceDecision]]:
        """Skip authoring for weak evidence and versions with no new checked root."""
        from reflect.skill_extraction import _validate_skill_draft_evidence

        shown = self.enrich(packet)
        groups = shown.get("procedure_evidence", {}).get("procedures", [])
        eligible, decisions = [], []
        for group in groups[:_PROCEDURE_LIMIT]:
            signature = procedure_contract(group).signature_hash
            decision = MaintenanceDecision(
                action="abstain", reason="evidence_unavailable", contract_signature=signature
            )
            examples = group.get("supporting_examples", []) + group.get("counterexamples", [])
            sessions = sorted({item["session_id"] for item in examples})
            try:
                evidence, _ = _validate_skill_draft_evidence(
                    self.conn,
                    {
                        "evidence": {
                            "procedure_signature": group["signature"],
                            **{
                                key: group.get(key)
                                for key in ("repo_id", "workspace_id", "task_archetype_id")
                            },
                            "execution_ids": [item["execution_unit_id"] for item in examples],
                            "session_ids": sessions,
                        }
                    },
                    session_ids=sessions,
                    evidence_bundle=shown,
                )
            except ValueError:
                decisions.append(decision)
                continue
            decision.checked_execution_count = evidence["checked_execution_count"]
            decision.source_execution_ids, decision.source_session_ids = (
                evidence["execution_ids"],
                evidence["session_ids"],
            )
            existing = [
                item
                for item in shown["maintenance"]["existing_skills"]
                if item["contract_signature"] == signature
            ]
            error = shown["maintenance"]["errors"].get(signature)
            if error or len(existing) > 1:
                decision.reason = error or "ambiguous_existing_versions"
            elif not existing:
                eligible.append(group)
                continue
            else:
                base = existing[0]
                decision.base = MaintenanceTarget.model_validate(
                    {key: base[key] for key in MaintenanceTarget.model_fields}
                )
                try:
                    previous = self._previous_evidence(base)
                except ValueError:
                    decision.reason = "base_evidence_unavailable"
                    decisions.append(decision)
                    continue
                new_roots = self._checked_roots(evidence) - self._checked_roots(previous)
                if base["review_status"] in {"stale", "rejected"} or base["version_status"] in {
                    "stale",
                    "rejected",
                    "rolled_back",
                }:
                    decision.reason = "ineligible_base"
                elif not new_roots:
                    decision.action, decision.reason = (
                        "reuse",
                        "no_new_independent_check_keep_version",
                    )
                    decision.requires_review = not base["review_eligible"]
                elif not base["review_eligible"]:
                    decision.reason = "unreviewed_base"
                else:
                    eligible.append(group)
                    continue
            decisions.append(decision)
        shown["procedure_evidence"]["procedures"] = eligible
        shown["actionable_leads"] = []
        shown["maintenance"].update(
            procedure_scan_limit=_PROCEDURE_LIMIT,
            excluded_procedure_count=max(0, len(groups) - _PROCEDURE_LIMIT),
        )
        return shown, decisions

    def plan(
        self, drafts: list[dict], *, session_ids: list[str], evidence_bundle: dict
    ) -> list[MaintenanceDecision]:
        if len(drafts) > _PROCEDURE_LIMIT:
            raise ValueError("Maintenance authoring exceeds the bounded procedure limit")
        decisions = [
            self._decide(draft, session_ids=session_ids, packet=evidence_bundle) for draft in drafts
        ]
        signatures = [item.contract_signature for item in decisions if item.contract_signature]
        for item in decisions:
            if item.contract_signature and signatures.count(item.contract_signature) > 1:
                item.action, item.reason = "abstain", "ambiguous_proposals"
                item.requires_review = True
        return decisions

    def _decide(self, draft: dict, *, session_ids: list[str], packet: dict) -> MaintenanceDecision:
        decision = MaintenanceDecision(action="abstain", reason="evidence_unavailable")
        if not isinstance(draft, dict) or len(json.dumps(draft).encode("utf-8")) > 16_000:
            return decision
        try:
            content, procedure = prepare_skill_draft(
                self.conn,
                draft,
                session_ids=session_ids,
                evidence_bundle=packet,
            )
        except ValueError:
            return decision
        evidence = content["evidence"]
        decision.checked_execution_count = evidence["checked_execution_count"]
        decision.source_execution_ids = evidence["execution_ids"]
        decision.source_session_ids = evidence["session_ids"]
        decision.source_pattern_ids = evidence.get("pattern_ids", [])
        if (
            not content["slug"]
            or content["slug"] != _normalize_slug(content["slug"])
            or not (content["source_markdown"] or any(step.strip() for step in content["steps"]))
        ):
            decision.reason = "invalid_instructions"
            return decision
        if not procedure or evidence["status"] != "observed_checks":
            decision.reason = "insufficient_observed_checks"
            return decision
        identity = skill_artifact_identity(f"Workflow: {content['slug']}", content)
        signature = identity.contract_signature
        decision.contract_signature = signature
        decision.proposed_revision_hash = identity.revision_hash
        existing, error = self._existing(signature)
        frozen = packet.get("maintenance")
        if frozen is not None:
            expected = [
                item
                for item in frozen.get("existing_skills", [])
                if item.get("contract_signature") == signature
            ]
            if existing != expected or error != frozen.get("errors", {}).get(signature):
                decision.reason = "base_changed"
                return decision
        if error:
            decision.reason = error
            return decision
        if not existing:
            decision.action, decision.reason = "create", "new_scoped_procedure"
            decision.new_checked_roots = sorted(self._checked_roots(evidence))
            return decision
        if len(existing) != 1:
            decision.reason = "ambiguous_existing_versions"
            return decision
        base = existing[0]
        decision.base = MaintenanceTarget.model_validate(
            {key: base[key] for key in MaintenanceTarget.model_fields}
        )
        if base["review_status"] in {"stale", "rejected"} or base["version_status"] in {
            "stale",
            "rejected",
            "rolled_back",
        }:
            decision.reason = "ineligible_base"
            return decision
        try:
            previous = self._previous_evidence(base)
        except ValueError:
            decision.reason = "base_evidence_unavailable"
            return decision
        if base["artifact_revision_hash"] == identity.revision_hash:
            decision.action, decision.reason = "reuse", "unchanged_instructions"
            decision.requires_review = not base["review_eligible"]
            return decision
        if not base["review_eligible"]:
            decision.reason = "unreviewed_base"
            return decision
        # Exact equality is deliberately conservative. Similar words, graphs or
        # procedure signatures cannot establish compatible preconditions.
        if any(
            base["instructions"].get(key) != content.get(key)
            for key in ("slug", "behavior_type", "preconditions", "abstain_when")
        ):
            decision.reason = "compatibility_review_required"
            return decision
        candidate = self.registry.repository.get_candidate(base["candidate_id"])
        if candidate is None or candidate.revision_hash != base["candidate_revision_hash"]:
            decision.reason = "base_changed"
            return decision
        proposed = candidate.model_copy(
            update={"title": f"Workflow: {content['slug']}", "content": content}
        )
        rendered_hash = hashlib.sha256(
            self.registry.workflows._render_skill(proposed).encode("utf-8")
        ).hexdigest()
        if rendered_hash == base["content_hash"]:
            # For example, steps shadowed by source_markdown are not a new body.
            decision.action, decision.reason, decision.requires_review = (
                "reuse",
                "unchanged_executable_instructions",
                False,
            )
            return decision
        if self.conn.execute(
            "SELECT 1 FROM skill_versions WHERE skill_id=? AND content_hash=? AND id!=? LIMIT 1",
            (base["skill_id"], rendered_hash, base["version_id"]),
        ).fetchone():
            decision.reason = "historical_version_requires_review"
            return decision
        new_roots = self._checked_roots(evidence) - self._checked_roots(previous)
        if not new_roots:
            decision.reason = "no_new_independent_check"
            return decision
        decision.action, decision.reason = "update", "new_independent_check_same_scoped_procedure"
        decision.new_checked_roots = sorted(new_roots)
        return decision
