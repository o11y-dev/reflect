"""Tests for OTLP parsing functions."""
import json
from pathlib import Path

import pytest
from conftest import DAY1, HOUR, make_span, wrap_otlp

from reflect.context_artifacts import context_artifact_id
from reflect.parsing import (
    _discover_rich_session_files,
    _flatten_otlp_attributes,
    _infer_otlp_logs_file,
    _iter_claude_log_spans,
    _iter_claude_session_spans,
    _iter_codex_context_spans,
    _iter_codex_log_spans,
    _iter_codex_session_spans,
    _iter_copilot_session_spans,
    _iter_cursor_session_spans,
    _iter_gemini_session_spans,
    _load_codex_default_model,
    _load_json_lines,
    _load_otlp_logs,
    _load_otlp_traces,
)


def test_native_session_discovery_uses_isolated_agent_homes(tmp_path, monkeypatch):
    homes = {
        "CODEX_HOME": tmp_path / "codex",
        "COPILOT_HOME": tmp_path / "copilot",
        "CURSOR_HOME": tmp_path / "cursor",
        "CLAUDE_HOME": tmp_path / "claude",
        "GEMINI_DIR": tmp_path / "gemini",
        "OPENCODE_HOME": tmp_path / "opencode",
    }
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.delenv("GEMINI_HOME", raising=False)
    for name, path in homes.items():
        monkeypatch.setenv(name, str(path))

    expected = {
        ("codex", homes["CODEX_HOME"] / "sessions" / "2026" / "rollout.jsonl"),
        ("copilot", homes["COPILOT_HOME"] / "session-state" / "run" / "events.jsonl"),
        (
            "cursor",
            homes["CURSOR_HOME"]
            / "projects"
            / "repo"
            / "agent-transcripts"
            / "run"
            / "events.jsonl",
        ),
        ("claude", homes["CLAUDE_HOME"] / "projects" / "repo" / "session.jsonl"),
        (
            "gemini",
            homes["GEMINI_DIR"] / "tmp" / "repo" / "chats" / "session-run.json",
        ),
        ("opencode", homes["OPENCODE_HOME"] / "opencode.db"),
    }
    for _agent, path in expected:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    assert set(_discover_rich_session_files()) == expected


