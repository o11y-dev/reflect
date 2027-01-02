"""Shared normalization of authored instructions and canonical source citations."""

from __future__ import annotations

import sqlite3

from reflect.improvements.workflow_identity import WorkflowIdentity

_INSTRUCTION_FIELDS = (
    "schema_version",
    "slug",
    "behavior_type",
    "suggested_artifact",
    "description",
    "source_markdown",
    "steps",
    "preconditions",
    "checkpoints",
    "verification",
    "abstain_when",
    "workflow_contract",
)


def skill_artifact_identity(title: str, content: dict) -> WorkflowIdentity:
    # Fresh evidence and proposal metadata do not change authored instructions.
    return WorkflowIdentity.from_content(
        title, {key: content[key] for key in _INSTRUCTION_FIELDS if key in content}
    )


def prepare_skill_draft(
    conn: sqlite3.Connection,
    skill: dict,
    *,
    session_ids: list[str],
    evidence_bundle: dict | None,
) -> tuple[dict, dict | None]:
    from reflect.improvements.procedures import procedure_contract
    from reflect.skill_extraction import _validate_skill_draft_evidence

    evidence, procedure = _validate_skill_draft_evidence(
        conn,
        skill,
        session_ids=session_ids,
        evidence_bundle=evidence_bundle,
    )
    behavior = str(skill.get("behavior_type") or "proven_pattern")
    if behavior not in {"loop", "recovery", "verification", "exploration", "proven_pattern"}:
        raise ValueError(f"Unsupported workflow behavior type: {behavior}")
    content = {
        "schema_version": 1,
        "slug": str(skill.get("name") or "").strip(),
        "behavior_type": behavior,
        "suggested_artifact": "skill",
        "description": str(skill.get("description") or "").strip(),
        "source_markdown": str(skill.get("content") or "").strip(),
        "evidence": evidence,
    }
    for key in ("steps", "preconditions", "checkpoints", "verification", "abstain_when"):
        values = skill.get(key) or []
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError(f"Skill {key} must be a list of instructions")
        content[key] = list(values)
    if procedure:
        content["procedure"] = procedure
        content["workflow_contract"] = procedure_contract(procedure).model_dump(mode="json")
        scope_guard = (
            "The task differs from the observed procedure scope: "
            + ", ".join(
                f"{key}={procedure.get(key)}"
                for key in ("repo_id", "workspace_id", "task_archetype_id")
            )
            + "."
        )
        if scope_guard not in content["abstain_when"]:
            content["abstain_when"].append(scope_guard)
    return content, procedure
