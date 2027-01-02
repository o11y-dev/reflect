import json

import pytest

from reflect.context import ReflectContextService
from reflect.improvements.models import SkillLifecycleState
from reflect.improvements.service import ImprovementService
from reflect.inspection import PatternType, SkillAvailability
from reflect.store.ingest import ingest_local_spans_file
from reflect.store.migrate import migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.sqlite import connect_sqlite
from reflect.task_runs import TaskRunReconciler


def _stage_skill(
    conn,
    *,
    name: str,
    description: str,
    session_ids: list[str] | None = None,
) -> str:
    return ImprovementService(conn).stage_extracted_skills(
        [
            {
                "name": name,
                "description": description,
                "content": f"# {name}\n\n1. Follow the evidence.\n2. Verify the result.",
                "behavior_type": "verification",
            }
        ],
        session_ids=session_ids or [],
        source_agent="codex",
    )[0]


@pytest.mark.parametrize(("query", "expected_terms"), [
    ("pydantic preserve whitespace literal instructions envelope validation JSON roundtrip", {"preserve", "literal", "whitespace"}),
    ("pydantic instruction envelope preserve whitespace JSON roundtrip content hash", {"preserve", "whitespace"}),
])
def test_partial_term_skill_search_retrieves_unassessed_metadata_without_changing_strict_filters(tmp_path, query, expected_terms):
    from reflect.inspection import SkillMatchMode

    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _stage_skill(conn, name="literal-fields", description="Preserve literal field whitespace")
        _stage_skill(conn, name="other-review", description="Review deployment permissions")
        context = ReflectContextService(conn)
        before = conn.total_changes
        strict = context.skills_search(query=query)
        partial = context.skills_search(query=query, match_mode=SkillMatchMode.ANY_TERMS)
        assert conn.total_changes == before
        assert strict.count == 0
        assert [skill.slug for skill in partial.skills] == ["literal-fields"]
        assert partial.match_mode == "any_terms"
        assert partial.applicability_state == "unassessed"
        assert set(partial.matched_query_terms[partial.skills[0].id]) == expected_terms
        assert "content_markdown" not in partial.model_dump_json()
    finally:
        conn.close()


def test_partial_term_search_keeps_lifecycle_installation_and_agent_filters(tmp_path):
    from reflect.inspection import SkillMatchMode

    conn = connect_sqlite(tmp_path / "reflect.db")
    root = tmp_path / "project"
    (root / ".git").mkdir(parents=True)
    try:
        candidate = _stage_skill(conn, name="review-whitespace", description="Preserve literal whitespace")
        _stage_skill(conn, name="pending-whitespace", description="Preserve literal whitespace")
        improvements = ImprovementService(conn)
        improvements.workflows.apply(candidate, project_root=root)
        improvements.skills.sync_workflow_candidates()
        context = ReflectContextService(conn)
        answer = context.skills_search(query="literal whitespace for a new target", match_mode=SkillMatchMode.ANY_TERMS,
                                       lifecycle=SkillLifecycleState.ACTIVE, availability=SkillAvailability.INSTALLED,
                                       source_agent="codex")
        assert [skill.slug for skill in answer.skills] == ["review-whitespace"]
        assert context.skills_search(query="whitespace", match_mode=SkillMatchMode.ANY_TERMS,
                                     source_agent="another-client").count == 0
        assert context.skills_search(query="???", match_mode=SkillMatchMode.ANY_TERMS).count == 0
    finally:
        conn.close()


def test_partial_search_ranks_distinct_word_matches_and_bounds_explanations(tmp_path):
    from reflect.inspection import SkillMatchMode

    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _stage_skill(conn, name="a-one-term", description="Preserve literal fields")
        _stage_skill(conn, name="z-two-terms", description="Preserve literal whitespace")
        answer = ReflectContextService(conn).skills_search(
            query="whitespace literal literal unrelated", match_mode=SkillMatchMode.ANY_TERMS, limit=1,
        )
        assert [skill.slug for skill in answer.skills] == ["z-two-terms"]
        assert answer.count == 2
        assert answer.truncated is True
        assert answer.matched_query_terms == {answer.skills[0].id: ["whitespace", "literal"]}
    finally:
        conn.close()