def test_codex_default_model_uses_configured_home(tmp_path, monkeypatch):
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text('model = "gpt-5.6"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    assert _load_codex_default_model() == "gpt-5.6"


def test_explicit_otlp_traces_do_not_fall_back_to_global_logs(
    tmp_path,
    monkeypatch,
) -> None:
    reflect_home = tmp_path / ".reflect"
    default_logs = reflect_home / "state" / "otlp" / "otel-logs.active.jsonl"
    default_logs.parent.mkdir(parents=True)
    default_logs.write_text("{}\n", encoding="utf-8")
    explicit_traces = tmp_path / "fixture" / "otel-traces.json"
    explicit_traces.parent.mkdir()
    explicit_traces.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr("reflect.parsing.REFLECT_HOME", reflect_home)

    assert _infer_otlp_logs_file(explicit_traces) is None


class TestFlattenOtlpAttributes:
    def test_string_value(self):
        attrs = [{"key": "foo", "value": {"stringValue": "bar"}}]
        assert _flatten_otlp_attributes(attrs) == {"foo": "bar"}

    def test_int_value(self):
        attrs = [{"key": "n", "value": {"intValue": "42"}}]
        result = _flatten_otlp_attributes(attrs)
        assert result["n"] == 42
        assert isinstance(result["n"], int)

    def test_double_value(self):
        attrs = [{"key": "d", "value": {"doubleValue": 3.14}}]
        result = _flatten_otlp_attributes(attrs)
        assert result["d"] == pytest.approx(3.14)

    def test_bool_value(self):
        attrs = [{"key": "flag", "value": {"boolValue": True}}]
        assert _flatten_otlp_attributes(attrs) == {"flag": True}

    def test_array_value(self):
        arr = {"values": [{"stringValue": "a"}, {"stringValue": "b"}]}
        attrs = [{"key": "tags", "value": {"arrayValue": arr}}]
        result = _flatten_otlp_attributes(attrs)
        assert result["tags"] == arr

    def test_empty_list(self):
        assert _flatten_otlp_attributes([]) == {}

    def test_multiple_attrs(self):
        attrs = [
            {"key": "a", "value": {"stringValue": "x"}},
            {"key": "b", "value": {"intValue": "7"}},
        ]
        result = _flatten_otlp_attributes(attrs)
        assert result == {"a": "x", "b": 7}

    def test_missing_key_skipped(self):
        attrs = [{"value": {"stringValue": "orphan"}}]
        result = _flatten_otlp_attributes(attrs)
        assert "" in result or result == {}  # key defaults to ""

    def test_unknown_value_type_skipped(self):
        attrs = [{"key": "x", "value": {"unknownType": "foo"}}]
        result = _flatten_otlp_attributes(attrs)
        assert "x" not in result


class TestLoadOtlpTraces:
    def test_single_span(self, tmp_path):
        spans = [make_span("UserPromptSubmit")]
        p = tmp_path / "traces.json"
        p.write_text(wrap_otlp(spans) + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 1
        assert result[0]["attributes"]["gen_ai.client.hook.event"] == "UserPromptSubmit"

    def test_multiple_spans(self, tmp_path):
        spans = [
            make_span("UserPromptSubmit"),
            make_span("PreToolUse", tool="Read"),
            make_span("Stop"),
        ]
        p = tmp_path / "traces.json"
        p.write_text(wrap_otlp(spans) + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 3

    def test_multiple_lines(self, tmp_path):
        line1 = wrap_otlp([make_span("UserPromptSubmit", agent="claude")])
        line2 = wrap_otlp([make_span("PreToolUse", agent="copilot", tool="Grep")],
                          agent="copilot")
        p = tmp_path / "traces.json"
        p.write_text(line1 + "\n" + line2 + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 2

    def test_blank_lines_skipped(self, tmp_path):
        spans = [make_span("Stop")]
        p = tmp_path / "traces.json"
        p.write_text("\n\n" + wrap_otlp(spans) + "\n\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 1

    def test_malformed_json_skipped(self, tmp_path):
        good = wrap_otlp([make_span("Stop")])
        p = tmp_path / "traces.json"
        p.write_text("{{not valid json}}\n" + good + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 1

    def test_resource_attrs_merged(self, tmp_path):
        spans = [make_span("UserPromptSubmit")]
        p = tmp_path / "traces.json"
        p.write_text(wrap_otlp(spans, agent="claude", service="ide-agent") + "\n")
        result = list(_load_otlp_traces(p))
        assert result[0]["attributes"].get("service.name") == "ide-agent"

    def test_low_level_codex_runtime_spans_retained_for_raw_ingestion(self, tmp_path):
        payload = {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "codex_cli_rs"}},
                    ],
                },
                "scopeSpans": [{
                    "spans": [{
                        "traceId": "a" * 32,
                        "spanId": "b" * 16,
                        "name": "FramedRead::poll_next",
                        "startTimeUnixNano": str(DAY1),
                        "endTimeUnixNano": str(DAY1 + 1),
                        "attributes": [
                            {"key": "code.module.name", "value": {"stringValue": "h2::codec"}},
                        ],
                    }],
                }],
            }],
        }
        p = tmp_path / "traces.json"
        p.write_text(json.dumps(payload) + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 1
        assert result[0]["name"] == "FramedRead::poll_next"
        assert result[0]["attributes"]["code.module.name"] == "h2::codec"

    def test_low_level_codex_desktop_runtime_spans_retained_for_raw_ingestion(self, tmp_path):
        payload = {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "Codex Desktop"}},
                    ],
                },
                "scopeSpans": [{
                    "spans": [{
                        "traceId": "a" * 32,
                        "spanId": "b" * 16,
                        "name": "FramedRead::poll_next",
                        "startTimeUnixNano": str(DAY1),
                        "endTimeUnixNano": str(DAY1 + 1),
                        "attributes": [
                            {"key": "code.module.name", "value": {"stringValue": "h2::codec"}},
                        ],
                    }],
                }],
            }],
        }
        p = tmp_path / "traces.json"
        p.write_text(json.dumps(payload) + "\n")
        result = list(_load_otlp_traces(p))
        assert len(result) == 1
        assert result[0]["name"] == "FramedRead::poll_next"
        assert result[0]["attributes"]["service.name"] == "Codex Desktop"

    def test_start_end_time_ns(self, tmp_path):
        span = make_span("UserPromptSubmit", start_ns=DAY1 + 5*HOUR, duration_ms=100)
        p = tmp_path / "traces.json"
        p.write_text(wrap_otlp([span]) + "\n")
        result = list(_load_otlp_traces(p))
        assert result[0]["start_time_ns"] == DAY1 + 5*HOUR
        assert result[0]["end_time_ns"] == DAY1 + 5*HOUR + 100_000_000

    def test_empty_file(self, tmp_path):
        p = tmp_path / "empty.json"
        p.write_text("")
        assert list(_load_otlp_traces(p)) == []


