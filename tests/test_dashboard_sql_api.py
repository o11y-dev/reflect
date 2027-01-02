from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reflect.backend_client import API_VERSION
from reflect.dashboard_query_common import session_card_from_row
from reflect.dashboard_server import build_dashboard_app
from reflect.improvements.models import (
    EvidenceRef,
    ObservationDraft,
    RuleDefinition,
    Severity,
    WorkflowProposal,
)
from reflect.improvements.repository import ImprovementRepository
from reflect.improvements.skills import SkillRegistryService
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


def _job_client(db_path, *, refresh=True):
    from reflect.backend_api import install_backend
    from reflect.backend_runtime import BackendJobRunner
    runner = BackendJobRunner(db_path, refresh_arguments={'otlp_traces': None, 'include_native_sessions': False} if refresh else None)
    runner.jobs.initialize()
    app = build_dashboard_app(docs_dir=db_path.parent, db_path=db_path)
    install_backend(app, runner, token='fixture', port=8765)
    client = TestClient(app, base_url='http://127.0.0.1:8765', headers={'Authorization': 'Bearer fixture', 'X-Reflect-API-Version':str(API_VERSION)})
    return client, runner


def _publish_report(db_path):
    from contextlib import closing

    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot
    with closing(connect_sqlite(db_path)) as conn:
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db_path, reserve_bytes=0).publish(evidence_revision="fixture")


def test_session_cards_explain_why_cost_is_unavailable():
    base = {"session_id": "session", "status": "completed"}

    no_tokens = session_card_from_row(base)
    no_model = session_card_from_row({**base, "input_tokens": 100})
    no_price = session_card_from_row(
        {**base, "input_tokens": 100, "primary_model": "claude-sonnet"}
    )
    measured_zero = session_card_from_row(
        {**base, "token_provenance": "local_telemetry"}
    )

    assert no_tokens["cost_status"] == "tokens_unavailable"
    assert no_model["cost_status"] == "model_unavailable"
    assert no_price["cost_status"] == "pricing_unavailable"
    assert measured_zero["cost_status"] == "zero_usage"
    assert "claude-sonnet" in no_price["cost_unavailable_reason"]


def test_session_cards_exclude_unavailable_quality_dimensions():
    card = session_card_from_row(
        {
            "session_id": "session",
            "status": "error",
            "tool_call_count": 57,
            "failure_count": 1,
            "duration_ms": 1_598_019,
            "token_provenance": "unavailable",
        }
    )
    by_name = {item["name"]: item for item in card["quality_breakdown"]}

    assert card["quality_available"] is True
    assert card["quality_coverage_pct"] == 50.0
    assert card["quality_score"] == 46.5
    assert by_name["Efficiency"]["available"] is False
    assert by_name["Loop detection"]["available"] is False
    assert "50% evidence coverage" in card["quality_missing_reason"]


def _seed_sql_report_db(db_path):
    now = "2026-05-01T09:00:00+00:00"
    conn = connect_sqlite(db_path)
    try:
        migrate(conn)
        conn.execute(
            """
            INSERT INTO agents(id, name, kind, version, created_at, updated_at)
            VALUES ('agent-codex', 'codex', 'cli', 'test', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, ended_at, status, title, input_tokens,
              output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES (
              'sess-sql', 'agent-codex', '2026-05-01T10:00:00+00:00',
              '2026-05-01T10:02:00+00:00', 'completed', 'SQL session',
              120, 30, 0.42, ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'step-sql', 'sess-sql', 1, 'llm_call',
              '2026-05-01T10:00:00+00:00', 'completed',
              'gen_ai.client.hook.UserPromptSubmit',
              '{"gen_ai.client.prompt":"Fix the failing SQL dashboard tests with /review-skill and the `research-helper` subagent","gen_ai.client.generation_id":"gen-1"}',
              ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'response-step-sql', 'sess-sql', 2, 'llm_call',
              '2026-05-01T10:00:30+00:00', 'completed',
              'gen_ai.client.hook.Stop',
              '{"gen_ai.client.status":"completed","gen_ai.client.generation_id":"gen-1"}',
              ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, duration_ms, status,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'tool-step-sql', 'sess-sql', 3, 'tool_call',
              '2026-05-01T10:01:00+00:00', 500, 'ok',
              '{"gen_ai.client.tool.input.file_path":"/Users/test/.cursor/skills/sql-review/SKILL.md"}',
              ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, provider, request_model, response_model,
              input_tokens, output_tokens, cache_creation_input_tokens,
              cache_read_input_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES ('llm-sql', 'response-step-sql', 'sess-sql', 'openai', 'gpt-5.4', 'gpt-5.4', 120, 30, 10, 90, 0.42, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO session_rollups(
              session_id, agent, started_at, ended_at, duration_ms, prompt_count,
              tool_call_count, error_count, input_tokens, output_tokens,
              cache_read_tokens, cache_write_tokens, total_cost, updated_at
            )
            VALUES (
              'sess-sql', 'codex', '2026-05-01T10:00:00+00:00',
              '2026-05-01T10:02:00+00:00', 120000, 1, 2, 0,
              120, 30, 90, 10, 0.42, ?
            )
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO daily_rollups(
              day, agent, session_count, prompt_count, tool_call_count, error_count,
              input_tokens, output_tokens, total_cost, updated_at
            )
            VALUES ('2026-05-01', 'codex', 1, 1, 2, 0, 120, 30, 0.42, ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO tool_rollups(
              tool_name, agent, call_count, success_count, error_count, total_duration_ms, updated_at
            )
            VALUES ('exec_command', 'codex', 1, 1, 0, 500, ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO tool_rollups(
              tool_name, agent, call_count, success_count, error_count,
              total_duration_ms, updated_at
            )
            VALUES ('mcp__mcp-issue-tracker__jira_search', 'codex', 1, 1, 0, 200, ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO tool_calls(
              id, step_id, session_id, tool_name, tool_type, input_preview_redacted,
              status, duration_ms, raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'tool-sql', 'tool-step-sql', 'sess-sql', 'exec_command', 'shell',
              '{"cmd":"poetry run pytest"}', 'ok', 500,
              '{"gen_ai.client.tool.input.file_path":"/Users/test/.cursor/skills/sql-review/SKILL.md"}',
              ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, duration_ms, status,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'mcp-step-sql', 'sess-sql', 100, 'tool_call',
              '2026-05-01T10:01:30+00:00', 200, 'ok', '{}', ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO tool_calls(
              id, step_id, session_id, tool_name, tool_type,
              status, duration_ms, raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'mcp-sql', 'mcp-step-sql', 'sess-sql',
              'mcp__mcp-issue-tracker__jira_search', 'mcp',
              'ok', 200, '{}', ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO mcp_calls(
              tool_call_id, server_name, tool_name, created_at, updated_at
            )
            VALUES (
              'mcp-sql',
              'docker run --rm -i -e TRACKER_API_TOKEN=secret ghcr.io/example/mcp-issue-tracker:latest',
              'jira_search', ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO raw_events(
              id, source_id, source_type, event_type, trace_id, span_id, parent_span_id,
              session_id, observed_at, received_at, attrs_json, body_json,
              normalized_status, content_hash, created_at
            )
            VALUES (
              'raw-trace-prompt-sql', 'otel-traces.json', 'otlp_traces_json',
              'gen_ai.client.hook.UserPromptSubmit', 'trace-sql', 'span-prompt', '',
              'sess-sql', '2026-05-01T10:00:00+00:00',
              '2026-05-01T10:00:00+00:00',
              '{}', '{}',
              'ok', 'raw-trace-prompt-sql-hash', ?
            )
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO raw_events(
              id, source_id, source_type, event_type, trace_id, span_id, parent_span_id,
              session_id, observed_at, received_at, attrs_json, body_json,
              normalized_status, content_hash, created_at
            )
            VALUES (
              'raw-trace-tool-sql', 'otel-traces.json', 'otlp_traces_json',
              'tool_call', 'trace-sql', 'span-tool', 'span-prompt',
              'sess-sql', '2026-05-01T10:01:00+00:00',
              '2026-05-01T10:01:00+00:00',
              '{}', '{}',
              'ok', 'raw-trace-tool-sql-hash', ?
            )
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO raw_events(
              id, source_id, source_type, event_type, trace_id, span_id, parent_span_id,
              session_id, observed_at, received_at, attrs_json, body_json,
              normalized_status, content_hash, created_at
            )
            VALUES (
              'raw-log-sql', 'otel-logs.json', 'otlp_logs_json',
              'gen_ai.client.hook.UserPromptSubmit', '', '', '',
              'sess-sql', '2026-05-01T10:00:05+00:00',
              '2026-05-01T10:00:05+00:00',
              '{"service.name":"claude-code","gen_ai.client.name":"claude","gen_ai.client.hook.event":"UserPromptSubmit"}',
              '{"message":"User prompt submitted"}',
              'ok', 'raw-log-sql-hash', ?
            )
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO specs(id, title, status, owner, source_path, created_at, updated_at)
            VALUES ('spec-sql', 'SQL report parity', 'active', 'team', 'docs/specs/sql.md', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO requirements(
              id, spec_id, title, description, status, priority, evidence_status,
              confidence, created_at, updated_at
            )
            VALUES ('req-sql', 'spec-sql', 'Render SQL tabs', '', 'validated', 'high', 'present', 0.9, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO evidence(
              id, requirement_id, session_id, kind, summary, confidence,
              raw_json, created_at, updated_at
            )
            VALUES ('ev-sql', 'req-sql', 'sess-sql', 'test', 'SQL view test', 0.8, '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO memories(
              id, scope, type, session_id, spec_id, content_hash,
              content_preview_redacted, reported_confidence, sensitivity, source, last_seen_at,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'mem-sql', 'repo', 'convention', 'sess-sql', 'spec-sql', 'hash-sql',
              'Use SQL view models for report tabs', 0.8, 'low', 'test',
              '2026-05-01T10:01:00+00:00', '{}', ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO privacy_findings(
              id, session_id, step_id, finding_type, severity, field_name,
              action_taken, detail_redacted, created_at
            )
            VALUES ('privacy-sql', 'sess-sql', 'tool-step-sql', 'token', 'medium', 'tool.input', 'redacted', 'example token', ?)
            """,
            (now,),
        )
        from reflect.store.command_patterns import refresh_command_projection
        refresh_command_projection(conn)
        conn.commit()
    finally:
        conn.close()