def test_agent_skill_search_filters_existing_registry_without_refreshing(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    project_root = tmp_path / "project"
    (project_root / ".git").mkdir(parents=True)
    try:
        improvements = ImprovementService(conn)
        now = "2026-07-24T10:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('agent-1', 'codex', ?, ?)",
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, title, created_at, updated_at)
            VALUES ('source-session', 'agent-1', ?, 'completed', 'Release source', ?, ?)
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO execution_units(
              id, session_id, source, source_confidence, agent_id, started_at,
              status, eligible, boundary_json, created_at, updated_at
            ) VALUES ('source-unit', 'source-session', 'session_fallback', 0.5,
                      'agent-1', ?, 'completed', 1, '{}', ?, ?)
            """,
            (now, now, now),
        )
        release_id = _stage_skill(
            conn,
            name="safe-release",
            description="Publish a release with a focused validation gate.",
            session_ids=["source-session"],
        )
        _stage_skill(
            conn,
            name="dependency-review",
            description="Review dependency updates before merging.",
        )
        improvements.workflows.apply(release_id, project_root=project_root)
        improvements.skills.sync_workflow_candidates()
        release_skill = improvements.skills.show("safe-release")
        release_version_id = release_skill.skill.current_version_id
        conn.execute(
            """
            INSERT INTO skill_measurements(
              id, skill_id, skill_version_id, metric_name, before_value,
              after_value, verdict, measured_at, details_json,
              created_at, updated_at
            ) VALUES ('measurement-1', ?, ?, 'verification_pass_rate',
                      0.5, 1.0, 'improved', ?, '{}', ?, ?)
            """,
            (release_skill.skill.id, release_version_id, now, now, now),
        )
        conn.commit()

        service = ReflectContextService(conn)
        answer = service.skills_search(
            query="release",
            lifecycle=SkillLifecycleState.ACTIVE,
            availability=SkillAvailability.INSTALLED,
            source_agent="codex",
            minimum_evidence=1,
        )

        assert answer.count == 1
        assert answer.truncated is False
        assert answer.skills[0].slug == "safe-release"
        assert answer.skills[0].installation_count == 1
        assert answer.skills[0].evidence_count >= 1
        explanation = service.explain(release_version_id)
        assert explanation["kind"] == "skill_version"
        # A manual draft does not inherit checked support from an entire session.
        assert explanation["entity"]["source_execution_units"] == []
        assert explanation["entity"]["measurements"][0]["id"] == "measurement-1"
    finally:
        conn.close()


def test_context_impact_lists_and_explains_persisted_measurements(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    project_root = tmp_path / "project"
    (project_root / ".git").mkdir(parents=True)
    try:
        improvements = ImprovementService(conn)
        now = "2026-07-24T10:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('agent-1', 'codex', ?, ?)",
            (now, now),
        )
        conn.executemany(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, status, title, created_at, updated_at
            ) VALUES (?, 'agent-1', ?, 'completed', ?, ?, ?)
            """,
            [
                ("before-session", now, "Before", now, now),
                ("after-session", now, "After", now, now),
            ],
        )
        conn.executemany(
            """
            INSERT INTO execution_units(
              id, session_id, source, source_confidence, agent_id, started_at,
              status, eligible, boundary_json, created_at, updated_at
            ) VALUES (?, ?, 'prompt_boundary', 1.0, 'agent-1', ?,
                      'completed', 1, '{}', ?, ?)
            """,
            [
                ("before-unit", "before-session", now, now, now),
                ("after-unit", "after-session", now, now, now),
            ],
        )
        workflow_id = _stage_skill(
            conn,
            name="verify-release",
            description="Verify a release before reporting completion.",
        )
        improvements.workflows.apply(workflow_id, project_root=project_root)
        intervention_id = str(
            conn.execute(
                """
                SELECT i.id
                FROM interventions i
                JOIN workflow_versions wv ON wv.id = i.workflow_version_id
                WHERE wv.candidate_id = ?
                """,
                (workflow_id,),
            ).fetchone()[0]
        )
        conn.execute(
            """
            INSERT INTO measurements(
              id, intervention_id, metric_name, cohort_json, before_value,
              after_value, before_count, after_count, delta, verdict,
              confounders_json, measured_at, created_at, updated_at
            ) VALUES (
              'impact-1', ?, 'unverified_change_sessions', ?, 1.0,
              0.0, 1, 1, -1.0, 'improved', '[]', ?, ?, ?
            )
            """,
            (
                intervention_id,
                json.dumps(
                    {
                        "before_execution_unit_ids": ["before-unit"],
                        "after_execution_unit_ids": ["after-unit"],
                        "unit": "execution_units",
                        "measurement_state": "measured",
                    }
                ),
                now,
                now,
                now,
            ),
        )
        conn.commit()

        service = ReflectContextService(conn)
        listed = service.impact(workflow_id=workflow_id)
        explained = service.impact(impact_id="impact-1")
        missing = service.impact(impact_id="missing")

        assert listed["provenance"] == "reflect_measurement_ledger"
        assert listed["count"] == 1
        assert listed["impact_checks"][0]["id"] == "impact-1"
        assert explained["found"] is True
        # This historical fixture has no archetype evidence for either unit.
        assert explained["impact_check"]["verdict"] == "insufficient_data"
        assert explained["impact_check"]["recorded_result"]["verdict"] == "improved"
        assert explained["impact_check"]["delta"] is None
        assert explained["comparison"]["snapshot_exact"] is False
        assert explained["comparison"]["invalid_members"]["before-unit"] == [
            "Archetype is missing or mixed."
        ]
        assert explained["comparison"]["before_execution_units"][0]["session_id"] == (
            "before-session"
        )
        assert explained["comparison"]["after_execution_units"][0]["session_id"] == (
            "after-session"
        )
        assert missing == {
            "found": False,
            "reason": "impact_not_found",
            "impact_id": "missing",
            "provenance": "reflect_measurement_ledger",
        }
        # A preserved policy revision remains inspectable beyond the recent
        # list cap; exact lookup must not validate 500 unrelated measurements.
        conn.execute("""WITH RECURSIVE n(value) AS (SELECT 1 UNION ALL SELECT value+1 FROM n WHERE value<501)
            INSERT INTO measurements(id,intervention_id,metric_name,cohort_json,before_count,after_count,
                verdict,confounders_json,measured_at,created_at,updated_at)
            SELECT 'newer-'||value,intervention_id,metric_name,'{}',0,0,'insufficient_data','[]',
                strftime('%Y-%m-%dT%H:%M:%SZ','2026-11-01','+'||value||' seconds'),created_at,updated_at
                FROM measurements,n WHERE id='impact-1'""")
        assert service.impact(impact_id="impact-1")["impact_check"]["id"] == "impact-1"
        from reflect.store.sqlite import mark_snapshot

        mark_snapshot(conn, ready=False)
        retained = service.impact(impact_id="impact-1")
        assert retained["analysis_pending"] is True
        assert retained["evidence_state"] == "recorded"
        assert [item["execution_unit_id"] for item in retained["comparison"]["before_execution_units"]] == ["before-unit"]
        assert retained["comparison"]["before_execution_units"][0]["snapshot_missing"] is True
        assert retained["comparison"]["missing_snapshot_execution_unit_ids"] == ["before-unit", "after-unit"]
    finally:
        conn.close()