class TestCodexOtlpLogs:
    def _write_logs(self, tmp_path, records, *, service="codex_cli_rs"):
        p = tmp_path / "otel-logs.json"
        p.write_text(json.dumps({
            "resourceLogs": [{
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": service}},
                    ],
                },
                "scopeLogs": [{
                    "logRecords": records,
                }],
            }],
        }) + "\n")
        return p

    def _record(self, attrs):
        return {
            "timeUnixNano": str(DAY1),
            "attributes": [
                {"key": key, "value": {"boolValue": value}}
                if isinstance(value, bool)
                else {"key": key, "value": {"stringValue": str(value)}}
                for key, value in attrs.items()
            ],
        }

    def test_codex_log_events_normalize_to_agent_spans(self, tmp_path):
        p = self._write_logs(tmp_path, [
            self._record({
                "event.name": "codex.conversation_starts",
                "event.timestamp": "2026-03-24T10:00:00Z",
                "conversation.id": "codex-session-1",
                "model": "gpt-5.5",
                "slug": "gpt-5.5",
            }),
            self._record({
                "event.name": "codex.user_prompt",
                "event.timestamp": "2026-03-24T10:00:01Z",
                "conversation.id": "codex-session-1",
                "model": "gpt-5.5",
                "prompt": "[REDACTED]",
            }),
        ])

        spans = list(_iter_codex_log_spans(_load_otlp_logs(p)))

        assert [s["attributes"]["gen_ai.client.hook.event"] for s in spans] == [
            "SessionStart",
            "UserPromptSubmit",
        ]
        assert {s["attributes"]["gen_ai.client.name"] for s in spans} == {"codex"}
        assert spans[0]["attributes"]["gen_ai.client.session_id"] == "codex-session-1"
        assert spans[0]["attributes"]["gen_ai.request.model"] == "gpt-5.5"

    def test_codex_desktop_log_events_preserve_conversation_id(self, tmp_path):
        p = self._write_logs(
            tmp_path,
            [
                self._record({
                    "event.name": "codex.conversation_starts",
                    "event.timestamp": "2026-07-26T11:52:46Z",
                    "conversation.id": "codex-desktop-session",
                    "model": "gpt-5.6-sol",
                }),
            ],
            service="Codex Desktop",
        )

        spans = list(_iter_codex_log_spans(_load_otlp_logs(p)))

        assert len(spans) == 1
        assert spans[0]["attributes"]["gen_ai.client.session_id"] == "codex-desktop-session"
        assert spans[0]["attributes"]["reflect.telemetry.origin"] == "native_otlp_log"

    def test_codex_log_tool_and_token_events_normalize(self, tmp_path):
        p = self._write_logs(tmp_path, [
            self._record({
                "event.name": "codex.tool_decision",
                "event.timestamp": "2026-03-24T10:00:02Z",
                "conversation.id": "codex-session-1",
                "model": "gpt-5.5",
                "tool_name": "exec_command",
                "call_id": "call-1",
                "decision": "approved",
                "source": "Config",
            }),
            self._record({
                "event.name": "codex.tool_result",
                "event.timestamp": "2026-03-24T10:00:03Z",
                "conversation.id": "codex-session-1",
                "model": "gpt-5.5",
                "tool_name": "exec_command",
                "call_id": "call-1",
                "duration_ms": "200",
                "success": "true",
                "arguments": "{\"cmd\":\"git status\"}",
            }),
            self._record({
                "event.name": "codex.sse_event",
                "event.kind": "response.completed",
                "event.timestamp": "2026-03-24T10:00:04Z",
                "conversation.id": "codex-session-1",
                "model": "gpt-5.5",
                "input_token_count": "1000",
                "cached_token_count": "250",
                "output_token_count": "80",
                "service_tier": "priority",
            }),
        ])

        spans = list(_iter_codex_log_spans(_load_otlp_logs(p)))

        assert [s["attributes"]["gen_ai.client.hook.event"] for s in spans] == [
            "PreToolUse",
            "PostToolUse",
            "Usage",
        ]
        assert spans[0]["attributes"]["gen_ai.client.tool_name"] == "exec_command"
        assert spans[1]["end_time_ns"] - spans[1]["start_time_ns"] == 200_000_000
        assert spans[2]["attributes"]["gen_ai.usage.input_tokens"] == 750
        assert spans[2]["attributes"]["gen_ai.usage.cache_read.input_tokens"] == 250
        assert spans[2]["attributes"]["gen_ai.usage.output_tokens"] == 80
        assert spans[2]["attributes"]["gen_ai.response.service_tier"] == "priority"


