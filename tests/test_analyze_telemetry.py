"""Integration tests: files → TelemetryStats via analyze_telemetry."""

import json
from datetime import datetime

import pytest
from conftest import (
    CLAUDE,
    COPILOT,
    DAY1,
    EXPECTED,
    GEMINI,
    HOUR,
    MCP_CODE_HOST,
    MCP_EDGE,
    MCP_POSTGRES,
    MIN,
    MODEL_CLAUDE,
    make_span,
    wrap_otlp,
)

from reflect.pricing import ModelPricing, PricingTable
from reflect.processing import analyze_telemetry


def test_session_cost_prices_observed_model_and_tier(monkeypatch, tmp_path):
    table = PricingTable({
        "gpt-4o": ModelPricing("gpt-4o", input_cost_per_token=0.01),
        "gpt-4.1": ModelPricing("gpt-4.1", input_cost_per_token=0.02, service_tiers={
            "priority": ModelPricing("gpt-4.1-priority", input_cost_per_token=0.03),
        }),
    }, "cache", 0)
    monkeypatch.setattr("reflect.pricing.load_pricing_table", lambda: table)
    spans = [
        make_span("Stop", agent=COPILOT, model="gpt-4o", session="mixed", input_tokens=100),
        make_span("Stop", agent=COPILOT, model="gpt-4.1", session="mixed", input_tokens=100),
        make_span("Stop", agent=COPILOT, model="gpt-4o", session="mixed", input_tokens=20),
    ]
    spans[1]["attributes"]["gen_ai.response.service_tier"] = "priority"
    spans[2]["attributes"].pop("gen_ai.request.model")
    trace_file = tmp_path / "traces.jsonl"
    trace_file.write_text(wrap_otlp(spans, agent=COPILOT) + "\n", encoding="utf-8")

    stats = analyze_telemetry(tmp_path / "sessions", tmp_path / "spans", trace_file)

    assert stats.session_costs["mixed"]["total_cost_usd"] == pytest.approx(4.2)
    assert stats.session_costs["mixed"]["pricing_source"] == "partial"
    assert stats.model_costs_usd == pytest.approx({"gpt-4o": 1.2, "gpt-4.1": 3.0})


def test_codex_native_usage_wins_with_distinct_telemetry_fallback(monkeypatch, tmp_path):
    model = "gpt-4o"
    session = "codex-mixed"
    when = "2026-05-08T00:42:08.990Z"
    when_ns = int(datetime.fromisoformat(when).timestamp() * 1_000_000_000)
    native = tmp_path / "rollout-codex-mixed.jsonl"
    records = [
        {"type": "session_meta", "payload": {"id": session, "model": model}},
        {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 10},
        }}},
    ]
    native.write_text("".join(json.dumps({"timestamp": when, **row}) + "\n" for row in records))
    sessions = tmp_path / "sessions"
    monkeypatch.setattr("reflect.processing._default_sessions_dir", lambda: sessions)
    monkeypatch.setattr("reflect.parsing._discover_rich_session_files", lambda: [("codex", native)])
    table = PricingTable({
        model: ModelPricing(model, input_cost_per_token=0.01, service_tiers={
            "priority": ModelPricing(f"{model}-priority", input_cost_per_token=0.03),
        }),
    }, "cache", 0)
    monkeypatch.setattr("reflect.pricing.load_pricing_table", lambda: table)

    duplicate = make_span("Usage", agent="codex", model=model, session=session,
                          start_ns=when_ns, duration_ms=0, input_tokens=100, output_tokens=10)
    duplicate["attributes"].update({
        "gen_ai.usage.cache_read.input_tokens": 0,
        "gen_ai.response.service_tier": "priority",
        "reflect.usage.grain": "request",
    })
    independent = make_span("Usage", agent="codex", model=model, session=session,
                            start_ns=when_ns + 10_000_000_000, duration_ms=0, input_tokens=20)
    independent["attributes"]["gen_ai.request.id"] = "independent-request"
    overlap = make_span("Stop", agent="codex", model=model, session=session,
                        start_ns=when_ns, duration_ms=0, input_tokens=500)
    tool = make_span("PostToolUse", agent="codex", model=model, session=session, tool="Read")
    trace_file = tmp_path / "traces.jsonl"
    trace_file.write_text(wrap_otlp([duplicate, independent, overlap, tool], agent="codex") + "\n")

    stats = analyze_telemetry(sessions, tmp_path / "spans", trace_file)

    assert stats.total_input_tokens == stats.agents["codex"].total_input_tokens == 120
    assert stats.session_tokens[session]["output"] == 10
    assert stats.session_costs[session]["input_cost_usd"] == pytest.approx(3.2)
    assert stats.tools_by_count["Read"] == 1