def test_agent_pattern_inspection_and_explain_cover_workflows_and_loops(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        workflow_id = _stage_skill(
            conn,
            name="release-recovery",
            description="Recover a release after a failed validation.",
        )
        now = "2026-07-24T12:00:00+00:00"
        loop_id = "loop_release_retry"
        conn.execute(
            """
            INSERT INTO loop_patterns(
              id, fingerprint, kind, title, summary, scope_type, scope_id,
              occurrence_count, affected_session_count, state_change_count,
              rule_score, status, evidence_json, first_seen_at, last_seen_at,
              created_at, updated_at
            ) VALUES (?, 'release-retry', 'stalled', 'Release retry loop',
                      'Repeated release validation without a state change.',
                      'user', 'local', 3, 1, 0, 0.9, 'detected', '{}',
                      ?, ?, ?, ?)
            """,
            (loop_id, now, now, now, now),
        )
        conn.commit()

        service = ReflectContextService(conn)
        answer = service.patterns(
            pattern_type=PatternType.ALL,
            query="release",
        )

        assert answer.workflow_count == 1
        assert answer.loop_count == 1
        assert answer.workflows[0].id == workflow_id
        assert answer.loops[0].id == loop_id
        explanation = service.explain(loop_id)
        assert explanation["kind"] == "loop"
        assert explanation["entity"]["loop"]["id"] == loop_id
    finally:
        conn.close()


def test_completed_task_is_reconciled_when_runtime_session_is_ingested(
    tmp_path,
    monkeypatch,
):
    conn = connect_sqlite(tmp_path / "reflect.db")
    spans_path = tmp_path / "late-session.jsonl"
    try:
        candidate_id = _stage_skill(
            conn,
            name="safe-release",
            description="Publish a release with validation.",
        )
        improvements = ImprovementService(conn)
        improvements.workflows.apply(candidate_id, project_root=tmp_path)
        improvements.skills.sync_workflow_candidates([candidate_id])
        monkeypatch.setenv("REFLECT_SESSION_ID", "late-session")

        service = ReflectContextService(conn)
        started = service.begin_task(
            "Publish the safe release with validation", path=tmp_path,
            skill_version_id=improvements.skills.skill_for_candidate(candidate_id).current_version_id,
        )
        assert len(started.selected_skills) == 1
        completed = service.complete_task(
            started.task_run_id,
            outcome="success",
            verification_passed=True,
            summary_redacted="Release validation passed.",
        )
        before = service.task_status(started.task_run_id)

        assert completed.linked_to_session is False
        assert before.link_state == "pending_ingestion"
        assert before.session_outcome_recorded is False

        span = {
            "name": "UserPromptSubmit",
            "traceId": "trace-late-session",
            "spanId": "span-late-session",
            "parentSpanId": "",
            "start_time_ns": 100,
            "end_time_ns": 200,
            "attributes": {
                "gen_ai.client.name": "codex",
                "gen_ai.client.session_id": "late-session",
                "gen_ai.client.prompt.text": "Publish the safe release.",
            },
        }
        spans_path.write_text(json.dumps(span) + "\n", encoding="utf-8")
        ingest_local_spans_file(conn, file_path=spans_path)
        assert normalize_pending_raw_events(conn) == {
            "processed": 1,
            "failed": 0,
            "skipped": 0,
        }

        after = service.task_status(started.task_run_id)
        assert after.link_state == "linked"
        assert after.session_outcome_recorded is True
        assert after.skill_usage_recorded_count == 1
        assert conn.execute(
            """
            SELECT outcome FROM session_outcomes
            WHERE session_id = 'late-session' AND source = 'agent_completion'
            """
        ).fetchone()[0] == "success"
        assert conn.execute(
            "SELECT COUNT(*) FROM skill_usage WHERE session_id = 'late-session'"
        ).fetchone()[0] == 1

        repeated = TaskRunReconciler(conn).reconcile(session_ids={"late-session"})
        assert repeated.linked == 0
        assert repeated.unchanged == 1
        explanation = service.explain(started.task_run_id)
        assert explanation["kind"] == "task_run"
        assert explanation["entity"]["link_state"] == "linked"
    finally:
        conn.close()


def test_reconciliation_is_atomic_when_selected_skill_evidence_is_stale(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        now = "2026-07-24T12:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('agent-1', 'codex', ?, ?)",
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('stale-session', 'agent-1', ?, 'completed', ?, ?)
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO mcp_task_runs(
              id, runtime_session_id, workspace_path, question_hash,
              selected_skills_json, status, outcome, started_at, completed_at,
              created_at, updated_at
            ) VALUES ('mcp_task_stale', 'stale-session', '/workspace/repo', 'hash',
                      '[{"skill_id":"missing","version_id":"missing","slug":"missing"}]',
                      'completed', 'success', ?, ?, ?, ?)
            """,
            (now, now, now, now),
        )
        conn.commit()

        result = TaskRunReconciler(conn).reconcile(session_ids={"stale-session"})

        assert result.failed == 1
        assert result.linked == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM session_outcomes WHERE session_id = 'stale-session'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT session_linked_at FROM mcp_task_runs WHERE id = 'mcp_task_stale'"
        ).fetchone()[0] is None
    finally:
        conn.close()