class TestClaudeOtlpLogs:
    def test_claude_api_request_normalizes_model_tokens_and_cost(self, tmp_path):
        p = tmp_path / "otel-logs.json"
        p.write_text(json.dumps({
            "resourceLogs": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
                "scopeLogs": [{
                    "logRecords": [{
                        "timeUnixNano": "3000",
                        "attributes": [
                            {"key": "event.name", "value": {"stringValue": "claude_code.api_request"}},
                            {"key": "event.timestamp", "value": {"stringValue": "2026-05-28T14:47:57Z"}},
                            {"key": "session.id", "value": {"stringValue": "claude-sess-1"}},
                            {"key": "model", "value": {"stringValue": "claude-opus-4-6"}},
                            {"key": "input_tokens", "value": {"stringValue": "9"}},
                            {"key": "output_tokens", "value": {"stringValue": "7238"}},
                            {"key": "cache_read_tokens", "value": {"stringValue": "0"}},
                            {"key": "cache_creation_tokens", "value": {"stringValue": "41530"}},
                            {"key": "cost_usd", "value": {"stringValue": "0.4405575"}},
                            {"key": "duration_ms", "value": {"stringValue": "135933"}},
                        ],
                    }]
                }],
            }]
        }) + "\n")

        spans = list(_iter_claude_log_spans(_load_otlp_logs(p)))

        assert len(spans) == 1
        attrs = spans[0]["attributes"]
        assert attrs["gen_ai.client.name"] == "claude"
        assert attrs["gen_ai.request.model"] == "claude-opus-4-6"
        assert attrs["gen_ai.usage.input_tokens"] == 9
        assert attrs["gen_ai.usage.output_tokens"] == 7238
        assert attrs["gen_ai.usage.cache_creation.input_tokens"] == 41530
        assert attrs["gen_ai.usage.cost_usd"] == "0.4405575"