class TestAnalyzeOtlpTraces:
    def test_basic_event_count(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "no-sessions", tmp_path / "no-spans", otlp_traces_file)
        assert stats.total_events == EXPECTED["total_spans"]

    def test_session_count(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert len(stats.sessions_seen) == EXPECTED["sessions"]

    def test_agents_detected(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert set(stats.agents.keys()) == EXPECTED["agents"]

    def test_models_detected(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert set(stats.models_by_count.keys()) == EXPECTED["models"]

    def test_mcp_servers_detected(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert set(stats.mcp_servers.keys()) == EXPECTED["mcp_servers"]

    def test_mcp_before_after_counts(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.events_by_type["BeforeMCPExecution"] == EXPECTED["BeforeMCPExecution"]
        assert stats.events_by_type["AfterMCPExecution"] == EXPECTED["AfterMCPExecution"]

    def test_mcp_availability_gap_postgres(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        # Postgres has more befores than afters
        assert stats.mcp_server_before[MCP_POSTGRES] > stats.mcp_server_after[MCP_POSTGRES]

    def test_mcp_availability_gap_edge_provider(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.mcp_server_before[MCP_EDGE] > stats.mcp_server_after[MCP_EDGE]

    def test_subagent_counts(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.events_by_type["SubagentStart"] == EXPECTED["SubagentStart"]
        assert stats.events_by_type["SubagentStop"] == EXPECTED["SubagentStop"]

    def test_days_active(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.days_active == EXPECTED["days_active"]

    def test_date_range(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        # Spans span 3 days: DAY1=2026-03-24, DAY2=2026-03-25, DAY3=2026-03-26
        assert "2026-03-24" in stats.first_event_ts or stats.first_event_ts[:10] <= "2026-03-24"
        assert stats.last_event_ts[:10] >= "2026-03-26"

    def test_token_totals(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.total_input_tokens > 0
        assert stats.total_output_tokens > 0

    def test_shell_commands_tracked(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert "pytest <path> -v --tb=<value>" in stats.shell_commands
        assert "alembic upgrade <arg>" in stats.shell_commands

    def test_tool_durations_tracked(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert "Read" in stats.tool_durations_ms
        assert "Edit" in stats.tool_durations_ms


class TestAnalyzeEmptyInputs:
    def test_no_files_zero_events(self, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", None)
        assert stats.total_events == 0
        assert len(stats.sessions_seen) == 0

    def test_empty_otlp_file(self, empty_otlp_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", empty_otlp_file)
        assert stats.total_events == 0

    def test_single_span(self, single_span_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", single_span_file)
        assert stats.total_events == 1
        assert stats.events_by_type["UserPromptSubmit"] == 1

    def test_session_metadata_last_known_model_fills_blank_session_model(self, tmp_path):
        session_id = "sess-metadata-001"
        sessions_dir = tmp_path / "s"
        sessions_dir.mkdir()
        (sessions_dir / f"{session_id}.json").write_text(
            '{"created_at":"2026-03-29T19:16:44.080251+00:00","ide":"cursor","last_known_model":"claude-4.6-opus-high"}'
        )

        traces = tmp_path / "traces.json"
        span = make_span(
            "UserPromptSubmit",
            session=session_id,
            model="",
            start_ns=DAY1 + 12 * HOUR,
            duration_ms=10,
        )
        span["attributes"].pop("gen_ai.request.model", None)
        traces.write_text(wrap_otlp([span]) + "\n")

        stats = analyze_telemetry(sessions_dir, tmp_path / "sp", traces)
        assert stats.session_models[session_id].most_common(1)[0][0] == "claude-4.6-opus-high"

    def test_session_end_counts_as_completed_session(self, tmp_path):
        session_id = "sess-session-end-only"
        traces = tmp_path / "traces.json"
        traces.write_text(wrap_otlp([
            make_span("SessionStart", session=session_id, start_ns=DAY1 + 9 * HOUR, duration_ms=1),
            make_span("UserPromptSubmit", session=session_id, start_ns=DAY1 + 9 * HOUR + MIN, duration_ms=10),
            make_span("SessionEnd", session=session_id, start_ns=DAY1 + 9 * HOUR + 2 * MIN, duration_ms=1),
        ]) + "\n")

        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", traces)

        assert stats.session_goal_completed[session_id] is True
        assert stats.session_quality_scores[session_id] >= 40


class TestAgentBreakdown:
    def test_claude_session_count(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert len(stats.agents[CLAUDE].sessions_seen) == 2

    def test_copilot_session_count(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert len(stats.agents[COPILOT].sessions_seen) == 2

    def test_gemini_session_count(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert len(stats.agents[GEMINI].sessions_seen) == 2

    def test_claude_model(self, otlp_traces_file, tmp_path):
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        assert stats.agents[CLAUDE].models_by_count.most_common(1)[0][0] == MODEL_CLAUDE

    def test_mcp_cross_agent_code_host(self, otlp_traces_file, tmp_path):
        """Code-host MCP is used by all 3 agents."""
        stats = analyze_telemetry(tmp_path / "s", tmp_path / "sp", otlp_traces_file)
        for agent in [CLAUDE, COPILOT, GEMINI]:
            assert stats.agents[agent].mcp_servers.get(MCP_CODE_HOST, 0) > 0
