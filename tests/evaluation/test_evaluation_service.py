"""Registry-backed plans preserve real review boundaries and durable provenance."""

import json
import sqlite3

import pytest

from reflect.application import ReflectApplication
from reflect.backend_runtime import action_store_path
from reflect.evaluation.models import AcquisitionReceipt
from tests.backend_helpers import publish_actions
from tests.test_dashboard_sql_api import _seed_sql_report_db


@pytest.fixture
def approved(tmp_path):
    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    from reflect.store.evidence_revision import install_evidence_revision_tracking

    with sqlite3.connect(db) as conn:
        install_evidence_revision_tracking(conn)
    publish_actions(db)
    app = ReflectApplication(db)
    candidate = app.create_workflow(
        content={
            "slug": "check-boundaries",
            "description": "Check bounded changes",
            "steps": ["Read the contract", "Edit within scope", "Run checks"],
            "verification": ["Confirm the independent check"],
            "abstain_when": ["No change is needed"],
        }
    )
    with app.workflow_action(candidate["id"], action_kind="review") as service:
        service.workflows.approve(candidate["id"], actor="reviewer")
        service.skills.sync_workflow_candidates([candidate["id"]])
        skill = service.skills.skill_for_candidate(candidate["id"])
        version = service.skills.show(skill.id).versions[0]
    project = tmp_path / "project"
    project.mkdir()
    return db, app, candidate["id"], skill.id, version.id, project


def test_reviewed_uninstalled_version_is_eligible_and_later_revision_is_rejected(approved):
    from reflect.evaluation.service import EvaluationService

    db, app, candidate, skill, version, project = approved
    evaluations = EvaluationService(db)
    treatment = evaluations.freeze_treatment(version, project)
    assert treatment.skill_id == skill and treatment.candidate_id == candidate
    assert treatment.review["actor"] == "reviewer"
    assert not (project / ".agents").exists()
    evaluations.validate_treatment(treatment)
    with app.workflow_action(candidate, action_kind="review") as service:
        service.conn.execute(
            "UPDATE workflow_candidates SET status='rejected' WHERE id=?", (candidate,)
        )
    with pytest.raises(ValueError, match="approved|review|changed"):
        evaluations.validate_treatment(treatment)


def test_existing_user_state_is_migrated_without_touching_reviews(approved):
    from reflect.store.evaluations import EvaluationIndex

    db, _, candidate, _, _, _ = approved
    index = EvaluationIndex(action_store_path(db))
    index.migrate()
    index.migrate()
    with sqlite3.connect(index.path) as conn:
        assert (
            conn.execute(
                "SELECT status FROM workflow_candidates WHERE id=?", (candidate,)
            ).fetchone()[0]
            == "approved"
        )
        assert (
            conn.execute(
                "SELECT value FROM user_state_metadata WHERE key='engineering_evaluation_schema'"
            ).fetchone()[0]
            == 1
        )
    assert index.list() == []


def test_discovery_receipts_cannot_rewrite_original_inputs(tmp_path):
    from reflect.store.evaluations import EvaluationIndex

    index = EvaluationIndex(tmp_path / "actions.db")
    index.migrate()
    start = AcquisitionReceipt(
        id="receipt_one",
        kind="discovery",
        status="started",
        requested_model="selected",
        configuration_hash="config",
        evidence_hash="evidence",
        prompt_hash="prompt",
    )
    index.start_receipt(start, tmp_path / "private")
    finished = start.model_copy(
        update={"status": "completed", "output_hash": "output", "elapsed_seconds": 1.25}
    )
    index.finish_receipt(finished)
    assert index.receipt(start.id).output_hash == "output"
    with pytest.raises(ValueError, match="finished|started"):
        index.finish_receipt(finished)
    other = start.model_copy(update={"id": "receipt_two"})
    index.start_receipt(other, tmp_path / "private2")
    with pytest.raises(ValueError, match="identity|inputs"):
        index.finish_receipt(
            other.model_copy(update={"status": "failed", "prompt_hash": "different"})
        )