class TestCursorNativeSessions:
    def test_cursor_tool_use_content_blocks_normalize_to_tool_spans(self, tmp_path):
        session = tmp_path / "cursor-session-1.jsonl"
        session.write_text(
            "\n".join([
                json.dumps({
                    "role": "user",
                    "message": {"content": [{"type": "text", "text": "inspect the repo"}]},
                }),
                json.dumps({
                    "role": "assistant",
                    "message": {
                        "content": [
                            {"type": "text", "text": "I will inspect it."},
                            {
                                "type": "tool_use",
                                "name": "Shell",
                                "input": {"command": "git status --short", "description": "check status"},
                            },
                            {
                                "type": "tool_use",
                                "name": "CallMcpTool",
                                "input": {"server": "jira", "toolName": "search", "arguments": {"jql": "project = O11Y"}},
                            },
                        ],
                    },
                }),
            ])
            + "\n",
            encoding="utf-8",
        )

        spans = list(_iter_cursor_session_spans(session))
        tool_spans = [span for span in spans if span["attributes"].get("gen_ai.client.hook.event") == "PreToolUse"]
        user_span = next(
            span for span in spans
            if span["attributes"].get("gen_ai.client.hook.event") == "UserPromptSubmit"
        )
        assistant_span = next(
            span for span in spans
            if span["attributes"].get("gen_ai.client.hook.event") == "AssistantMessage"
        )

        assert [span["attributes"]["gen_ai.client.tool_name"] for span in tool_spans] == ["Shell", "CallMcpTool"]
        assert "git status --short" in tool_spans[0]["attributes"]["gen_ai.client.tool.input"]
        assert tool_spans[1]["attributes"]["gen_ai.client.mcp_server"] == "jira"
        assert tool_spans[1]["attributes"]["gen_ai.client.mcp_tool"] == "search"
        assert "gen_ai.usage.input_tokens" not in user_span["attributes"]
        assert "gen_ai.usage.output_tokens" not in assistant_span["attributes"]
        assert "reflect.token.source" not in user_span["attributes"]
        assert "reflect.token.estimate_algorithm" not in assistant_span["attributes"]
        assert all(span["start_time_ns"] >= 946_684_800_000_000_000 for span in spans)
        assert all(span["attributes"]["reflect.time.provenance"] == "inferred" for span in spans)


@pytest.mark.parametrize(
    ("agent", "payload", "expected"),
    [
        (
            "claude",
            [{
                "type": "assistant",
                "sessionId": "session-1",
                "timestamp": "2026-05-08T00:42:20.256Z",
                "message": {
                    "content": [{"type": "text", "text": "Claude response"}],
                    "usage": {},
                },
            }],
            "Claude response",
        ),
        (
            "copilot",
            [{
                "type": "assistant.message",
                "timestamp": "2026-05-08T00:42:20.256Z",
                "data": {"content": "Copilot response"},
            }],
            "Copilot response",
        ),
    ],
)
def test_jsonl_native_session_spans_preserve_assistant_output(tmp_path, agent, payload, expected):
    session = tmp_path / f"{agent}.jsonl"
    session.write_text("\n".join(json.dumps(record) for record in payload) + "\n", encoding="utf-8")

    parser = _iter_claude_session_spans if agent == "claude" else _iter_copilot_session_spans
    spans = list(parser(session))
    response = next(
        span for span in spans if span["attributes"].get("gen_ai.client.hook.event") == ("AssistantMessage" if agent == "claude" else "Stop")
    )

    assert response["attributes"]["gen_ai.client.output"] == expected


def test_gemini_native_session_spans_preserve_assistant_output(tmp_path):
    session = tmp_path / "gemini.json"
    session.write_text(
        json.dumps({
            "sessionId": "session-1",
            "messages": [{
                "type": "gemini",
                "timestamp": "2026-05-08T00:42:20.256Z",
                "content": "Gemini response",
                "tokens": {},
            }],
        }),
        encoding="utf-8",
    )

    spans = list(_iter_gemini_session_spans(session))
    response = next(
        span for span in spans if span["attributes"].get("gen_ai.client.hook.event") == "Stop"
    )

    assert response["attributes"]["gen_ai.client.output"] == "Gemini response"


