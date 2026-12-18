"""Retrieval is not a decision to execute a workflow or evidence of its use."""

import pytest

from reflect.context import ReflectContextService
from reflect.evaluation.service import EvaluationService
from tests.evaluation.test_evaluation_service import approved as approved


@pytest.mark.parametrize("question", [
    "Check the receipt acceptance boundary",
    "Check linked file boundaries",
    "Check boundaries; the implementation is already correct",
])
def test_word_matches_do_not_deliver_instructions_or_record_skill_use(approved, question):
    _, app, candidate, _, _, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        answer, start = context.prepare_task(question, path=project, memory_limit=0)
    assert answer.guidance == []
    assert answer.selected_skills == []
    assert answer.workflow_id is None
    assert start.selected_skills == []
    assert start.workflow_id is None
    assert any(item.kind == "workflow" for item in answer.evidence)
    assert any("explicit" in item for item in answer.limitations)


def test_caller_can_select_exact_reviewed_installed_version_without_word_overlap(approved, monkeypatch):
    _, app, candidate, _, version, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        expected = context.explain(version, view="instructions")["entity"]["version"]
        def unexpected_evidence_graph(*args, **kwargs):
            raise AssertionError("Task selection must not load the full registry evidence graph")
        monkeypatch.setattr(context.improvements.skills, "show", unexpected_evidence_graph)
        before = read.conn.total_changes
        answer, start = context.prepare_task(
            "ZXQ", path=project, memory_limit=0, skill_version_id=version,
        )
        assert read.conn.total_changes == before
    assert answer.workflow_id == candidate
    assert len(answer.selected_skills) == len(start.selected_skills) == 1
    selected = answer.selected_skills[0]
    assert selected.version_id == version
    assert selected.content_hash == expected["content_hash"]
    assert selected.instructions == expected["content_markdown"]
    assert selected.applicability_basis == "caller_selected"
    assert start.selected_skills[0].applicability_basis == "caller_selected"


@pytest.mark.parametrize("invalid", [
    "unknown", "uninstalled", "different_project", "changed_review", "changed_instructions", "changed_installation", "changed_file",
])
def test_explicit_choice_cannot_bypass_version_review_or_project_deployment(approved, invalid):
    _, app, candidate, _, version, project = approved
    if invalid != "uninstalled":
        with app.workflow_action(candidate, action_kind="apply") as service:
            service.workflows.apply(candidate, project_root=project)
    if invalid == "changed_review":
        with app.workflow_action(candidate, action_kind="review") as service:
            service.conn.execute("UPDATE workflow_candidates SET status='rejected' WHERE id=?", (candidate,))
    if invalid == "changed_instructions":
        with app.workflow_action(candidate, action_kind="review") as service:
            service.conn.execute("UPDATE skill_versions SET content_markdown='different instructions' WHERE id=?", (version,))
    if invalid == "changed_installation":
        with app.workflow_action(candidate, action_kind="apply") as service:
            service.conn.execute("UPDATE interventions SET applied_hash='different version' WHERE status='active'")
    if invalid == "changed_file":
        (project / ".agents/skills/check-boundaries/SKILL.md").write_text("Changed externally")
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        with pytest.raises(ValueError, match="version|review|approved|installed"):
            context.prepare_task(
                "Check boundaries", path=project.parent / "other" if invalid == "different_project" else project,
                skill_version_id="skill_version_unknown" if invalid == "unknown" else version,
            )


def test_evaluation_pin_does_not_make_the_callers_selection(approved):
    db, app, candidate, _, version, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    treatment = EvaluationService(db).freeze_treatment(version, project)
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        answer, start = context.prepare_task("Check boundaries", path=project, evaluation_treatment=treatment)
        assert not answer.selected_skills and not start.selected_skills
        with pytest.raises(ValueError, match="frozen|version"):
            context.prepare_task(
                "Check boundaries", path=project, evaluation_treatment=treatment,
                skill_version_id="skill_version_other",
            )


def test_selected_installation_uses_the_existing_deployment_newline_convention(approved):
    _, app, candidate, _, version, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    artifact = project / ".agents/skills/check-boundaries/SKILL.md"
    artifact.write_bytes(artifact.read_bytes().replace(b"\n", b"\r\n"))
    with app.read() as read:
        answer, _ = ReflectContextService(read.conn, initialize_schema=False).prepare_task(
            "Check boundaries", path=project, skill_version_id=version,
        )
    assert len(answer.selected_skills) == 1
