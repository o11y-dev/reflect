"""An experimental version pin narrows ordinary eligibility, never forces a skill."""

from pathlib import Path

import pytest

from reflect.context import ReflectContextService
from reflect.evaluation.service import EvaluationService
from tests.evaluation.test_evaluation_service import approved as approved


def test_exact_version_context_keeps_real_scope_and_literal_instructions(approved):
    db, app, candidate, _, version, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    treatment = EvaluationService(db).freeze_treatment(version, project)
    with app.read() as read:
        context = ReflectContextService(read.conn, initialize_schema=False)
        answer, start = context.prepare_task(
            "check-boundaries read contract edit run checks",
            path=project,
            runtime_session_id="actual-thread",
            runtime_agent="codex",
            evaluation_treatment=treatment,
            skill_version_id=version,
        )
    assert start.runtime_session_id == "actual-thread"
    assert len(answer.selected_skills) == 1
    assert answer.selected_skills[0].version_id == version
    assert answer.selected_skills[0].instructions == treatment.instructions
    assert answer.memories == []
    with app.read() as read, pytest.raises(ValueError, match="project|scope|path"):
        ReflectContextService(read.conn, initialize_schema=False).prepare_task(
            "check-boundaries", path=Path("/another"), evaluation_treatment=treatment
        )


def test_approved_but_uninstalled_pin_does_not_force_delivery(approved):
    db, app, _, _, version, project = approved
    treatment = EvaluationService(db).freeze_treatment(version, project)
    with app.read() as read:
        answer, _ = ReflectContextService(read.conn, initialize_schema=False).prepare_task(
            "check-boundaries run checks", path=project, evaluation_treatment=treatment
        )
    assert answer.selected_skills == [] and answer.workflow_id is None