def test_copilot_cumulative_shutdown_usage_preserves_disjoint_model_buckets(tmp_path):
    session = tmp_path / "events.jsonl"
    mini = {
        "usage": {"inputTokens": 119866, "outputTokens": 1131, "cacheReadTokens": 93184, "cacheWriteTokens": 0},
        "totalNanoAiu": 1_234_567_890,
        "requests": {"cost": 1.5},
    }
    luna = {"usage": {
        "inputTokens": 8034706, "outputTokens": 64758, "cacheReadTokens": 6966750, "cacheWriteTokens": 1064755,
    }}
    events = [
        {"type": "session.shutdown", "id": "a", "data": {"tokenDetails": {}, "modelMetrics": {"gpt-5.4-mini": mini}}},
        {"type": "session.resume"},
        {"type": "session.shutdown", "id": "b", "data": {
            "tokenDetails": {}, "modelMetrics": {"gpt-5.4-mini": mini, "gpt-5.6-luna": luna},
        }},
    ]
    session.write_text("\n".join(json.dumps(event) for event in events), encoding="utf-8")

    usage = [
        span["attributes"]
        for span in _iter_copilot_session_spans(session)
        if "gen_ai.usage.output_tokens" in span["attributes"]
    ]

    assert [
        (
            attrs["gen_ai.request.model"],
            attrs["gen_ai.usage.input_tokens"],
            attrs["gen_ai.usage.cache_read.input_tokens"],
            attrs["gen_ai.usage.cache_creation.input_tokens"],
        )
        for attrs in usage
    ] == [
        ("gpt-5.4-mini", 26682, 93184, 0),
        ("gpt-5.6-luna", 3201, 6966750, 1064755),
    ]
    assert sum(attrs["gen_ai.usage.input_tokens"] for attrs in usage) == 29883
    assert usage[0]["reflect.copilot.usage.nano_aiu"] == 1_234_567_890
    assert usage[0]["reflect.copilot.usage.premium_requests"] == 1.5
    assert "gen_ai.usage.cost_usd" not in usage[0]
    assert "reflect.copilot.usage.nano_aiu" not in usage[1]


def test_copilot_legacy_shutdown_usage_keeps_distinct_resumes_and_ignores_replays(tmp_path):
    session = tmp_path / "events.jsonl"
    events = []
    for event_id, input_tokens in (("a", 30), ("a", 30), ("b", 20)):
        events.append({
            "type": "session.shutdown",
            "id": event_id,
            "data": {"modelMetrics": {"gpt-4o": {"usage": {
                "inputTokens": input_tokens, "outputTokens": 8, "cacheReadTokens": 5, "cacheWriteTokens": 0,
            }}}},
        })
    session.write_text("\n".join(json.dumps(event) for event in events), encoding="utf-8")

    assert [
        span["attributes"]["gen_ai.usage.input_tokens"]
        for span in _iter_copilot_session_spans(session)
        if "gen_ai.usage.input_tokens" in span["attributes"]
    ] == [25, 15]


