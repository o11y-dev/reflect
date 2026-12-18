"""Compact skill views keep applicability claims separate from exact instructions."""

import json

from reflect.context import ReflectContextService
from tests.evaluation.test_evaluation_service import approved as approved


def test_applicability_preview_does_not_deliver_instructions_or_claim_a_match(approved):
    _, app, _, _, version, _ = approved
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        full = context.explain(version)
        before = read.conn.total_changes
        preview = context.explain(version, view="applicability")
        assert read.conn.total_changes == before
    assert preview["kind"] == "skill_version"
    entity = preview["entity"]
    assert entity["version_id"] == version
    assert entity["content_hash"] == full["entity"]["version"]["content_hash"]
    assert entity["applicability_state"] == "unassessed"
    assert entity["abstain_when"] == ["No change is needed"]
    assert entity["preview_truncated"] is False
    assert "content_markdown" not in json.dumps(preview)
    assert "instructions" not in entity


def test_instruction_view_keeps_exact_version_without_loading_the_evidence_graph(approved, monkeypatch):
    _, app, _, _, version, _ = approved
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        full = context.explain(version)

        def unexpected_graph_read(*args, **kwargs):
            raise AssertionError("Instruction retrieval must not load source execution graphs")

        monkeypatch.setattr(context.agent_inspection, "skill_source_execution_units", unexpected_graph_read)
        before = read.conn.total_changes
        compact = context.explain(version, view="instructions")
        assert read.conn.total_changes == before
    entity = compact["entity"]
    assert entity["version"] == {
        key: full["entity"]["version"][key] for key in ("id", "content_hash", "content_markdown")
    }
    assert entity["instructions_truncated"] is False
    assert "source_execution_units" not in entity
    assert "usage_occurrences" not in entity
    assert "measurements" not in entity
    assert "evidence" not in entity


def test_oversized_applicability_preview_is_bounded_and_explicitly_incomplete(approved):
    _, app, candidate, _, version, _ = approved
    with app.workflow_action(candidate, action_kind="review") as service:
        # Exercise canonical version data without generating new guidance.
        workflow = {
            "preconditions": ["漢" * 1_000 for _ in range(12)],
            "abstain_when": ["字" * 1_000 for _ in range(12)],
        }
        service.conn.execute("UPDATE skill_versions SET workflow_json=? WHERE id=?", (json.dumps(workflow), version))
    with app.read() as read:
        preview = ReflectContextService(read.conn, initialize_schema=False).explain(version, view="applicability")
    assert preview["entity"]["applicability_state"] == "unassessed"
    assert preview["entity"]["preview_truncated"] is True
    assert len(json.dumps(preview, ensure_ascii=False).encode()) < 8_192
    assert "content_markdown" not in json.dumps(preview)


def test_compact_view_does_not_treat_a_skill_id_as_an_exact_version(approved):
    _, app, _, skill, _, _ = approved
    with app.read() as read:
        result = ReflectContextService(read.conn, initialize_schema=False).explain(skill, view="instructions")
    assert result["found"] is False
    assert result["reason"] == "skill_version_not_found"


def test_applicability_uses_requested_version_description_after_registry_metadata_changes(approved):
    _, app, candidate, skill, version, _ = approved
    with app.workflow_action(candidate, action_kind="review") as service:
        service.conn.execute("UPDATE skills SET description='A different current description' WHERE id=?", (skill,))
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        full = context.explain(version)
        preview = context.explain(version, view="applicability")
    assert preview["entity"]["description"] == full["entity"]["version"]["workflow"]["description"]