def test_authoring_usage_accumulates_all_native_turns():
    from reflect.skill_extraction import _decode_skill_authoring_output

    events = [
        {"type": "turn.started"},
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 20, "cached_input_tokens": 4, "output_tokens": 2},
        },
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "[]"}},
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 30, "cached_input_tokens": 5, "output_tokens": 3},
        },
    ]
    _, usage = _decode_skill_authoring_output(
        "\n".join(json.dumps(event) for event in events), output_format="codex_jsonl"
    )
    assert (
        usage["input_tokens"] == 50
        and usage["cached_input_tokens"] == 9
        and usage["output_tokens"] == 5
    )


def test_bounded_authoring_retains_receipt_for_real_child(tmp_path):
    import sys

    from reflect.evaluation.discovery import DiscoveryInvocation
    from reflect.store.evaluations import EvaluationIndex

    index = EvaluationIndex(tmp_path / "actions.db")
    index.migrate()
    events = [
        {"type": "thread.started", "thread_id": "actual-thread"},
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 5, "cached_input_tokens": 1, "output_tokens": 2},
        },
    ]
    command = [
        sys.executable,
        "-c",
        f"import sys;print({json.dumps(chr(10).join(json.dumps(event) for event in events))});sys.stdin.read()",
    ]
    invocation = DiscoveryInvocation(
        index, root=tmp_path / "private", requested_model="selected", timeout_seconds=2
    )
    result = invocation.run(
        command,
        prompt="private task",
        evidence={"sessions": ["source-one"]},
        cwd=tmp_path,
        bounded=True,
        output_format="codex_jsonl",
    )
    receipt = index.receipt(invocation.receipt.id)
    assert result.returncode == 0 and receipt.status == "completed"
    assert receipt.usage.total_tokens == 7 and receipt.elapsed_seconds is not None
    assert receipt.prompt_hash and receipt.output_hash and receipt.evidence_hash
    assert (invocation.directory / "prompt.txt").read_text() == "private task"
    assert receipt.requested_model == "selected"


def test_failed_discovery_keeps_completed_usage_and_source_links(tmp_path):
    import sys

    from reflect.evaluation.discovery import DiscoveryInvocation
    from reflect.store.evaluations import EvaluationIndex

    index = EvaluationIndex(tmp_path / "actions.db")
    index.migrate()
    events = json.dumps(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 9, "cached_input_tokens": 1, "output_tokens": 2},
        }
    )
    invocation = DiscoveryInvocation(index, root=tmp_path / "receipts", requested_model="selected")
    invocation.run(
        [sys.executable, "-c", f"import sys;print({events!r});sys.exit(1)"],
        prompt="task",
        evidence={"sessions": [{"id": "real-source"}]},
        cwd=tmp_path,
        bounded=True,
        output_format="codex_jsonl",
    )
    receipt = index.receipt(invocation.receipt_id)
    assert receipt.status == "failed" and receipt.usage.total_tokens == 11
    assert receipt.session_ids == ["real-source"]


@pytest.mark.parametrize("exit_code", [0, 2])
def test_discovery_cleanup_denial_keeps_usage_partial_and_error_visible(tmp_path, monkeypatch, exit_code):
    import os
    import sys

    from reflect.evaluation.discovery import DiscoveryInvocation
    from reflect.store.evaluations import EvaluationIndex

    def denied_group_signal(*_args):
        raise PermissionError(1, "process group cleanup denied")

    monkeypatch.setattr(os, "killpg", denied_group_signal)
    index = EvaluationIndex(tmp_path / "actions.db")
    event = json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 9, "cached_input_tokens": 1, "output_tokens": 2,
    }})
    invocation = DiscoveryInvocation(index, root=tmp_path / "receipts", requested_model="selected")
    result = invocation.run(
        [sys.executable, "-c", f"print({event!r});raise SystemExit({exit_code})"],
        prompt="task", evidence={"sessions": ["source"]}, cwd=tmp_path,
        bounded=True, output_format="codex_jsonl",
    )
    receipt = index.receipt(invocation.receipt_id)
    assert receipt.usage.input_tokens == 9 and not receipt.usage.complete
    assert receipt.status == "failed" and result.returncode != 0
    assert "cleanup" in receipt.reason and "denied" in receipt.reason
    assert "cleanup" in result.stderr
    assert receipt.session_ids == ["source"]