class TestCodexSessionFiles:
    def test_codex_session_events_normalize_to_agent_spans(self, tmp_path):
        p = tmp_path / "rollout-2026-05-08T03-40-01-019e0506-efd5-7030-b2d2-6c41433270fb.jsonl"
        records = [
            {
                "timestamp": "2026-05-08T00:42:07.990Z",
                "type": "session_meta",
                "payload": {
                    "id": "019e0506-efd5-7030-b2d2-6c41433270fb",
                    "cwd": "/work/repo",
                    "model": "gpt-5.5",
                    "model_provider": "openai",
                },
            },
            {
                "timestamp": "2026-05-08T00:42:07.992Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "please inspect the tests"}],
                },
            },
            {
                "timestamp": "2026-05-08T00:42:16.256Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "exec_command",
                    "call_id": "call-1",
                    "arguments": "{\"cmd\":\"pytest\"}",
                },
            },
            {
                "timestamp": "2026-05-08T00:42:18.256Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call-1",
                    "output": "passed",
                },
            },
            {
                "timestamp": "2026-05-08T00:42:20.256Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Tests pass."}],
                },
            },
        ]
        p.write_text("\n".join(json.dumps(record) for record in records) + "\n")

        spans = list(_iter_codex_session_spans(p))

        assert [s["attributes"]["gen_ai.client.hook.event"] for s in spans] == [
            "UserPromptSubmit",
            "PreToolUse",
            "PostToolUse",
            "AssistantMessage",
            "SessionStart",
            "SessionEnd",
        ]
        assert {s["attributes"]["gen_ai.client.name"] for s in spans} == {"codex"}
        assert spans[0]["attributes"]["gen_ai.client.session_id"] == "019e0506-efd5-7030-b2d2-6c41433270fb"
        assert spans[0]["attributes"]["gen_ai.client.prompt"] == "please inspect the tests"
        assert spans[1]["attributes"]["gen_ai.client.tool_name"] == "exec_command"
        assert spans[1]["attributes"]["gen_ai.tool.call.id"] == "call-1"
        assert spans[2]["attributes"]["gen_ai.client.tool_use_id"] == "call-1"
        assert spans[3]["attributes"]["gen_ai.client.output"] == "Tests pass."
        assert spans[4]["attributes"]["gen_ai.request.model"] == "gpt-5.5"

    def test_codex_custom_tool_envelope_is_preserved_without_inner_inference(self, tmp_path):
        session = tmp_path / "rollout-custom.jsonl"
        records = [
            {
                "timestamp": "2026-08-03T10:00:00Z",
                "type": "session_meta",
                "payload": {"id": "codex-custom"},
            },
            {
                "timestamp": "2026-08-03T10:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "call_id": "call-custom-1",
                    "input": "await tools.mcp__reflect__reflect_context({})",
                },
            },
            {
                "timestamp": "2026-08-03T10:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call_output",
                    "call_id": "call-custom-1",
                    "output": "ok",
                },
            },
        ]
        session.write_text(
            "\n".join(json.dumps(record) for record in records) + "\n",
            encoding="utf-8",
        )

        spans = list(_iter_codex_session_spans(session))
        tools = [
            span
            for span in spans
            if span["attributes"].get("gen_ai.client.tool_use_id") == "call-custom-1"
        ]

        assert [span["attributes"]["gen_ai.client.tool_name"] for span in tools] == [
            "exec",
            "exec",
        ]
        assert all(
            "gen_ai.client.mcp_server" not in span["attributes"] for span in tools
        )

    def test_codex_session_emits_private_context_exposures(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        workspace = tmp_path / "repo"
        home.mkdir()
        workspace.mkdir()
        monkeypatch.setattr(Path, "home", lambda: home)
        agent_path = workspace / "AGENTS.md"
        p = tmp_path / "rollout-session.jsonl"
        records = [
            {
                "timestamp": "2026-05-08T00:42:07.990Z",
                "type": "session_meta",
                "payload": {"id": "codex-session", "cwd": str(workspace)},
            },
            {
                "timestamp": "2026-05-08T00:42:07.991Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "developer",
                    "content": [{
                        "type": "input_text",
                        "text": "========= MEMORY_SUMMARY BEGINS =========\nprivate memory\n========= MEMORY_SUMMARY ENDS =========",
                    }],
                },
            },
            {
                "timestamp": "2026-05-08T00:42:07.992Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{
                        "type": "input_text",
                        "text": f"# AGENTS.md instructions for {agent_path}\n\n<INSTRUCTIONS>\nprivate instructions\n</INSTRUCTIONS>",
                    }],
                },
            },
        ]
        p.write_text("\n".join(json.dumps(record) for record in records) + "\n")

        spans = list(_iter_codex_context_spans(p))
        exposures = [
            span for span in spans
            if span["attributes"].get("gen_ai.client.hook.event") == "ContextExposure"
        ]

        assert {span["attributes"]["gen_ai.memory.type"] for span in exposures} == {
            "agent_instruction",
            "codex_memory_summary",
        }
        assert {span["attributes"]["gen_ai.memory.id"] for span in exposures} == {
            context_artifact_id(agent_path),
            context_artifact_id(home / ".codex" / "memories" / "memory_summary.md"),
        }
        serialized = json.dumps([span["attributes"] for span in exposures])
        assert "private memory" not in serialized
        assert "private instructions" not in serialized

    def test_codex_session_skips_environment_context_prompts(self, tmp_path):
        p = tmp_path / "rollout-session.jsonl"
        records = [
            {
                "timestamp": "2026-05-08T00:42:07.990Z",
                "type": "session_meta",
                "payload": {"id": "codex-session"},
            },
            {
                "timestamp": "2026-05-08T00:42:07.992Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "<environment_context>\nignored\n</environment_context>"}],
                },
            },
        ]
        p.write_text("\n".join(json.dumps(record) for record in records) + "\n")

        spans = list(_iter_codex_session_spans(p))

        assert [s["attributes"]["gen_ai.client.hook.event"] for s in spans] == [
            "SessionStart",
            "SessionEnd",
        ]

    def test_codex_session_does_not_invent_historical_model_from_config(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "config.toml").write_text('model = "gpt-5.5"\n', encoding="utf-8")
        monkeypatch.setattr(Path, "home", lambda: home)
        p = tmp_path / "rollout-codex-session.jsonl"
        p.write_text(
            "\n".join([
                json.dumps({
                    "timestamp": "2026-05-08T00:42:07.990Z",
                    "type": "session_meta",
                    "payload": {"id": "codex-session", "model_provider": "openai"},
                }),
                json.dumps({
                    "timestamp": "2026-05-08T00:42:08.990Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {
                                "input_tokens": 1000,
                                "cached_input_tokens": 250,
                                "output_tokens": 80,
                            }
                        },
                    },
                }),
            ])
            + "\n"
        )

        spans = list(_iter_codex_session_spans(p))

        token_span = next(span for span in spans if span["attributes"].get("gen_ai.usage.output_tokens") == 80)
        assert "gen_ai.request.model" not in token_span["attributes"]
        assert "gen_ai.request.model_source" not in token_span["attributes"]