def _seed_improvement_ledger(db_path):
    conn = connect_sqlite(db_path)
    try:
        migrate(conn)
        repository = ImprovementRepository(conn)
        rule = RuleDefinition(
            id="test_rule",
            version=1,
            category="verification",
            title="Test rule",
            description="Deterministic test rule",
        )
        repository.sync_rule_definitions((rule,), now="2026-05-01T11:00:00+00:00")
        observation_id = repository.upsert_observation(
            ObservationDraft(
                rule_id=rule.id,
                rule_version=rule.version,
                scope_type="user",
                scope_id="local",
                fingerprint="test-fingerprint",
                category=rule.category,
                title="Verification is missing",
                summary="One test session changed code without verification.",
                metric_name="unverified_change_sessions",
                metric_value=1,
                metric_unit="sessions",
                metric_direction="lower_is_better",
                impact_score=60,
                severity=Severity.MEDIUM,
                rule_score=0.8,
                evidence=[
                    EvidenceRef(
                        entity_type="session",
                        entity_id="sess-sql",
                        session_id="sess-sql",
                        summary_redacted="Test session evidence",
                    )
                ],
            ),
            now="2026-05-01T11:00:00+00:00",
        )
        repository.ensure_candidate(
            observation_id,
            proposal=WorkflowProposal(
                title="Workflow: Verification is missing",
                hypothesis="A reviewed verification workflow will reduce missing verification.",
                risk="low",
                content={
                    "schema_version": 1,
                    "slug": "verify-before-done",
                    "behavior_type": "verification",
                    "description": "Verify changes before completion.",
                    "steps": ["Run the focused test."],
                    "source": {"rule_id": rule.id},
                },
                target_metric="unverified_change_sessions",
                target_value=0.7,
            ),
            now="2026-05-01T11:00:00+00:00",
        )
        SkillRegistryService(conn).sync_workflow_candidates()
        conn.commit()
        return observation_id
    finally:
        conn.close()


