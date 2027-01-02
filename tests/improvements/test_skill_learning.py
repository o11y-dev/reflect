"""Completion receipts retain evidence without self-approval or model work."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from reflect.improvements.skill_learning import SkillLearningService
from reflect.task_inbox import TaskEventInbox
from reflect.task_runs import MCPSelectedSkillRef, MCPTaskRunService, TaskStart
from tests.improvements.test_skill_drafting_evidence import _draft
from tests.improvements.test_skill_drafting_evidence import evidence_service as evidence_service


def _task(conn, *, session="s0", unit="u0", selected=()):
    task = TaskStart.capture(
        question="Private task text is not a learning instruction.",
        workspace_path=Path("/repo"),
        task_file_path=None,
        workflow_id=None,
        selected_skills=list(selected),
        selected_memories=[],
        runtime_session_id=session,
        runtime_agent="codex",
    )
    service = MCPTaskRunService(conn)
    service.apply_start(task, commit=False)
    conn.execute(
        "UPDATE mcp_task_runs SET execution_unit_id=? WHERE id=?", (unit, task.task_run_id)
    )
    service.complete(task.task_run_id, outcome="success", verification_passed=True, commit=False)
    return task.task_run_id


def test_record_checked_procedure_defers_authoring_without_staging(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn)
    before = conn.execute("SELECT COUNT(*) FROM workflow_candidates").fetchone()[0]
    with patch(
        "reflect.evaluation.discovery.DiscoveryInvocation.run",
        side_effect=AssertionError("No author allowed"),
    ):
        result = SkillLearningService(conn).record(task_id)
    assert result.authoring_required and not result.authoring_started
    assert result.decisions[0].action == "abstain"
    assert result.decisions[0].reason == "proposal_authoring_not_requested"
    assert result.independent_acceptance == "unknown"
    assert result.instruction_authority == "none"
    assert conn.execute("SELECT COUNT(*) FROM workflow_candidates").fetchone()[0] == before
    assert MCPTaskRunService(conn).status(task_id).learning_assessment_id == result.assessment_id


def test_exact_checked_base_reuse_keeps_selection_and_use_distinct(evidence_service):
    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    skill = service.skills.skill_for_candidate(cid)
    version = service.skills.show(skill.id).versions[0]
    task_id = _task(
        conn,
        selected=[
            MCPSelectedSkillRef(
                skill_id=skill.id,
                version_id=version.id,
                slug=skill.slug,
                applicability_basis="caller_selected",
            )
        ],
    )
    learning = SkillLearningService(conn)
    result = learning.record(task_id)
    assert (
        result.decisions[0].action == "reuse" and result.decisions[0].base.version_id == version.id
    )
    conn.commit()
    conn.execute("PRAGMA query_only=ON")
    before = conn.total_changes
    detail = learning.inspect(task_id)
    assert detail["evidence_state"] == "current"
    edges = detail["graph"]["edges"]
    assert any(
        edge["kind"] == "selected_by_caller" and edge["evidence_class"] == "recorded_selection"
        for edge in edges
    )
    assert any(edge["kind"] == "assesses_base_version" for edge in edges)
    assert not any(edge["kind"] == "used_skill" for edge in edges)
    assert any(
        node["kind"] == "Check" and node["data"]["exit_code"] == 0
        for node in detail["graph"]["nodes"]
    )
    serialized = json.dumps(detail)
    assert _draft()["content"] not in serialized and "Private task text" not in serialized
    assert conn.total_changes == before


def test_completion_claim_without_captured_checks_records_abstention(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn, unit=None)
    result = SkillLearningService(conn).record(task_id)
    assert result.decisions[0].reason == "captured_execution_unavailable"
    assert result.independent_acceptance == "unknown"
    assert not result.authoring_required


def test_legacy_offer_without_selection_basis_does_not_become_caller_selection(evidence_service):
    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    skill = service.skills.skill_for_candidate(cid)
    version = service.skills.show(skill.id).versions[0].id
    task_id = _task(
        conn, selected=[MCPSelectedSkillRef(skill_id=skill.id, version_id=version, slug=skill.slug)]
    )
    detail = SkillLearningService(conn).inspect(task_id)
    edges = detail["graph"]["edges"]
    assert any(
        edge["kind"] == "recorded_version_offer"
        and edge["evidence_class"] == "selection_provenance_unknown"
        for edge in edges
    )
    assert not any(edge["kind"] == "selected_by_caller" for edge in edges)


def test_selection_excerpt_limit_is_explicit(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn, unit=None)
    refs = [
        {"skill_id": f"skill-{i}", "version_id": f"version-{i}", "slug": "historical"}
        for i in range(21)
    ]
    conn.execute(
        "UPDATE mcp_task_runs SET selected_skills_json=? WHERE id=?", (json.dumps(refs), task_id)
    )
    result = SkillLearningService(conn).record(task_id)
    assert result.references_truncated
    assert len([item for item in result.references if item.kind == "SkillVersion"]) == 20
    assert all(item.relationship != "selected_by_caller" for item in result.references)


def test_conflicting_completion_and_observed_check_abstain(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn, session="s3", unit="u3")
    result = SkillLearningService(conn).record(task_id)
    assert result.reported_verification is True and result.verification_state == "failed"
    assert result.decisions[0].reason == "reported_and_observed_checks_conflict"


def test_receipts_are_idempotent_historical_and_read_only_when_stale(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn)
    learning = SkillLearningService(conn)
    first = learning.record(task_id)
    before = conn.total_changes
    assert learning.record(task_id).assessment_id == first.assessment_id
    assert conn.total_changes == before
    conn.execute("UPDATE execution_units SET eligible=0 WHERE id='u0'")
    assert learning.inspect(first.assessment_id)["evidence_state"] == "stale"
    second = learning.record(task_id)
    assert second.assessment_id != first.assessment_id
    assert second.decisions[0].reason == "current_passing_checks_unavailable"
    assert learning.inspect(first.assessment_id)["evidence_state"] == "stale"
    assert learning.latest_id(task_id) == second.assessment_id
    conn.execute("UPDATE execution_units SET eligible=1 WHERE id='u0'")
    assert learning.record(task_id).assessment_id == first.assessment_id
    assert learning.latest_id(task_id) == first.assessment_id
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM improvement_events WHERE event_type='skill_completion_assessed'"
        ).fetchone()[0]
        == 2
    )


def test_pending_capture_cannot_be_counted_as_verified(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn)
    from reflect.store.pending_refresh import PendingRefreshState

    PendingRefreshState(conn).mark({"s0"}, phases=("improvements",))
    result = SkillLearningService(conn).record(task_id)
    assert result.verification_state == "pending"
    assert result.decisions[0].reason == "execution_evidence_pending"


def test_inbox_projects_assessment_automatically_and_rolls_it_back_with_receipt(
    evidence_service, tmp_path
):
    _, conn, _ = evidence_service
    db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    task = TaskStart.capture(
        question="Private",
        workspace_path=tmp_path,
        task_file_path=None,
        workflow_id=None,
        selected_skills=[],
        selected_memories=[],
    )
    inbox = TaskEventInbox(db)
    inbox.start(task)
    inbox.accept(task.task_run_id, "complete", {"outcome": "success", "verification_passed": True})
    original = inbox._apply

    def interrupted(db_conn, task_id, event):
        original(db_conn, task_id, event)
        if event["kind"] == "complete":
            raise RuntimeError("interrupted before receipt")

    with patch.object(inbox, "_apply", side_effect=interrupted):
        inbox.drain(conn=conn)
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM improvement_events WHERE event_type='skill_completion_assessed'"
        ).fetchone()[0]
        == 0
    )
    inbox.drain(conn=conn)
    result = SkillLearningService(conn).inspect(task.task_run_id)
    assert result["decisions"][0]["action"] == "abstain"
    assert not result["authoring_started"]
    before = conn.total_changes
    inbox.drain(conn=conn)
    assert conn.total_changes == before


def test_late_capture_advances_receipt_and_records_assessment_time(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn, unit=None)
    learning = SkillLearningService(conn)
    first = learning.record(task_id)
    conn.execute("UPDATE mcp_task_runs SET execution_unit_id=? WHERE id=?", ("u0", task_id))
    refreshed = learning.refresh({"s0"})
    assert refreshed == {"assessed": 1, "truncated": 0}
    result = learning.inspect(task_id)
    assert result["assessment_id"] != first.assessment_id
    assert result["authoring_required"] and result["verification_state"] == "passed"
    assert result["decisions"][0]["checked_execution_count"] == 3
    assert result["inspection_seconds"] >= 0
    assert result["evidence_state"] == "current"


@pytest.mark.parametrize("checks", ["malformed", [None], [{"exit_code": 0}] * 301])
def test_malformed_or_unbounded_checks_abstain(evidence_service, checks):
    _, conn, _ = evidence_service
    task_id = _task(conn)
    boundary = json.loads(
        conn.execute("SELECT boundary_json FROM execution_units WHERE id='u0'").fetchone()[0]
    )
    boundary["assessment"]["checks"] = checks
    conn.execute(
        "UPDATE execution_units SET boundary_json=? WHERE id='u0'", (json.dumps(boundary),)
    )
    result = SkillLearningService(conn).record(task_id)
    assert result.decisions[0].reason == "current_passing_checks_unavailable"
    assert result.independent_acceptance == "unknown"
    assert not any(item.kind == "Check" for item in result.references)


def test_forged_receipt_cannot_override_current_canonical_provenance(evidence_service):
    _, conn, _ = evidence_service
    task_id = _task(conn)
    learning = SkillLearningService(conn)
    result = learning.record(task_id)
    raw = result.model_dump(mode="json")
    raw["decisions"][0]["action"] = "reuse"
    raw["decisions"][0]["requires_review"] = False
    conn.execute(
        "UPDATE improvement_events SET details_json=? WHERE id=?",
        (json.dumps(raw), result.assessment_id),
    )
    before = conn.total_changes
    with pytest.raises(ValueError, match="canonical source"):
        learning.inspect(result.assessment_id)
    assert conn.total_changes == before


def test_task_and_assessment_explanation_share_read_only_result(evidence_service):
    from reflect.context import ReflectContextService

    _, conn, _ = evidence_service
    task_id = _task(conn)
    result = SkillLearningService(conn).record(task_id)
    service = ReflectContextService(conn)
    before = conn.total_changes
    task = service.explain(task_id)["entity"]["learning"]
    event = service.explain(result.assessment_id)["entity"]
    assert task == event
    assert task["instruction_authority"] == "none" and task["independent_acceptance"] == "unknown"
    assert conn.total_changes == before


def test_graph_preserves_exact_observed_version_without_claiming_adherence(evidence_service):
    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    skill = service.skills.skill_for_candidate(cid)
    version = service.skills.show(skill.id).versions[0].id
    task_id = _task(conn)
    conn.execute(
        """INSERT INTO skill_usage(id,skill_id,skill_version_id,execution_unit_id,
        session_id,source_kind,source_id,state,observed_at,evidence_json,created_at,updated_at)
            VALUES ('observed',?,?,'u0','s0','tool_call','tool-u0-0','observed','2026-11-09T10:00:00Z','{}','2026-11-09T10:00:00Z','2026-11-09T10:00:00Z')""",
        (skill.id, version),
    )
    learning = SkillLearningService(conn)
    result = learning.record(task_id)
    detail = learning.inspect(result.assessment_id)
    assert any(
        edge["kind"] == "references_version"
        and edge["target"] == f"SkillVersion:{version}"
        and edge["evidence_class"] == "observed"
        for edge in detail["graph"]["edges"]
    )
    assert len(detail["graph"]["nodes"]) <= 64
    node_ids = {node["id"] for node in detail["graph"]["nodes"]}
    assert all(
        edge["source"] in node_ids and edge["target"] in node_ids
        for edge in detail["graph"]["edges"]
    )
    assert not any(edge["kind"] == "followed_skill" for edge in detail["graph"]["edges"])


@pytest.mark.parametrize(
    "question", ["Test worker behavior.", "Implement worker change and run pytest tests."]
)
def test_scripted_otlp_distinguishes_weak_and_disambiguated_checked_groups(
    tmp_path, monkeypatch, question
):
    from contextlib import closing
    from datetime import UTC, datetime

    from reflect.preparation_pipeline import prepare_sql_report_db
    from reflect.store.sqlite import connect_sqlite
    from tests.test_refresh_projection_boundaries import _event

    monkeypatch.setenv("REFLECT_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("reflect.pricing._fetch_json_url", lambda *args, **kwargs: {})
    project = tmp_path / "repo"
    project.mkdir()
    (project / ".git").mkdir()
    worker = project / "worker.py"
    worker.write_text("def worker():\n    return 1\n")
    traces = tmp_path / "traces.jsonl"
    traces.write_text("")
    db = tmp_path / "reflect.db"
    prepare_sql_report_db(
        db, otlp_traces=traces, include_native_sessions=False, spans_dir=tmp_path / "no-spans"
    )
    receipts = []
    with patch(
        "reflect.evaluation.discovery.DiscoveryInvocation.run",
        side_effect=AssertionError("No model allowed"),
    ):
        for index in range(3):
            session = f"scripted-{index}"
            span = 10 * index + 1
            task = TaskStart.capture(
                question=question,
                workspace_path=project,
                task_file_path=None,
                workflow_id=None,
                selected_skills=[],
                selected_memories=[],
                runtime_session_id=session,
                runtime_agent="claude",
            )
            task = task.model_copy(
                update={
                    "started_at": datetime.fromtimestamp(1780000000 + span - 1, UTC).isoformat()
                }
            )
            inbox = TaskEventInbox(db)
            inbox.start(task)
            inbox.accept(
                task.task_run_id, "complete", {"outcome": "success", "verification_passed": True}
            )
            inbox.drain()
            with closing(connect_sqlite(db)) as conn:
                early = SkillLearningService(conn).inspect(task.task_run_id)
                assert early["decisions"][0]["reason"] == "captured_execution_unavailable"
            events = [("UserPromptSubmit", {"gen_ai.client.prompt.text": question})]
            for tool in ("Read", "Edit", "Bash"):
                arguments = (
                    {"command": "pytest tests"} if tool == "Bash" else {"file_path": str(worker)}
                )
                events.append(
                    (
                        "PostToolUse",
                        {
                            "gen_ai.client.tool_name": tool,
                            "gen_ai.client.tool.input": json.dumps(arguments),
                            "gen_ai.client.tool.output": json.dumps({"exit_code": 0}),
                            "process.exit.code": "0",
                            "gen_ai.client.file_path": str(worker) if tool != "Bash" else "",
                        },
                    )
                )
            events.append(("Stop", {}))
            with traces.open("a") as stream:
                for offset, (name, attrs) in enumerate(events):
                    event = _event(
                        name,
                        span + offset,
                        {
                            **attrs,
                            "gen_ai.client.session_id": session,
                            "gen_ai.client.cwd": str(project),
                        },
                    )
                    if name == "Stop":
                        event["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].append(
                            {"key": "reflect.turn.terminal", "value": {"boolValue": True}}
                        )
                    stream.write(json.dumps(event) + "\n")
            refreshed = prepare_sql_report_db(
                db,
                otlp_traces=traces,
                include_native_sessions=False,
                spans_dir=tmp_path / "no-spans",
            )
            with closing(connect_sqlite(db)) as conn:
                latest = SkillLearningService(conn).inspect(task.task_run_id)
                assert latest["assessment_id"] != early["assessment_id"], latest
                assert latest["verification_state"] == "passed", latest
                assert latest["independent_acceptance"] == "unknown"
                assert latest["authoring_started"] is False
                receipts.append(latest)
    # One keyword still falls below the unchanged score gate. The implementation
    # request disambiguates subordinate validation, but the existing pending
    # rule proposal still lacks a validated maintenance base. Keep abstention.
    disambiguated = question.startswith('Implement')
    assert not receipts[-1]['authoring_required']
    reason = ('base_evidence_unavailable' if disambiguated
              else 'task_not_in_bounded_checked_procedure')
    assert receipts[-1]['decisions'][0]['reason'] == reason
    assert receipts[-1]['decisions'][0]['action'] == 'abstain'
    if disambiguated:
        assert receipts[-1]['decisions'][0]['checked_execution_count'] == 3
        assert not receipts[0]['authoring_required'] and not receipts[1]['authoring_required']
        from reflect.improvements.procedures import ProcedureEvidenceRepository
        with closing(connect_sqlite(db)) as conn:
            group = ProcedureEvidenceRepository(conn).bundle()['procedures'][0]
            assert group['task_archetype_id'] == 'implementation' and group['intent_complete']
            assert group['candidate_ready'] and len(group['checked_independent_sessions']) == 3
        # An acknowledged v2 store upgrades without new telemetry. The same
        # captured steps/checks are regrouped; earlier receipts remain intact.
        with closing(connect_sqlite(db)) as conn:
            old_steps = [tuple(row) for row in conn.execute('SELECT * FROM steps ORDER BY id')]
            old_receipt = receipts[-1]['assessment_id']
            conn.execute("""UPDATE execution_unit_archetypes SET task_archetype_id='testing',
                features_json=json_set(features_json,'$.rule_version',2,'$.task_intent.rule_version',2)""")
            assert SkillLearningService(conn).inspect(old_receipt)['evidence_state'] == 'stale'
            conn.execute('DELETE FROM schema_migrations WHERE version=72')
            conn.commit()
        with patch('reflect.evaluation.discovery.DiscoveryInvocation.run', side_effect=AssertionError('No model allowed')):
            with (
                patch('reflect.improvements.service.ImprovementService._refresh_findings',
                      side_effect=RuntimeError('Interrupted after regrouping')),
                pytest.raises(RuntimeError, match='Interrupted after regrouping'),
            ):
                prepare_sql_report_db(db, otlp_traces=traces, include_native_sessions=False,
                                      spans_dir=tmp_path / 'no-spans')
            with closing(connect_sqlite(db)) as conn:
                assert conn.execute("SELECT value FROM store_metadata WHERE key='assessed_contract_inputs_v1'").fetchone() is None
                assert {row[0] for row in conn.execute('SELECT task_archetype_id FROM execution_unit_archetypes')} == {'implementation'}
            upgraded = prepare_sql_report_db(db, otlp_traces=traces, include_native_sessions=False,
                                            spans_dir=tmp_path / 'no-spans')
        assert upgraded['improvements']['classified_execution_units'] >= 3
        with closing(connect_sqlite(db)) as conn:
            assert [tuple(row) for row in conn.execute('SELECT * FROM steps ORDER BY id')] == old_steps
            detail = SkillLearningService(conn).inspect(task.task_run_id)
            assert detail['verification_state'] == 'passed' and not detail['authoring_started']
            assert detail['decisions'][0]['action'] == 'abstain'
            grouping = next(ref['data']['task_grouping'] for ref in detail['references'] if ref['relationship'] == 'linked_execution')
            assert grouping['task_archetype_id'] == 'implementation'
            assert grouping['task_intent']['family'] == 'implementation'
            assert grouping['rule_version'] == 3
            assert conn.execute("SELECT value FROM store_metadata WHERE key='assessed_contract_inputs_v1'").fetchone()
            assert conn.execute("SELECT 1 FROM improvement_events WHERE id=?", (old_receipt,)).fetchone()
    assert refreshed["improvements"]["skill_completion_assessments"] >= 1