class TestLoadJsonLines:
    def test_basic(self, tmp_path):
        p = tmp_path / "spans.jsonl"
        p.write_text(
            json.dumps({"event": "PreToolUse", "tool": "Read"}) + "\n" +
            json.dumps({"event": "Stop"}) + "\n"
        )
        result = list(_load_json_lines(p))
        assert len(result) == 2
        assert result[0]["event"] == "PreToolUse"

    def test_empty_file(self, tmp_path):
        p = tmp_path / "empty.jsonl"
        p.write_text("")
        assert list(_load_json_lines(p)) == []

    def test_blank_lines_skipped(self, tmp_path):
        p = tmp_path / "spans.jsonl"
        p.write_text(
            "\n" +
            json.dumps({"event": "Stop"}) + "\n" +
            "\n"
        )
        result = list(_load_json_lines(p))
        assert len(result) == 1

    def test_non_dict_json_skipped(self, tmp_path):
        p = tmp_path / "spans.jsonl"
        p.write_text(
            json.dumps(["array", "not", "dict"]) + "\n" +
            json.dumps({"event": "Stop"}) + "\n"
        )
        result = list(_load_json_lines(p))
        assert len(result) == 1
        assert result[0]["event"] == "Stop"

    def test_malformed_json_skipped(self, tmp_path):
        p = tmp_path / "spans.jsonl"
        p.write_text(
            "{bad json\n" +
            json.dumps({"event": "Stop"}) + "\n"
        )
        result = list(_load_json_lines(p))
        assert len(result) == 1


def test_codex_mcp_namespace_survives_ingestion_and_conversation(tmp_path):
    from reflect.conversation_adapters import CodexConversationAdapter
    path = tmp_path / 'session.jsonl'
    records = [
        {'type':'session_meta','payload':{'id':'namespace-session'},'timestamp':'2026-11-01T00:00:00Z'},
        {'type':'response_item','payload':{'type':'function_call','name':'js','namespace':'mcp__cua_repl','call_id':'call1','arguments':'{}'},'timestamp':'2026-11-01T00:00:01Z'},
        {'type':'response_item','payload':{'type':'function_call_output','call_id':'call1','output':'ok'},'timestamp':'2026-11-01T00:00:02Z'},
    ]
    path.write_text('\n'.join(json.dumps(record) for record in records))
    spans = list(_iter_codex_session_spans(path))
    tools = [s['attributes'] for s in spans if s['attributes'].get('gen_ai.client.tool_use_id') == 'call1']
    assert len(tools) == 2
    assert {attrs['gen_ai.client.tool_name'] for attrs in tools} == {'mcp__cua_repl__js'}
    assert tools[0]['gen_ai.client.mcp_server'] == 'cua_repl'
    events = CodexConversationAdapter().load('namespace-session', path).events
    assert {e.tool_name for e in events if e.type in {'tool_call','tool_result'}} == {'mcp__cua_repl__js'}