def _add_sql_baseline_session(db_path):
    now = "2026-05-01T12:00:00+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO agents(id, name, kind, version, created_at, updated_at)
            VALUES ('agent-claude', 'claude', 'cli', 'test', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, ended_at, status, title, input_tokens,
              output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES (
              'sess-baseline', 'agent-claude', '2026-04-30T10:00:00+00:00',
              '2026-04-30T10:03:00+00:00', 'completed', 'Baseline session',
              80, 20, 0.21, ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(id, session_id, seq, type, started_at, status, summary, raw_attrs_json, created_at, updated_at)
            VALUES ('baseline-step', 'sess-baseline', 1, 'llm_call', '2026-04-30T10:00:00+00:00', 'completed', '', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, provider, request_model, response_model,
              input_tokens, output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES ('baseline-llm', 'baseline-step', 'sess-baseline', 'anthropic', 'gpt-5.4', 'gpt-5.4', 80, 20, 0.21, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO session_rollups(
              session_id, agent, started_at, ended_at, duration_ms, prompt_count,
              tool_call_count, error_count, input_tokens, output_tokens,
              cache_read_tokens, cache_write_tokens, total_cost, updated_at
            )
            VALUES (
              'sess-baseline', 'claude', '2026-04-30T10:00:00+00:00',
              '2026-04-30T10:03:00+00:00', 180000, 1, 1, 1,
              80, 20, 0, 0, 0.21, ?
            )
            """,
            (now,),
        )
        conn.commit()
    finally:
        conn.close()


def _add_sql_codex_sibling_session(db_path):
    now = "2026-05-01T12:30:00+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, ended_at, status, title, input_tokens,
              output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES (
              'sess-codex-2', 'agent-codex', '2026-05-01T11:00:00+00:00',
              '2026-05-01T11:03:00+00:00', 'completed', 'Second Codex session',
              60, 15, 0.11, ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(id, session_id, seq, type, started_at, status, summary, raw_attrs_json, created_at, updated_at)
            VALUES ('codex-2-step', 'sess-codex-2', 1, 'llm_call', '2026-05-01T11:00:00+00:00', 'completed', '', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, provider, request_model, response_model,
              input_tokens, output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES ('codex-2-llm', 'codex-2-step', 'sess-codex-2', 'openai', 'gpt-5.4', 'gpt-5.4', 60, 15, 0.11, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO session_rollups(
              session_id, agent, started_at, ended_at, duration_ms, prompt_count,
              tool_call_count, error_count, input_tokens, output_tokens,
              cache_read_tokens, cache_write_tokens, total_cost, updated_at
            )
            VALUES (
              'sess-codex-2', 'codex', '2026-05-01T11:00:00+00:00',
              '2026-05-01T11:03:00+00:00', 180000, 1, 1, 0,
              60, 15, 0, 0, 0.11, ?
            )
            """,
            (now,),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("prepared", [False, True])
def test_dashboard_api_displays_codex_title_without_persisting_it(tmp_path, monkeypatch, prepared):
    from reflect.dashboard_read_executor import DashboardReadExecutor

    home = tmp_path / "codex"
    home.mkdir()
    index = home / "session_index.jsonl"
    index.write_text(
        '{"id":"sess-sql","thread_name":"Review SQL dashboard"}\n', encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(home))
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    executor = DashboardReadExecutor() if prepared else None
    try:
        client = TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db_path, read_executor=executor))
        result = client.get("/api/data?range=all")
        if prepared and result.status_code == 503:
            # Spawn can exceed the interactive deadline on a loaded machine.
            import time

            assert result.json()["reason"] == "reading"
            assert result.json()["state"] == "preparing"
            time.sleep(int(result.headers["Retry-After"]))
            result = client.get("/api/data?range=all")
        assert result.status_code == 200
        session = next(row for row in result.json()["sessions"] if row["id"] == "sess-sql")
        assert session["native_title"] == "Review SQL dashboard"
        assert session["first_prompt"].startswith("Fix the failing SQL dashboard tests")
        assert "Review SQL dashboard" not in db_path.with_suffix(".dashboard-responses.json").read_text()

        index.write_text('{"id":"sess-sql","thread_name":"Verify saved title"}\n', encoding="utf-8")
        renamed = next(row for row in client.get("/api/data?range=all").json()["sessions"] if row["id"] == "sess-sql")
        assert renamed["native_title"] == "Verify saved title"
        identity = client.get("/api/session/sess-sql").json()["session"]
        assert identity["native_title"] == renamed["native_title"]
        assert identity["title"] == renamed["title"]
        assert identity["started_at"] == renamed["started_at"]
        for term in ("verify saved title", "failing sql dashboard tests"):
            result = client.get("/api/data", params={"q": term, "range": "all"})
            assert [row["id"] for row in result.json()["sessions"]] == ["sess-sql"]
        tools = client.get("/api/explore/tools", params={"q": "verify saved title", "range": "all"})
        assert tools.json()["tools_by_count"]
    finally:
        if executor is not None:
            executor.close()


def test_dashboard_api_embeds_sql_view_models(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    client = TestClient(app)

    response = client.get("/api/data?range=all")
    usage = client.get("/api/explore/usage?range=all").json()
    tools = client.get("/api/explore/tools?range=all").json()
    context = client.get("/api/explore/context").json()

    assert response.status_code == 200
    sqlite_payload = response.json()["sqlite"]
    assert sqlite_payload["overview"]["session_count"] == 1
    assert usage["agent_cost_over_time"][0]["total_cost"] == 0.42
    assert tools["tools_by_count"] == {
        "exec_command": 1,
        "mcp__mcp-issue-tracker__jira_search": 1,
    }
    assert sqlite_payload["sessions"]["rows"][0]["session_id"] == "sess-sql"
    assert context["specs"]["total_specs"] == 1
    assert context["memory"]["total_memories"] == 1
    assert context["privacy"]["total_findings"] == 1
    assert context["exports"]["row_counts"]["sessions"] == 1


def test_dashboard_api_uses_sql_when_db_is_configured(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)

    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    client = TestClient(app)

    response = client.get("/api/data?range=all&tab=explore&view=usage")
    context = client.get("/api/explore/context").json()
    tools = client.get("/api/explore/tools?range=all").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["sql_backed"] is True
    assert "sql_only" not in payload
    assert payload["sqlite"]["overview"]["session_count"] == 1
    assert context["specs"]["requirements_by_status"] == {"validated": 1}
    assert context["scoped"] is False
    assert tools["skills_by_count"] == {}  # Names and file mentions alone do not establish use.
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["unique_sessions"] == 1
    assert tabs["usage"]["prompt_submits"] == 1
    assert tabs["usage"]["tool_calls"] == 2
    assert tabs["models"]["models_by_count"] == {"gpt-5.4": 1}
    assert tabs["activity"]["events_by_type"] == {"llm_call": 2, "tool_call": 2}
    assert tabs["costs"]["model_costs"]["gpt-5.4"] == 0.42
    assert payload["sessions"][0]["id"] == "sess-sql"
    assert payload["sessions"][0]["title"] == "SQL session"
    assert payload["sessions"][0]["first_prompt"].startswith("Fix the failing SQL dashboard tests")
    assert payload["sessions"][0]["duration_ms"] == 120000
    assert payload["sessions"][0]["quality_score"] is None
    assert payload["sessions"][0]["quality_available"] is False
    assert tabs["usage"]["avg_quality_score"] is None
    assert tabs["activity"]["activity_by_day"]["2026-05-01"] == 3
    assert tabs["activity"]["activity_by_hour"]["10"] == 4
    assert tabs["usage"]["total_cost_usd"] == 0.42
    assert tabs["usage"]["input_cost_usd"] == 0  # Historical aggregate has no rate breakdown.
    assert tabs["usage"]["output_cost_usd"] == 0
    assert tabs["usage"]["cache_read_cost_usd"] == 0
    assert tools["tools_by_count"] == {
        "exec_command": 1,
        "mcp__mcp-issue-tracker__jira_search": 1,
    }
    assert tabs["mcp"]["mcp_servers_by_count"] == {"mcp-issue-tracker": 1}
    assert "docker run" not in next(iter(tabs["mcp"]["mcp_servers_by_count"]))
    assert tools["skills_by_count"] == {}  # Names and file mentions alone do not establish use.
    assert tools["subagent_types_by_count"] == {}  # The prompt requests a helper; no launch was captured.
    assert tools["top_commands"] == [{"command": "pytest", "count": 1}]
    assert tools["unique_commands"] == 1
    assert tools["shell_executions"] == 1
    assert tools["tool_percentiles"][0]["tool"] == "exec_command"
    assert tabs["agents"]["agent_comparison"][0]["name"] == "codex"
    assert tabs["observations"]["strengths"]
    assert tabs["observations"]["observations"]
    assert tabs["observations"]["recommendations"] == []
    assert tabs["observations"]["token_economy"]
    observations = tabs["observations"]
    assert all(item["name"] not in {"Cache Saver", "Zero Failures"} for item in observations["achievements"])
    assert all("SQL view models" not in rec for rec in observations["recommendations"])
    assert tabs["usage"]["pricing_source"] == "local"
    assert all("SQL" not in item and "SQLite" not in item for item in observations["strengths"])
    assert all("SQL" not in item and "SQLite" not in item for item in observations["observations"])
    assert all("SQL has" not in item and "SQL-observed" not in item for item in observations["recommendations"])
    assert all(achievement["name"] != "SQL Report Store" for achievement in observations["achievements"])
    assert observations["practical_examples"] == []
    assert len(observations["achievements"]) >= 5
    assert tabs["costs"]["total_cache_creation_tokens"] == 10
    assert tabs["costs"]["total_cache_read_tokens"] == 90
    assert observations["token_economy"]["total_tokens"] == 250
    assert observations["token_economy"]["cache_read_share_pct"] == pytest.approx(90 / 220 * 100)
    assert "cache_hit_pct" not in observations["token_economy"]
    graph = client.get("/api/explore/graph?range=all").json()
    assert graph["graph_dep"]["nodes"]
    assert {node["type"] for node in graph["graph_dep"]["nodes"]} >= {
        "agent",
        "mcp_tool",
        "mcp_server",
    }
    assert graph["graph_session_timeline"][0]["spans"][0]["tool"] == "exec_command"

    detail = client.get("/api/session/sess-sql")
    assert detail.status_code == 200
    conversation = detail.json()["conversation"]
    assert [event["type"] for event in conversation[:2]] == ["prompt", "response"]
    assert conversation[0]["preview"].startswith("Fix the failing SQL dashboard tests")
    assert "Assistant turn completed" in conversation[1]["preview"]
    telemetry = detail.json()["telemetry"]
    assert telemetry["summary"]["spans"] == 4
    assert telemetry["summary"]["anchor_ns"] > 0
    assert telemetry["summary"]["duration_ms"] == 90_200
    spans = telemetry["spans"]
    assert [span["rel_ms"] for span in spans] == [0, 30_000, 60_000, 90_000]
    assert all(span["start_time_ns"] > 0 for span in spans)
    assert all(span["started_at"] for span in spans)
    prompt_span = next(span for span in spans if span["id"] == "step-sql")
    tool_span = next(span for span in spans if span["id"] == "tool-step-sql")
    assert prompt_span["trace_id"] == "trace-sql"
    assert tool_span["parent_span_id"] == "span-prompt"
    assert tool_span["parent_id"] == "step-sql"
    assert telemetry["summary"]["logs"] == 1
    assert telemetry["logs"][0]["event"] == "UserPromptSubmit"
    assert "User prompt submitted" in telemetry["logs"][0]["body"]
    tool_inventory = detail.json()["tool_inventory"]
    assert tool_inventory["tools"][0]["name"] == "exec_command"
    assert tool_inventory["tools"][0]["count"] == 1
    assert {skill["name"] for skill in tool_inventory["skills"]} >= {"review-skill", "sql-review"}
    assert tool_inventory["subagents"] == []  # A prompt mention is not a captured launch.
    assert tool_inventory["mcp_tools"][0]["name"].endswith("/jira_search")


def test_dashboard_improvement_endpoints_expose_durable_ledger(tmp_path, monkeypatch):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    observation_id = _seed_improvement_ledger(db_path)
    project_root = tmp_path / "project"
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", "--template=", str(project_root)], check=True)
    from reflect.backend_runtime import action_store_path
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration
    with connect_sqlite(db_path) as conn:
        mark_snapshot(conn, ready=True)
    UserStateMigration(db_path, UserStateStore(action_store_path(db_path))).run()
    _publish_report(db_path)
    app = build_dashboard_app(
        docs_dir=tmp_path,
        db_path=db_path,
        project_root=project_root,
    )
    client = TestClient(app)

    findings = client.get("/api/findings")
    detail = client.get(f"/api/findings/{observation_id}")
    provenance_sessions = client.get(f"/api/findings/{observation_id}/evidence")
    from reflect.improvements.skills import SkillRegistryService
    with monkeypatch.context() as patch:
        patch.setattr(ImprovementRepository, "summary", lambda *a, **kw: pytest.fail("unneeded impact summary"))
        patch.setattr(SkillRegistryService, "show", lambda *a, **kw: pytest.fail("unneeded skill history"))
        inbox = client.get("/api/findings?view=inbox").json()
        for key in ("findings", "finding_total_count", "analysis_state", "analysis_coverage", "limitations"):
            assert inbox[key] == findings.json()[key]
        assert "verified_improvement_rate" not in inbox
        workflows = client.get("/api/workflows")
    verification_workflows = client.get("/api/workflows?type=verification&status=pending")
    loop_workflows = client.get("/api/workflows?type=loop")
    loops = client.get("/api/loops")
    skills = client.get("/api/skills")
    measurements = client.get("/api/impact")
    missing_measurement_sessions = client.get("/api/impact/missing/evidence")
    rules = client.get("/api/rules")

    assert findings.status_code == 200
    assert findings.json()["findings"][0]["id"] == observation_id
    assert findings.json()["finding_total_count"] == 1
    assert findings.json()["observation_record_count"] == 1
    assert detail.status_code == 200
    assert detail.json()["evidence"][0]["session_id"] == "sess-sql"
    assert provenance_sessions.status_code == 200
    assert provenance_sessions.json()["observation_id"] == observation_id
    assert provenance_sessions.json()["provenance_session_count"] == 1
    assert provenance_sessions.json()["provenance_sessions"][0]["session_id"] == "sess-sql"
    assert workflows.status_code == 200
    assert workflows.json()["workflows"][0]["status"] == "pending"
    assert workflows.json()["workflows"][0]["skill_id"].startswith("skill_")
    assert verification_workflows.status_code == 200
    assert verification_workflows.json()["workflows"][0]["content"]["behavior_type"] == "verification"
    assert loop_workflows.json() == {"workflows": []}
    assert loops.status_code == 200
    assert loops.json()["loops"] == []
    assert skills.status_code == 200
    assert skills.json()["skills"][0]["slug"] == "verify-before-done"
    assert skills.json()["skills"][0]["installation_targets"] == []
    assert skills.json()["total_count"] == len(skills.json()["skills"])
    assert all(
        item["lifecycle_state"] != "stale"
        for item in skills.json()["skills"]
    )
    assert "archived_count" in skills.json()
    assert "counts_by_lifecycle" in skills.json()
    skill_id = skills.json()["skills"][0]["id"]
    skill_detail = client.get(f"/api/skills/{skill_id}")
    assert skill_detail.status_code == 200
    assert skill_detail.json()["versions"][0]["status"] == "pending"
    assert skill_detail.json()["usage_occurrences"] == []
    assert measurements.status_code == 200
    assert measurements.json() == {"impact_checks": []}
    assert missing_measurement_sessions.status_code == 404
    assert "Measurement not found" in missing_measurement_sessions.json()["error"]
    assert rules.status_code == 200
    assert rules.json()["rules"][0]["id"] == "test_rule"
    assert rules.json()["rules"][0]["open_observation_count"] == 1
    assert rules.json()["extension"]["kind"] == "code_backed"
    assert rules.json()["extension"]["base_class"] == "BaseImprovementRule"
    assert rules.json()["extension"]["registry"] == "DEFAULT_RULE_REGISTRY"

    workflow = workflows.json()["workflows"][0]
    candidate_id = workflow["id"]
    preview = client.get(f"/api/workflows/{candidate_id}/preview")
    sessions = client.get(f"/api/workflows/{candidate_id}/evidence")
    assert preview.status_code == 200
    assert preview.json()["would_change"] is True
    assert preview.json()["diff"].startswith("--- ")
    assert preview.json()["change_kind"] == "create"
    assert preview.json()["checks"]["apply_allowed"] is True
    assert preview.json()["application_repository"] == str(project_root)
    assert preview.json()["application_root"] == str(project_root)
    assert preview.json()["is_git_repository"] is True
    assert preview.json()["target_relative_path"] == ".agents/skills/verify-before-done/SKILL.md"
    assert sessions.status_code == 200
    assert sessions.json()["provenance_session_count"] == 1
    assert sessions.json()["provenance_sessions"][0]["session_id"] == "sess-sql"

    nested_root = project_root / "packages" / "app"
    nested_root.mkdir(parents=True)
    nested_preview = client.get(
        f"/api/workflows/{candidate_id}/preview",
        params={"project_root": str(nested_root)},
    )
    assert nested_preview.status_code == 200
    assert nested_preview.json()["project_root"] == str(project_root)
    assert nested_preview.json()["checks"]["apply_allowed"] is True

    plain_root = tmp_path / "plain-project"
    plain_root.mkdir()
    plain_preview = client.get(
        f"/api/workflows/{candidate_id}/preview",
        params={"project_root": str(plain_root)},
    )
    assert plain_preview.status_code == 200
    assert plain_preview.json()["project_root"] == str(plain_root)
    assert plain_preview.json()["is_git_repository"] is False
    assert plain_preview.json()["checks"]["apply_allowed"] is True

    missing_root = tmp_path / "missing-project"
    missing_preview = client.get(
        f"/api/workflows/{candidate_id}/preview",
        params={"project_root": str(missing_root)},
    )
    missing_apply = client.post(
        f"/api/workflows/{candidate_id}/apply",
        json={"project_root": str(missing_root)},
    )
    assert missing_preview.status_code == 200
    assert missing_preview.json()["checks"]["apply_allowed"] is False
    assert missing_apply.status_code == 409
    assert "does not exist" in missing_apply.json()["error"]

    edited_content = {
        **workflow["content"],
        "slug": "verify-before-done-focused",
        "steps": ["Inspect exact evidence.", "Run focused verification."],
    }
    edited = client.put(
        f"/api/workflows/{candidate_id}",
        json={"content": edited_content},
    )
    assert edited.status_code == 200
    assert edited.json()["content"]["slug"] == "verify-before-done-focused"
    assert edited.json()["content"]["steps"] == edited_content["steps"]
    renamed_preview = client.get(f"/api/workflows/{candidate_id}/preview")
    assert renamed_preview.json()["target_relative_path"] == (
        ".agents/skills/verify-before-done-focused/SKILL.md"
    )

    applied = client.post(f"/api/workflows/{candidate_id}/apply")
    applied_again = client.post(f"/api/workflows/{candidate_id}/apply")
    assert applied.status_code == 200
    assert applied.json()["idempotent"] is False
    assert applied_again.json()["idempotent"] is True
    assert applied_again.json()["intervention_id"] == applied.json()["intervention_id"]

    feedback = client.post(
        "/api/feedback/sess-sql",
        json={"outcome": "corrected", "reason": "Missed the requested verification"},
    )
    invalid_feedback = client.post(
        "/api/feedback/sess-sql",
        json={"outcome": "invented"},
    )
    assert feedback.status_code == 201
    assert feedback.json()["outcome"] == "corrected"
    assert invalid_feedback.status_code == 422

    rolled_back = client.post(f"/api/workflows/{candidate_id}/rollback")
    rejected = client.post(
        f"/api/workflows/{candidate_id}/reject",
        json={"reason": "Not appropriate for this repository"},
    )
    assert rolled_back.status_code == 200
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"


def test_dashboard_improvement_get_endpoints_are_read_only(tmp_path, monkeypatch):
    from reflect.improvements.loops import LoopService

    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _seed_improvement_ledger(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    def reject_refresh(*_args, **_kwargs):
        raise AssertionError("dashboard GET endpoint attempted a registry refresh")

    monkeypatch.setattr(SkillRegistryService, "refresh", reject_refresh)
    monkeypatch.setattr(SkillRegistryService, "sync_workflow_candidates", reject_refresh)
    monkeypatch.setattr(LoopService, "refresh", reject_refresh)

    client = TestClient(app)
    workflows = client.get("/api/workflows")
    loops = client.get("/api/loops")
    skills = client.get("/api/skills")
    skill_id = skills.json()["skills"][0]["id"]
    skill_detail = client.get(f"/api/skills/{skill_id}")

    assert workflows.status_code == 200
    assert loops.status_code == 200
    assert skills.status_code == 200
    assert skill_detail.status_code == 200


def test_dashboard_api_reports_background_preparation_status(tmp_path):
    client, runner = _job_client(tmp_path / 'reflect.db')
    assert client.get('/api/status').json()['preparation']['state'] == 'idle'
    job = client.post('/api/refresh').json()
    assert client.get('/api/status').json()['job']['job_id'] == job['job_id']
    runner.jobs.claim(job['job_id'], owner='fixture')
    runner.jobs.update(job['job_id'], owner='fixture', progress={'stage': 'ingest'})
    assert client.get('/api/status').json()['job']['progress']['stage'] == 'ingest'
    runner.jobs.update(job['job_id'], owner='fixture', state='succeeded', result={'refreshed_sessions': 1})
    assert client.get('/api/status').json()['preparation']['state'] == 'complete'
    assert client.get('/api/status').json()['job']['result'] == {'refreshed_sessions': 1}


@pytest.mark.parametrize("initial_store", ["missing", "empty", "outdated", "incomplete"])
def test_dashboard_starts_before_initial_snapshot_and_recovers(tmp_path, initial_store):
    from reflect.backend_runtime import _execute_job
    from reflect.store.sqlite import mark_snapshot
    db_path = tmp_path / 'reflect.db'
    if initial_store == 'empty':
        db_path.touch()
    elif initial_store == 'outdated':
        with connect_sqlite(db_path) as conn:
            conn.execute('CREATE TABLE old_schema(id INTEGER)')
    elif initial_store == 'incomplete':
        _seed_sql_report_db(db_path)
        with connect_sqlite(db_path) as conn:
            mark_snapshot(conn, ready=False)
    client, runner = _job_client(db_path)
    response = client.post('/api/refresh')
    assert response.status_code == 202
    for url in ('/api/data', '/api/data?agents=cursor', '/api/explore/usage', '/api/findings'):
        pending = client.get(url)
        assert pending.status_code == 503
        assert pending.json()['state'] == 'preparing'
        assert pending.headers['Retry-After'] == '2'
    job = response.json()
    assert runner.jobs.claim(job['job_id'], owner='fixture')
    _execute_job(db_path, runner.jobs.path, job['job_id'], 'fixture')
    assert runner.jobs.get(job['job_id']).state == 'succeeded'
    assert client.get('/api/data?range=all').status_code == 200
    assert client.get('/api/status').json()['publication']['generation']


def test_dashboard_without_optional_server_dependencies_prepares_artifact(tmp_path, monkeypatch):
    import sys

    from reflect.dashboard_server import _serve_dashboard
    monkeypatch.setitem(sys.modules, 'uvicorn', None)
    with pytest.raises(RuntimeError, match='requires FastAPI and uvicorn'):
        _serve_dashboard(8765, tmp_path, db_path=tmp_path / 'reflect.db', open_browser=False)
    assert not (tmp_path / '_reflect_data.json').exists()
    assert not (tmp_path / 'reflect.db').exists()


def test_dashboard_initial_preparation_can_publish_an_empty_report(tmp_path):
    from reflect.backend_runtime import _execute_job
    db_path = tmp_path / 'reflect.db'
    client, runner = _job_client(db_path)
    assert client.get('/api/data').status_code == 503
    job = client.post('/api/refresh').json()
    runner.jobs.claim(job['job_id'], owner='fixture')
    _execute_job(db_path, runner.jobs.path, job['job_id'], 'fixture')
    assert runner.jobs.get(job['job_id']).state == 'succeeded'
    assert client.get('/api/data').status_code == 200
    assert client.get('/api/data').json()['sessions'] == []


def test_dashboard_artifact_fallback_surfaces_preparation_failure(tmp_path):
    client, runner = _job_client(tmp_path / 'reflect.db')
    job = client.post('/api/refresh').json()
    runner.jobs.claim(job['job_id'], owner='fixture')
    runner.jobs.update(job['job_id'], owner='fixture', state='failed', error='source is unavailable')
    status = client.get('/api/status').json()
    assert status['preparation']['state'] == 'failed'
    assert status['job']['error'] == 'source is unavailable'
    assert client.get('/api/data').status_code == 503
    assert not (tmp_path / '_reflect_data.json').exists()


def test_dashboard_status_exposes_automatic_refresh_and_raw_storage(tmp_path):
    client, runner = _job_client(tmp_path / 'reflect.db')
    runner.raw_storage_status_loader = lambda: {'accepting_telemetry': False, 'raw_bytes': 4294967296, 'raw_limit_bytes': 4294967296, 'usage_ratio': 1.0}
    status = client.get('/api/status').json()
    assert status['automatic_refresh']['enabled'] is True
    assert status['automatic_refresh']['interval_seconds'] == 300
    assert status['raw_storage']['accepting_telemetry'] is False
    assert status['raw_storage']['raw_limit_bytes'] == 4294967296


def test_dashboard_refresh_endpoint_starts_background_preparation(tmp_path):
    client, runner = _job_client(tmp_path / 'reflect.db')
    response = client.post('/api/refresh')
    assert response.status_code == 202
    job = response.json()
    assert job['state'] == 'queued'
    assert runner.jobs.get(job['job_id']).kind == 'refresh'
    assert client.post('/api/refresh').json()['job_id'] == job['job_id']


def test_dashboard_refresh_endpoint_rejects_snapshot_only_server(tmp_path):
    client, runner = _job_client(tmp_path / 'reflect.db', refresh=False)
    response = client.post('/api/refresh')
    assert response.status_code == 409
    assert 'disabled' in response.json()['detail']
    assert runner.jobs.list() == []


def test_dashboard_does_not_create_exporters_from_agent_environment(tmp_path, monkeypatch):
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    calls = []

    def unexpected_exporter(*args, **kwargs):
        calls.append(True)
        raise AssertionError("Dashboard must not initialize agent telemetry exporters")

    monkeypatch.setattr(OTLPSpanExporter, "__init__", unexpected_exporter)
    monkeypatch.setattr(OTLPMetricExporter, "__init__", unexpected_exporter)
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    with TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db_path)) as client:
        assert client.get("/api/data").status_code == 200
    assert calls == []


def test_dashboard_totals_and_search_include_sessions_beyond_navigation_page(tmp_path):
    from reflect.dashboard_queries import build_dashboard_payload

    db_path = tmp_path / "population.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        for i in range(505):
            conn.execute(
                """INSERT INTO sessions(id,agent_id,started_at,status,title,input_tokens,
                   output_tokens,estimated_cost_usd,created_at,updated_at)
                   VALUES (?, 'agent-codex', ?, 'completed', ?, 10, 2, 0.01, ?, ?)""",
                (f"population-{i}", "2026-04-01T00:00:00Z", f"Older population {i}",
                 "2026-04-01T00:00:00Z", "2026-04-01T00:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()
    payload = build_dashboard_payload(db_path, limit=10, lazy_all_tabs=True)
    assert len(payload["sessions"]) == 10
    assert payload["sqlite"]["overview"]["session_count"] == 506
    assert payload["measurements"]["totals"]["input_tokens"] == 5170
    assert payload["measurements"]["totals"]["estimated_cost_usd"] == pytest.approx(5.47)
    older = build_dashboard_payload(db_path, q="Older population 504", lazy_all_tabs=True)
    assert older["sqlite"]["overview"]["session_count"] == 1
    assert older["sessions"][0]["id"] == "population-504"


def test_dashboard_keeps_parents_with_children_across_page_and_search_boundaries(tmp_path):
    from reflect.dashboard_queries import build_dashboard_payload

    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        for sid, title, parent, started in (
            ("root", "Original session", None, "2026-04-01"),
            ("worker", "Review worker", "root", "2026-04-02"),
            ("review", "Review leaf", "worker", "2026-05-02"),
        ):
            conn.execute("""INSERT INTO sessions(id,agent_id,title,parent_session_id,started_at,status,
                input_tokens,created_at,updated_at) VALUES(?,'agent-codex',?,?,?,'completed',10,?,?)""",
                (sid, title, parent, started, started, started))
        conn.commit()
    finally:
        conn.close()

    for term, total in (("", 4), ("review leaf", 1)):
        payload = build_dashboard_payload(db_path, limit=1, q=term, lazy_all_tabs=True,
                                          )
        assert payload["session_list_total"] == payload["sqlite"]["overview"]["session_count"] == total
        assert [row["session_id"] for row in payload["sqlite"]["sessions"]["rows"]] == ["review"]
        cards = {row["id"]: row for row in payload["sessions"]}
        assert set(cards) == {"review", "worker", "root"}
        assert cards["review"].get("navigation_context") is not True
        assert cards["worker"]["navigation_context"] is True
        assert cards["worker"]["parent_session_id"] == "root"
        assert cards["root"]["navigation_context"] is True


def test_dashboard_minimal_snapshot_skips_all_tab_builders(tmp_path, monkeypatch):
    from reflect.dashboard_queries import build_dashboard_payload

    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)

    def fail_if_built(*_args, **_kwargs):
        raise AssertionError("minimal snapshot should not build report tabs")

    monkeypatch.setattr("reflect.views.report_tabs.build_report_tabs", fail_if_built)
    monkeypatch.setattr("reflect.views.report_tabs.build_report_tab", fail_if_built)

    payload = build_dashboard_payload(db_path, lazy_all_tabs=True)

    assert payload["sessions"][0]["id"] == "sess-sql"
    assert payload["sqlite"]["tabs"]["usage"]["unique_sessions"] == 1
    assert payload["sqlite"]["tabs"]["graph"]["graph_semantic"] == {
        "nodes": [],
        "edges": [],
        "sessions": [],
        "legend": [],
    }


def test_pending_navigation_preserves_explicit_empty_tab_selection(tmp_path, monkeypatch):
    from reflect.dashboard_queries import build_dashboard_payload

    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO store_metadata(key,value,updated_at) VALUES (?, ?, ?)",
            ("prepared_snapshot", "incomplete", "2026-11-08T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()

    def fail_if_built(*_args, **_kwargs):
        raise AssertionError("pending Sessions navigation must not build lazy report tabs")

    monkeypatch.setattr("reflect.views.build_report_tab", fail_if_built)
    monkeypatch.setattr("reflect.views.build_report_tabs", fail_if_built)
    payload = build_dashboard_payload(
        db_path, q="sess-sql", lazy_heavy_tabs=True,
        base_tab_names=set(),
    )

    assert payload["analysis_state"] == "preparing"
    assert payload["sessions"][0]["id"] == "sess-sql"
    assert payload["sessions"][0]["first_prompt"].startswith("Fix the failing SQL dashboard tests")
    assert payload["measurements"]["totals"]["input_tokens"] > 0
    assert payload["sqlite"]["tabs"]["activity"]["events_by_type"] == {}
    assert payload["sqlite"]["tabs"]["tools"]["tools_by_count"] == {}


def test_snapshot_server_defers_heavy_graph_cache(tmp_path, monkeypatch):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)

    def fail_if_built(*_args, **_kwargs):
        raise AssertionError("snapshot startup should defer heavy report tabs")

    monkeypatch.setattr("reflect.views.report_tabs.build_report_tabs", fail_if_built)
    monkeypatch.setattr("reflect.views.report_tabs._build_tools", fail_if_built)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    assert TestClient(app).get("/api/data").status_code == 200


def test_dashboard_api_serves_current_snapshot_during_background_preparation(tmp_path):
    db_path = tmp_path / 'reflect.db'
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    client, runner = _job_client(db_path)
    job = client.post('/api/refresh').json()
    runner.jobs.claim(job['job_id'], owner='fixture')
    runner.jobs.update(job['job_id'], owner='fixture', progress={'stage': 'refreshing_graph', 'message': 'Refreshing the evidence graph...'})
    with connect_sqlite(db_path) as writer:
        writer.execute('BEGIN IMMEDIATE')
        writer.execute("DELETE FROM sessions WHERE id='sess-sql'")
        response = client.get('/api/data?range=all')
        assert response.status_code == 200
        assert response.json()['sessions'][0]['id'] == 'sess-sql'
        status = client.get('/api/status').json()
        assert status['preparation']['state'] == 'running'
        assert status['job']['progress']['stage'] == 'refreshing_graph'
        assert status['job']['progress']['message'] == 'Refreshing the evidence graph...'
        writer.rollback()


def test_initial_data_requests_wait_for_the_single_completion_cache_load(tmp_path, monkeypatch):
    db_path = tmp_path / 'reflect.db'
    _seed_sql_report_db(db_path)
    calls = []
    def load(*args, **kwargs):
        calls.append(1)
        return {'sessions': [{'id': 'prepared'}]}
    monkeypatch.setattr('reflect.dashboard_server.build_dashboard_payload', load)
    client, runner = _job_client(db_path)
    for _ in range(2):
        assert client.get('/api/data').status_code == 503
    assert calls == []
    assert client.get('/api/status').status_code == 200
    _publish_report(db_path)
    assert client.get('/api/data').json()['sessions'][0]['id'] == 'prepared'
    assert calls == [1]


def test_dashboard_filtered_bootstrap_skips_heavy_tabs(tmp_path, monkeypatch):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    original = __import__("reflect.dashboard_queries", fromlist=["build_dashboard_payload"]).build_dashboard_payload
    calls = []

    def capture_payload(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr("reflect.dashboard_server.build_dashboard_payload", capture_payload)

    response = TestClient(app).get("/api/data", params={"agents": "codex", "range": "all"})

    assert response.status_code == 200
    assert calls[-1]["lazy_heavy_tabs"] is True
    assert calls[-1]["base_tab_names"] == set()
    response_tabs = response.json()["sqlite"]["tabs"]
    assert response_tabs["graph"]["graph_tool_transitions"] == []
    assert "cohort_comparison" not in response_tabs

    def reject_full_tools_tab(*_args, **_kwargs):
        raise AssertionError("Usage bootstrap must not build full tool percentiles and inventories")

    monkeypatch.setattr("reflect.views.report_tabs._build_tools", reject_full_tools_tab)
    calls.clear()
    usage = TestClient(app).get(
        "/api/data",
        params={"agents": "codex", "tab": "explore", "view": "usage", "range": "all"},
    )

    assert usage.status_code == 200
    assert calls[-1]["base_tab_names"] == {
        "activity", "models", "costs", "usage_tools", "mcp",
    }
    payload = usage.json()
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["shell_executions"] == 1
    assert tabs["usage"]["subagent_launches"] == 0
    assert tabs["usage"]["subagent_types_by_count"] == {}
    assert tabs["usage"]["source_provenance"]
    assert tabs["usage"]["agent_cost_over_time"] == [
        {"day": "2026-05-01", "agent": "codex", "total_cost": 0.42},
    ]
    assert len(tabs["activity"]["weekly_trends"]) == 1
    assert tabs["usage"]["failure_rate_pct"] == 0


def test_dashboard_session_filter_uses_focused_fast_path(tmp_path, monkeypatch):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _add_sql_codex_sibling_session(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    def _raise_broad_payload(*args, **kwargs):
        raise AssertionError("session-only filter should not build the broad dashboard payload")

    monkeypatch.setattr("reflect.dashboard_server.build_dashboard_payload", _raise_broad_payload)

    response = TestClient(app).get("/api/data?session=sess-sql")

    assert response.status_code == 200
    payload = response.json()
    assert payload["sql_backed"] is True
    assert payload["focused_session_id"] == "sess-sql"
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["unique_sessions"] == 1
    assert payload["session_list_total"] == 2
    assert {session["id"] for session in payload["sessions"]} == {"sess-sql", "sess-codex-2"}
    selected_session = next(session for session in payload["sessions"] if session["id"] == "sess-sql")
    assert selected_session["first_prompt"].startswith("Fix the failing SQL dashboard tests")
    assert selected_session["primary_model"] == "gpt-5.4"
    assert selected_session["skills"] == {}
    assert tabs["tools"]["tools_by_count"] == {
        "exec_command": 1,
        "mcp__mcp-issue-tracker__jira_search": 1,
    }
    assert tabs["tools"]["skills_by_count"] == {}
    assert tabs["tools"]["subagent_types_by_count"] == {}
    assert tabs["mcp"]["mcp_servers_by_count"] == {"mcp-issue-tracker": 1}
    assert "docker run" not in next(iter(tabs["mcp"]["mcp_servers_by_count"]))
    assert tabs["activity"]["events_by_type"] == {"llm_call": 2, "tool_call": 2}
    assert tabs["models"]["models_by_count"] == {"gpt-5.4": 1}
    assert tabs["agents"]["agent_comparison"][0]["sessions"] == 1
    assert tabs["graph"]["graph_semantic"] == {
        "nodes": [], "edges": [], "sessions": [], "legend": []
    }
    assert {row["session_id"] for row in payload["sqlite"]["sessions"]["rows"]} == {
        "sess-sql",
        "sess-codex-2",
    }
    assert tabs["graph"]["graph_semantic"] == {
        "nodes": [],
        "edges": [],
        "sessions": [],
        "legend": [],
    }
    assert payload["sqlite"]["tabs"]["exports"]["scoped"] is True


def test_dashboard_explore_api_uses_product_view_names(tmp_path, monkeypatch):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    client = TestClient(app)

    usage = client.get("/api/explore/usage?session=sess-sql")
    tools = client.get("/api/explore/tools?session=sess-sql")
    filtered_tools = client.get("/api/explore/tools?agents=missing")
    legacy_usage_name = client.get("/api/explore/overview?session=sess-sql")
    def _reject_expensive_graph_dependency(*_args, **_kwargs):
        raise AssertionError("lazy graph loading must not scan skill and subagent telemetry")

    monkeypatch.setattr(
        "reflect.views.report_tabs._skill_subagent_counts",
        _reject_expensive_graph_dependency,
    )
    graph = client.get("/api/explore/graph?session=sess-sql")
    context = client.get("/api/explore/context?session=sess-sql")
    missing = client.get("/api/explore/not-a-view")

    assert usage.status_code == 200
    assert usage.json()["view"] == "usage"
    assert usage.json()["scoped"] is True
    assert usage.json()["events_by_type"]["llm_call"] == 2
    assert usage.json()["events_by_type"]["tool_call"] == 2
    assert usage.json()["shell_executions"] == 1
    assert usage.json()["agent_cost_over_time"] == [
        {"day": "2026-05-01", "agent": "codex", "total_cost": 0.42},
    ]
    assert tools.json()["view"] == "tools"
    assert tools.json()["events_by_type"] == {"llm_call": 2, "tool_call": 2}
    assert filtered_tools.json()["events_by_type"] == {}
    assert tools.json()["tools_by_count"] == {
        "exec_command": 1,
        "mcp__mcp-issue-tracker__jira_search": 1,
    }
    assert filtered_tools.json()["scoped"] is True and filtered_tools.json()["top_commands"] == []
    assert graph.json()["view"] == "graph"
    assert "graph_semantic" in graph.json()
    assert context.json()["view"] == "context"
    assert {"specs", "memory", "privacy", "exports"} <= set(context.json())
    assert legacy_usage_name.status_code == 404
    assert legacy_usage_name.json()["view"] == "overview"
    assert missing.status_code == 404
    assert "Unknown Explore view" in missing.json()["error"]


def test_dashboard_session_detail_keeps_llm_input_tokens_on_response_turns(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    now = "2026-05-01T10:01:30+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'metadata-only-llm-step', 'sess-sql', 4, 'llm_call',
              ?, 'completed', 'gen_ai.client.hook.Stop',
              '{"gen_ai.client.status":"completed","gen_ai.client.generation_id":"gen-2"}',
              ?, ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, provider, request_model, response_model,
              input_tokens, output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES (
              'metadata-only-llm', 'metadata-only-llm-step', 'sess-sql',
              'openai', 'gpt-5.4', 'gpt-5.4', 44, 11, 0.01, ?, ?
            )
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    detail = TestClient(app).get("/api/session/sess-sql")

    assert detail.status_code == 200
    prompts = [event for event in detail.json()["conversation"] if event["type"] == "prompt"]
    responses = [event for event in detail.json()["conversation"] if event["type"] == "response"]
    assert len(prompts) == 1
    assert prompts[0]["preview"].startswith("Fix the failing SQL dashboard tests")
    metadata_response = next(event for event in responses if event["input_tokens"] == 44)
    assert metadata_response["output_tokens"] == 11


def test_dashboard_session_detail_keeps_one_placeholder_for_explicit_prompt_event(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    now = "2026-05-01T10:01:30+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'metadata-only-prompt-step', 'sess-sql', 4, 'conversation',
              ?, 'completed', 'gen_ai.client.hook.UserPromptSubmit',
              '{"gen_ai.client.generation_id":"gen-prompt-metadata"}',
              ?, ?
            )
            """,
            (now, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    detail = TestClient(app).get("/api/session/sess-sql")

    assert detail.status_code == 200
    prompts = [event for event in detail.json()["conversation"] if event["type"] == "prompt"]
    assert len(prompts) == 2
    assert prompts[1]["preview"] == (
        "Prompt text was not captured for this turn; metadata is available."
    )


def test_dashboard_session_filter_navigation_cards_include_first_prompts(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _add_sql_codex_sibling_session(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get("/api/data", params={"session": "sess-codex-2"})

    assert response.status_code == 200
    sessions = {session["id"]: session for session in response.json()["sessions"]}
    assert sessions["sess-sql"]["first_prompt"].startswith(
        "Fix the failing SQL dashboard tests"
    )


def test_dashboard_session_detail_shows_tokenless_stop_response_turns(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    now = "2026-05-01T10:02:30+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            )
            VALUES (
              'tokenless-llm-step', 'sess-sql', 4, 'llm_call',
              ?, 'completed', 'gen_ai.client.hook.Stop',
              '{"gen_ai.client.status":"completed","gen_ai.client.generation_id":"gen-tokenless"}',
              ?, ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, provider, request_model, response_model,
              input_tokens, output_tokens, estimated_cost_usd, created_at, updated_at
            )
            VALUES (
              'tokenless-llm', 'tokenless-llm-step', 'sess-sql',
              'openai', 'gpt-5.4', 'gpt-5.4', 0, 0, 0, ?, ?
            )
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    detail = TestClient(app).get("/api/session/sess-sql")

    assert detail.status_code == 200
    responses = [event for event in detail.json()["conversation"] if event["type"] == "response"]
    assert len(responses) == 2
    assert responses[1]["preview"] == "Assistant turn completed, but response text was not captured."
    assert responses[1]["output_tokens"] == 0


def test_dashboard_session_detail_reads_hook_fact_contract(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    now = "2026-05-01T10:02:45+00:00"
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              telemetry_source, hook_schema_version, agent_invocation_id,
              parent_agent_id, raw_attrs_json, created_at, updated_at
            ) VALUES (
              'hook-agent-step', 'sess-sql', 5, 'agent_call', ?, 'ok',
              'gen_ai.client.hook.SubagentStart', 'hook', 1, 'child-1', 'root-1',
              '{}', ?, ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO agent_events(
              id, step_id, session_id, event_name, event_id, agent_id,
              parent_agent_id, agent_type, status, task_hash, task_length,
              created_at, updated_at
            ) VALUES (
              'agent-event', 'hook-agent-step', 'sess-sql', 'SubagentStart',
              'provider-agent-event', 'child-1', 'root-1', 'reviewer', 'ok',
              'task-hash', 42, ?, ?
            )
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO conversation_facts(
              id, step_id, session_id, kind, role, content_hash, content_length,
              created_at, updated_at
            ) VALUES (
              'response-fact', 'hook-agent-step', 'sess-sql', 'response',
              'assistant', 'response-hash', 99, ?, ?
            )
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    detail = TestClient(app).get("/api/session/sess-sql")

    assert detail.status_code == 200
    response = next(
        event
        for event in detail.json()["conversation"]
        if event.get("content_hash") == "response-hash"
    )
    assert response["content_length"] == 99
    assert "not captured" in response["preview"]
    subagent = next(
        event
        for event in detail.json()["conversation"]
        if event.get("type") == "subagent_start" and event.get("agent_id") == "child-1"
    )
    assert subagent["parent_agent_id"] == "root-1"
    assert subagent["subagent_type"] == "reviewer"
    summary = detail.json()["telemetry"]["summary"]
    assert summary["hook_schema_versions"] == [1]
    assert summary["telemetry_sources"] == ["hook"]
    assert summary["conversation_facts"] == 1
    assert summary["agent_relationships"] == 1


def test_observation_sessions_endpoint_populates_ledger_without_candidate(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        repository = ImprovementRepository(conn)
        rule = RuleDefinition(
            id="test_rule_no_candidate",
            version=1,
            category="reliability",
            title="Test rule with no candidate",
            description="Synthetic rule used to test the no-candidate session ledger route.",
        )
        repository.sync_rule_definitions((rule,), now="2026-05-01T11:00:00+00:00")
        observation_id = repository.upsert_observation(
            ObservationDraft(
                rule_id=rule.id,
                rule_version=rule.version,
                scope_type="user",
                scope_id="local",
                fingerprint="test-fingerprint-no-candidate",
                category=rule.category,
                title="Example finding with no proposed workflow",
                summary="Example summary",
                metric_name="identical_retry_calls",
                metric_value=3,
                metric_unit="calls",
                metric_direction="lower_is_better",
                impact_score=90,
                severity=Severity.HIGH,
                rule_score=0.9,
                evidence=[
                    EvidenceRef(
                        entity_type="session",
                        entity_id="sess-sql",
                        session_id="sess-sql",
                        summary_redacted="Session shows repeated retries",
                    )
                ],
            ),
            now="2026-05-01T11:00:00+00:00",
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    client = TestClient(app)

    detail = client.get(f"/api/findings/{observation_id}")
    sessions = client.get(f"/api/findings/{observation_id}/evidence")
    missing = client.get("/api/findings/does-not-exist/evidence")

    assert detail.status_code == 200
    assert detail.json()["candidate_id"] is None
    assert sessions.status_code == 200
    assert sessions.json()["candidate_id"] is None
    assert sessions.json()["provenance_session_count"] == 1
    assert sessions.json()["provenance_sessions"][0]["session_id"] == "sess-sql"
    assert missing.status_code == 404


def test_observation_sessions_endpoint_reflects_grouped_finding(tmp_path):
    """Two candidate-less observations sharing a rule_id/title (different scopes) form a
    single finding; hitting the evidence endpoint with either member's id must return
    the combined session ledger, matching the finding's affected_session_count."""
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        for session_id in ("session-a", "session-b"):
            conn.execute(
                """
                INSERT INTO sessions(
                  id, agent_id, started_at, ended_at, status, title, input_tokens,
                  output_tokens, estimated_cost_usd, created_at, updated_at
                )
                VALUES (?, 'agent-codex', '2026-05-01T10:00:00+00:00',
                  '2026-05-01T10:02:00+00:00', 'completed', 'Grouped session',
                  10, 5, 0.1, '2026-05-01T11:00:00+00:00', '2026-05-01T11:00:00+00:00')
                """,
                (session_id,),
            )
        repository = ImprovementRepository(conn)
        rule = RuleDefinition(
            id="test_rule_grouped",
            version=1,
            category="reliability",
            title="Test rule grouped across scopes",
            description="Synthetic rule used to test multi-scope finding grouping over HTTP.",
        )
        repository.sync_rule_definitions((rule,), now="2026-05-01T11:00:00+00:00")

        def _observation(scope_id: str, session_id: str) -> str:
            return repository.upsert_observation(
                ObservationDraft(
                    rule_id=rule.id,
                    rule_version=rule.version,
                    scope_type="project",
                    scope_id=scope_id,
                    fingerprint=f"test-fingerprint-grouped-{scope_id}",
                    category=rule.category,
                    title="Grouped finding with no proposed workflow",
                    summary="Example summary",
                    metric_name="identical_retry_calls",
                    metric_value=3,
                    metric_unit="calls",
                    metric_direction="lower_is_better",
                    impact_score=90,
                    severity=Severity.HIGH,
                    rule_score=0.9,
                    evidence=[
                        EvidenceRef(
                            entity_type="session",
                            entity_id=session_id,
                            session_id=session_id,
                            summary_redacted="Session shows repeated retries",
                        )
                    ],
                ),
                now="2026-05-01T11:00:00+00:00",
            )

        first_id = _observation("scope-a", "session-a")
        _observation("scope-b", "session-b")
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    client = TestClient(app)

    findings = client.get("/api/findings")
    sessions = client.get(f"/api/findings/{first_id}/evidence")

    assert findings.status_code == 200
    # A 2+ member finding surfaces the rule title, not the individual observation title.
    finding = next(
        item
        for item in findings.json()["findings"]
        if item["title"] == "Test rule grouped across scopes"
    )
    assert finding["affected_session_count"] == 2

    assert sessions.status_code == 200
    ledger = sessions.json()
    assert ledger["provenance_session_count"] == 2
    assert {row["session_id"] for row in ledger["provenance_sessions"]} == {"session-a", "session-b"}


def test_dashboard_sql_session_detail_prefers_native_assistant_responses(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    native_session = tmp_path / "codex-session.jsonl"
    native_session.write_text(
        "\n".join([
            '{"type":"session_meta","payload":{"id":"sess-sql","model":"gpt-5.4"}}',
            '{"type":"response_item","timestamp":"2026-05-01T10:00:00Z","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"Fix it"}]}}',
            '{"type":"response_item","timestamp":"2026-05-01T10:00:30Z","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"The native response is visible."}]}}',
        ]) + "\n",
        encoding="utf-8",
    )
    conn = connect_sqlite(db_path)
    try:
        conn.execute(
            "UPDATE sessions SET source_kind = 'native_session', source_ref = ? WHERE id = 'sess-sql'",
            (f"native_session:codex:{native_session}",),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get("/api/session/sess-sql")

    assert response.status_code == 200
    payload = response.json()
    assistant = next(event for event in payload["conversation"] if event["type"] == "response")
    assert assistant["content"] == "The native response is visible."
    assert payload["conversation_source"] == "native"
    assert any(event["type"] == "mcp_call" for event in payload["conversation"])
    tool_result = next(event for event in payload["conversation"] if event["type"] == "tool_result")
    assert tool_result["duration_ms"] == 500
    assert tool_result["success"] is True
    assert payload["telemetry"]["summary"]["spans"] == 4


def test_dashboard_api_filters_by_session_param_from_sql(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get("/api/data", params={"session": "sess-sql"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["sqlite"]["tabs"]["usage"]["unique_sessions"] == 1
    assert [session["id"] for session in payload["sessions"]] == ["sess-sql"]


def test_dashboard_api_uses_canonical_events_when_rollup_is_missing(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    conn = connect_sqlite(db_path)
    try:
        expected = conn.execute(
            "SELECT COUNT(*) FROM steps WHERE session_id = 'sess-sql'"
        ).fetchone()[0]
        conn.execute("DELETE FROM session_rollups WHERE session_id = 'sess-sql'")
        conn.commit()
    finally:
        conn.close()
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    payload = TestClient(app).get("/api/data", params={"session": "sess-sql"}).json()
    session = next(item for item in payload["sessions"] if item["id"] == "sess-sql")

    assert expected > 0
    assert session["event_count"] == expected


def test_dashboard_api_applies_sql_filters_and_comparison(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    class SnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 5, 2, tzinfo=UTC)

    monkeypatch.setattr("reflect.dashboard_queries.datetime", SnapshotTime)
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _add_sql_baseline_session(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)
    dashboard_module = __import__("reflect.dashboard_queries", fromlist=["_sql_dashboard_metrics"])
    original_metrics = dashboard_module._sql_dashboard_metrics
    metrics_calls = []

    def capture_metrics(*args, **kwargs):
        metrics_calls.append(kwargs)
        return original_metrics(*args, **kwargs)

    monkeypatch.setattr("reflect.dashboard_queries._sql_dashboard_metrics", capture_metrics)

    response = TestClient(app).get(
        "/api/data",
        params={
            "agents": "codex",
            "status": "completed",
            "model": "gpt-5.4",
            "range": "7d",
            "tab": "explore",
            "view": "usage",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["unique_sessions"] == 1
    assert [session["id"] for session in payload["sessions"]] == ["sess-sql"]
    assert 'cohort_comparison' not in tabs
    from reflect.session_quality import read_session_quality
    with connect_sqlite(db_path) as conn:
        expected_quality = read_session_quality(conn,{'sess-sql'})['sess-sql']
    assert payload['sessions'][0]['quality_score'] == expected_quality.score
    assert payload['sessions'][0]['quality_rules_fingerprint'] == expected_quality.rules_fingerprint
    assert {item["name"] for item in payload["sessions"][0]["quality_breakdown"]} >= {"Completion", "Efficiency"}
    assert payload["sessions"][0]["quality_breakdown"][0]["inputs"]
    assert len(metrics_calls) == 1

    active = TestClient(app).get("/api/data", params={"agents": "codex", "status": "active"})
    assert active.status_code == 200
    assert active.json()["sqlite"]["tabs"]["usage"]["unique_sessions"] == 0


def test_dashboard_api_session_scope_wins_with_agent_filter(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _add_sql_baseline_session(db_path)
    _add_sql_codex_sibling_session(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get("/api/data", params={"agents": "codex", "session": "sess-sql"})

    assert response.status_code == 200
    payload = response.json()
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["unique_sessions"] == 1
    assert payload["session_list_total"] == 2
    assert [session["id"] for session in payload["sessions"]] == ["sess-codex-2", "sess-sql"]
    assert tabs["activity"]["activity_by_day"] == {"2026-05-01": 3}
    assert "cohort_comparison" not in tabs


def test_selected_usage_builds_only_one_full_session_within_window(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from reflect.views import sessions

    class SnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 5, 3, tzinfo=UTC)

    monkeypatch.setattr("reflect.dashboard_queries.datetime", SnapshotTime)
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _add_sql_codex_sibling_session(db_path)
    _publish_report(db_path)
    original = sessions.select_session_scope
    projections = []

    def observe_projection(conn, **kwargs):
        rows = original(conn, **kwargs)
        projections.append((kwargs.get("ids_only", False), {row["id"] for row in rows}))
        return rows

    monkeypatch.setattr(sessions, "select_session_scope", observe_projection)
    client = TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db_path))
    response = client.get("/api/data", params={
        "session": "sess-sql", "agents": "codex", "range": "7d", "tab": "explore", "view": "usage",
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["sqlite"]["tabs"]["usage"]["unique_sessions"] == 1
    assert payload["session_list_total"] == 2
    assert [session["id"] for session in payload["sessions"]] == ["sess-codex-2", "sess-sql"]
    assert projections == [(True, {"sess-codex-2", "sess-sql"}), (False, {"sess-sql"})]


def test_dashboard_api_scopes_sql_tab_view_models(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get("/api/data", params={"agents": "missing-agent"})

    assert response.status_code == 200
    payload = response.json()
    tabs = payload["sqlite"]["tabs"]
    assert tabs["usage"]["unique_sessions"] == 0
    assert tabs["activity"]["activity_by_day"] == {}
    assert tabs["activity"]["events_by_type"] == {}
    assert tabs["graph"]["graph_dep"]["nodes"] == []
    assert tabs["graph"]["graph_tool_transitions"] == []
    assert tabs["tools"]["tools_by_count"] == {}
    assert tabs["mcp"]["mcp_servers_by_count"] == {}


def test_dashboard_usage_empty_scope_keeps_widget_contracts_empty(tmp_path):
    db_path = tmp_path / "reflect.db"
    _seed_sql_report_db(db_path)
    _publish_report(db_path)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db_path)

    response = TestClient(app).get(
        "/api/data",
        params={
            "agents": "missing-agent",
            "tab": "explore",
            "view": "usage",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    tabs = payload["sqlite"]["tabs"]
    usage = tabs["usage"]
    assert usage["unique_sessions"] == 0
    assert usage["models_by_count"] == {}
    assert usage["events_by_type"] == {}
    assert usage["source_provenance"] == []
    assert usage["agent_cost_over_time"] == []
    assert usage["subagent_types_by_count"] == {}
    assert tabs["activity"]["weekly_trends"] == []
    assert usage["failure_rate_pct"] == 0


def test_packaged_dashboard_serves_social_image(tmp_path):
    data_dir = Path(__file__).resolve().parents[1] / "src" / "reflect" / "data"
    expected = (data_dir / "og-image-v2.png").read_bytes()
    db_path = tmp_path / "unused.db"
    conn = connect_sqlite(db_path)
    try:
        migrate(conn)
    finally:
        conn.close()
    app = build_dashboard_app(docs_dir=data_dir, db_path=db_path)

    response = TestClient(app).get("/og-image-v2.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == expected


def test_reader_uses_native_dialogue_pages_and_revalidates_the_file(tmp_path, monkeypatch):
    import json

    from reflect.conversation_adapters import DEFAULT_CONVERSATION_ADAPTERS

    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    path = tmp_path / "session.jsonl"

    def message(role, text):
        return json.dumps({"type": "response_item", "payload": {"type": "message", "role": role, "content": text}}) + "\n"

    path.write_text(
        message("user", "# AGENTS.md instructions for repo\n<INSTRUCTIONS>rules</INSTRUCTIONS>")
        + message("user", "Start")
        + "".join(message("assistant", str(i)) for i in range(102))
    )
    conn = connect_sqlite(db)
    try:
        conn.execute(
            "UPDATE raw_events SET source_type='native_session', source_id=? WHERE id='raw-trace-prompt-sql'",
            (f"native_session:codex:{path}",),
        )
        conn.commit()
    finally:
        conn.close()
    _publish_report(db)
    client = TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db))
    url = "/api/session/sess-sql?reader_offset="
    assert client.get(url + "-1").status_code == 422
    first = client.get(url + "0").json()
    assert first["reader"] == {"offset": 0, "size": 100, "total": 103, "turn_offset": 0}
    assert first["conversation"][0]["content"] == "Start"
    assert len(first["conversation"]) == 100
    assert "telemetry" not in first and "assessments" not in first
    with monkeypatch.context() as patch:
        patch.setattr(DEFAULT_CONVERSATION_ADAPTERS, "load", lambda *args: pytest.fail("reparsed unchanged file"))
        second = client.get(url + "100").json()
        assert second["reader"]["turn_offset"] == 0
        assert [event["content"] for event in second["conversation"]] == ["99", "100", "101"]
    with path.open("a") as handle:
        handle.write(message("user", "More"))
    assert client.get(url + "100").json()["reader"]["total"] == 104
    path.unlink()
    fallback = client.get(url + "0").json()
    assert "reader" not in fallback and "telemetry" in fallback
