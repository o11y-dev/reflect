import json
from contextlib import closing

import pytest

from reflect.store.cursor_usage import apply_cursor_transcript_usage_estimates
from reflect.store.ingest import (
    AppendOnlyReplayPolicy,
    _complete_jsonl_offset,
    ingest_codex_context_file,
    ingest_local_spans_file,
    ingest_native_session_file,
    ingest_otlp_logs_file,
    ingest_otlp_traces_file,
)
from reflect.store.migrate import migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.rollups import rebuild_rollups
from reflect.store.sqlite import connect_sqlite


def _write_otlp_file(path):
    payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": [{"key": "gen_ai.client.name", "value": {"stringValue": "claude"}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "name": "UserPromptSubmit",
                                "traceId": "t1",
                                "spanId": "s1",
                                "parentSpanId": "",
                                "startTimeUnixNano": "100",
                                "endTimeUnixNano": "200",
                                "attributes": [{"key": "session.id", "value": {"stringValue": "sess-1"}}],
                            }
                        ]
                    }
                ],
            }
        ]
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_codex_trace_file(path, *, attributes):
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "Codex Desktop"}}
                    ]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "name": "FramedRead::poll_next",
                                "traceId": "codex-trace",
                                "spanId": "codex-span",
                                "parentSpanId": "",
                                "startTimeUnixNano": "100",
                                "endTimeUnixNano": "200",
                                "attributes": [
                                    {"key": key, "value": {"stringValue": value}}
                                    for key, value in attributes.items()
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_spans_file(path):
    payload = {
        "name": "PreToolUse",
        "traceId": "t2",
        "spanId": "s2",
        "parentSpanId": "",
        "start_time_ns": 300,
        "end_time_ns": 400,
        "attributes": {
            "gen_ai.client.session_id": "sess-2",
            "gen_ai.client.tool_name": "Read",
        },
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_codex_logs_file(path, *, session_id="codex-sess-1"):
    payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "codex_cli_rs"}}]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": "1000",
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "codex.user_prompt"}},
                                    {"key": "event.timestamp", "value": {"stringValue": "2026-03-24T10:00:01Z"}},
                                    {"key": "conversation.id", "value": {"stringValue": session_id}},
                                    {"key": "model", "value": {"stringValue": "gpt-5.5"}},
                                    {"key": "prompt", "value": {"stringValue": "[REDACTED]"}},
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


@pytest.mark.parametrize("trace_has_usage", [False, True])
def test_codex_response_usage_fills_trace_session_gap_once(tmp_path, trace_has_usage):
    traces = tmp_path / "otel-traces.jsonl"
    logs = tmp_path / "otel-logs.jsonl"
    attributes = {"conversation.id": "codex-sess-1"}
    if trace_has_usage:
        attributes["gen_ai.usage.output_tokens"] = "25"
        attributes["gen_ai.request.model"] = "gpt-5.5"
    _write_codex_trace_file(traces, attributes=attributes)
    _write_codex_logs_file(logs)
    payload = json.loads(logs.read_text())
    records = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    records.append({"attributes": [
        {"key": key, "value": {"stringValue": value}}
        for key, value in {
            "event.name": "codex.sse_event", "event.kind": "response.completed",
            "event.timestamp": "2026-03-24T10:00:02Z", "conversation.id": "codex-sess-1",
            "model": "gpt-5.5", "input_token_count": "100", "cached_token_count": "80",
            "output_token_count": "25",
        }.items()
    ]})
    logs.write_text(json.dumps(payload) + "\n")

    with closing(connect_sqlite(tmp_path / "reflect.db")) as conn:
        migrate(conn)
        ingest_otlp_traces_file(conn, file_path=traces)
        normalize_pending_raw_events(conn)
        assert ingest_otlp_logs_file(conn, file_path=logs)["inserted"] == 1
        normalize_pending_raw_events(conn)
        # Replay a copy at a new path with a different index in the input batch.
        records.pop(0)
        rotated = tmp_path / "otel-logs.rotated.jsonl"
        rotated.write_text(json.dumps(payload) + "\n")
        assert ingest_otlp_logs_file(conn, file_path=rotated)["inserted"] == 0
        assert tuple(conn.execute(
            "SELECT input_tokens, output_tokens, cache_read_tokens FROM sessions WHERE id='codex-sess-1'"
        ).fetchone()) == (20, 25, 80)
        if not trace_has_usage:
            # Later requests from the log source still count after the first
            # enrichment has produced usage in the trace-owned session.
            next_timestamp = next(attr for attr in records[0]["attributes"] if attr["key"] == "event.timestamp")
            next_timestamp["value"]["stringValue"] = "2026-03-24T10:00:03Z"
            rotated.write_text(json.dumps(payload) + "\n")
            assert ingest_otlp_logs_file(conn, file_path=rotated)["inserted"] == 1
            normalize_pending_raw_events(conn)
            assert tuple(conn.execute(
                "SELECT input_tokens, output_tokens, cache_read_tokens FROM sessions WHERE id='codex-sess-1'"
            ).fetchone()) == (40, 50, 160)
            from reflect.preparation_pipeline import reprice_sql_store
            from reflect.pricing import ModelPricing, PricingTable

            prices = PricingTable({"gpt-5.5": ModelPricing("gpt-5.5", 0.001, 0.002, None, 0.0001)}, "cache", 0)
            reprice_sql_store(conn, session_ids={"codex-sess-1"}, pricing_table=prices, aliases={})
            cost = conn.execute("SELECT estimated_cost_usd FROM sessions WHERE id='codex-sess-1'").fetchone()[0]
            assert cost == pytest.approx(0.156)


def _write_claude_logs_file(path):
    payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": "3000",
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "claude_code.api_request"}},
                                    {"key": "event.timestamp", "value": {"stringValue": "2026-05-28T14:47:57Z"}},
                                    {"key": "session.id", "value": {"stringValue": "claude-sess-1"}},
                                    {"key": "model", "value": {"stringValue": "claude-opus-4-6"}},
                                    {"key": "input_tokens", "value": {"stringValue": "9"}},
                                    {"key": "output_tokens", "value": {"stringValue": "7238"}},
                                    {"key": "cache_creation_tokens", "value": {"stringValue": "41530"}},
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_gemini_logs_file(path):
    payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "gemini-cli"}}]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": "2000",
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "gemini_cli.user_prompt"}},
                                    {"key": "event.timestamp", "value": {"stringValue": "2026-03-24T10:00:02Z"}},
                                    {"key": "session.id", "value": {"stringValue": "gemini-sess-1"}},
                                    {"key": "prompt_id", "value": {"stringValue": "prompt-1"}},
                                    {"key": "prompt_length", "value": {"intValue": "42"}},
                                ],
                            },
                            {
                                "timeUnixNano": "3000",
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "gemini_cli.api_response"}},
                                    {"key": "event.timestamp", "value": {"stringValue": "2026-03-24T10:00:04Z"}},
                                    {"key": "session.id", "value": {"stringValue": "gemini-sess-1"}},
                                    {"key": "model", "value": {"stringValue": "gemini-2.5-flash-lite"}},
                                    {"key": "input_token_count", "value": {"intValue": "100"}},
                                    {"key": "output_token_count", "value": {"intValue": "25"}},
                                    {"key": "cached_content_token_count", "value": {"intValue": "12"}},
                                    {"key": "thoughts_token_count", "value": {"intValue": "5"}},
                                    {"key": "duration_ms", "value": {"intValue": "750"}},
                                ],
                            },
                        ]
                    }
                ],
            }
        ]
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_codex_session_file(path):
    records = [
        {
            "timestamp": "2026-05-08T00:42:07.990Z",
            "type": "session_meta",
            "payload": {
                "id": "codex-native-sess-1",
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
                "content": [{"type": "input_text", "text": "inspect native sessions"}],
            },
        },
        {
            "timestamp": "2026-05-08T00:42:16.256Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call-1",
                "arguments": "{\"cmd\":\"git status\"}",
            },
        },
        {
            "timestamp": "2026-05-08T00:42:18.256Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call-1",
                "output": "clean",
            },
        },
        {
            "timestamp": "2026-05-08T00:42:19.256Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 1000,
                        "cached_input_tokens": 250,
                        "output_tokens": 80,
                        "reasoning_output_tokens": 12,
                    }
                },
            },
        },
    ]
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")


def _add_codex_memory_context(path):
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    records.insert(
        1,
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
    )
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )


def _write_cursor_session_file(path):
    records = [
        {
            "role": "user",
            "message": {"content": [{"type": "text", "text": "inspect cursor native tools"}]},
        },
        {
            "role": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "I will inspect the repo."},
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
        },
    ]
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")


def test_ingest_otlp_traces_dedupes(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_traces_file(conn, file_path=otlp)
        second = ingest_otlp_traces_file(conn, file_path=otlp)

        assert first == {"inserted": 1, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 1}

        row = conn.execute("SELECT source_type, event_type, session_id, origin_kind, attrs_json FROM raw_events").fetchone()
        attrs = json.loads(row[4])
        assert row[:4] == ("otlp_traces_json", "UserPromptSubmit", "sess-1", "native_otlp_trace")
        assert attrs["reflect.telemetry.origin"] == "native_otlp_trace"
    finally:
        conn.close()


def test_ingest_skips_codex_runtime_trace(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_codex_trace_file(otlp, attributes={"code.module.name": "h2::codec"})

    conn = connect_sqlite(db)
    try:
        migrate(conn)

        assert ingest_otlp_traces_file(conn, file_path=otlp) == {
            "inserted": 0,
            "skipped": 1,
        }
        assert normalize_pending_raw_events(conn) == {
            "processed": 0,
            "failed": 0,
            "skipped": 0,
        }

        assert conn.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM session_rollups").fetchone()[0] == 0
    finally:
        conn.close()


def test_ingest_links_semantic_codex_trace_by_conversation_id(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_codex_trace_file(
        otlp,
        attributes={
            "conversation.id": "codex-conversation",
            "event.name": "codex.semantic_operation",
        },
    )

    conn = connect_sqlite(db)
    try:
        migrate(conn)

        assert ingest_otlp_traces_file(conn, file_path=otlp) == {
            "inserted": 1,
            "skipped": 0,
        }
        assert normalize_pending_raw_events(conn) == {
            "processed": 1,
            "failed": 0,
            "skipped": 0,
        }

        raw = conn.execute(
            "SELECT normalized_status, session_id, attrs_json FROM raw_events"
        ).fetchone()
        assert raw[:2] == ("ok", "codex-conversation")
        assert "reflect.telemetry.classification" not in json.loads(raw[2])
        assert conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE id = 'codex-conversation'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_incremental_otlp_ingest_reads_only_appended_jsonl_records(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        first_size = otlp.stat().st_size

        payload = json.loads(otlp.read_text(encoding="utf-8"))
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["traceId"] = "t2"
        span["spanId"] = "s2"
        span["attributes"][0]["value"]["stringValue"] = "sess-2"
        appended = (json.dumps(payload) + "\n").encode()
        with otlp.open("ab") as handle:
            handle.write(appended)

        second = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        third = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)

        assert first["mode"] == "full"
        assert first["bytes_read"] == first_size
        assert second["inserted"] == 1
        assert second["skipped"] == 0
        assert second["mode"] == "append"
        assert second["bytes_read"] == len(appended)
        assert second["processed_offset_bytes"] == otlp.stat().st_size
        assert third["mode"] == "unchanged"
        assert third["bytes_read"] == 0
    finally:
        conn.close()


def test_incremental_otlp_ingest_does_not_checkpoint_a_partial_record(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        checkpoint = first["processed_offset_bytes"]

        payload = json.loads(otlp.read_text(encoding="utf-8"))
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["traceId"] = "partial-trace"
        span["spanId"] = "partial-span"
        encoded = json.dumps(payload).encode()
        split_at = len(encoded) // 2
        with otlp.open("ab") as handle:
            handle.write(encoded[:split_at])

        partial = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        assert partial["inserted"] == 0
        assert partial["bytes_read"] == 0
        assert partial["processed_offset_bytes"] == checkpoint
        assert partial["pending_bytes"] == split_at

        with otlp.open("ab") as handle:
            handle.write(encoded[split_at:] + b"\n")
        completed = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        assert completed["inserted"] == 1
        assert completed["mode"] == "append"
        assert completed["bytes_read"] == len(encoded) + 1
    finally:
        conn.close()


def test_otlp_ingest_never_checkpoints_an_initial_partial_record(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)
    encoded = otlp.read_bytes().removesuffix(b"\n")
    split_at = len(encoded) // 2
    otlp.write_bytes(encoded[:split_at])

    conn = connect_sqlite(db)
    try:
        migrate(conn)

        first = ingest_otlp_traces_file(conn, file_path=otlp)
        with otlp.open("ab") as handle:
            handle.write(encoded[split_at:] + b"\n")
        second = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)

        assert first == {"inserted": 0, "skipped": 0}
        assert second["inserted"] == 1
        assert second["mode"] == "full"
        assert second["processed_offset_bytes"] == otlp.stat().st_size
    finally:
        conn.close()


def test_otlp_ingest_accepts_a_complete_record_without_a_final_newline(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)
    otlp.write_bytes(otlp.read_bytes().removesuffix(b"\n"))

    conn = connect_sqlite(db)
    try:
        migrate(conn)

        result = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)

        assert result["inserted"] == 1
        assert result["processed_offset_bytes"] == otlp.stat().st_size
        assert result["pending_bytes"] == 0
    finally:
        conn.close()


def test_complete_jsonl_offset_scans_back_to_the_last_record(tmp_path, monkeypatch):
    otlp = tmp_path / "traces.json"
    complete_record = b'{"complete":true}\n'
    otlp.write_bytes(complete_record + b"x" * 40)
    monkeypatch.setattr("reflect.store.ingest.JSONL_SCAN_CHUNK_BYTES", 8)

    assert _complete_jsonl_offset(otlp, otlp.stat().st_size) == len(complete_record)


def test_incremental_otlp_ingest_falls_back_after_truncation(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)

        payload = json.loads(otlp.read_text(encoding="utf-8"))
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["traceId"] = "replacement-trace"
        span["spanId"] = "replacement-span"
        span["attributes"][0]["value"]["stringValue"] = "replacement-session"
        otlp.write_text(json.dumps(payload) + "\n", encoding="utf-8")

        result = ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)
        assert result["mode"] == "full"
        assert result["inserted"] == 1
        assert result["processed_offset_bytes"] == otlp.stat().st_size
    finally:
        conn.close()


def test_interactive_otlp_ingest_defers_replay_after_truncation(tmp_path):
    db = tmp_path / "reflect.db"
    otlp = tmp_path / "traces.json"
    _write_otlp_file(otlp)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_otlp_traces_file(conn, file_path=otlp, skip_unchanged=True)

        payload = json.loads(otlp.read_text(encoding="utf-8"))
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["traceId"] = "replacement-trace"
        span["spanId"] = "replacement-span"
        span["attributes"][0]["value"]["stringValue"] = "replacement-session"
        otlp.write_text(json.dumps(payload) + "\n", encoding="utf-8")

        result = ingest_otlp_traces_file(
            conn,
            file_path=otlp,
            skip_unchanged=True,
            replay_policy=AppendOnlyReplayPolicy.DEFER,
        )

        assert result == {
            "inserted": 0,
            "skipped": 0,
            "unchanged": 0,
            "mode": "replay_deferred",
            "bytes_read": 0,
            "processed_offset_bytes": 0,
            "pending_bytes": otlp.stat().st_size,
            "replay_required": 1,
        }
        assert conn.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0] == 1
    finally:
        conn.close()


def test_ingest_otlp_logs_normalizes_codex_records(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    _write_codex_logs_file(logs)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_logs_file(conn, file_path=logs)
        second = ingest_otlp_logs_file(conn, file_path=logs)

        assert first == {"inserted": 1, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 1}

        row = conn.execute(
            "SELECT source_type, event_type, session_id, origin_kind, attrs_json FROM raw_events"
        ).fetchone()
        attrs = json.loads(row[4])
        assert row[:4] == ("otlp_logs_json", "gen_ai.client.hook.UserPromptSubmit", "codex-sess-1", "native_otlp_log")
        assert attrs["gen_ai.client.name"] == "codex"
        assert attrs["gen_ai.request.model"] == "gpt-5.5"
        assert attrs["reflect.telemetry.origin"] == "native_otlp_log"
    finally:
        conn.close()


def test_ingest_otlp_logs_normalizes_claude_api_request(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    _write_claude_logs_file(logs)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_logs_file(conn, file_path=logs)

        assert first == {"inserted": 1, "skipped": 0}

        row = conn.execute(
            "SELECT source_type, event_type, session_id, origin_kind, attrs_json FROM raw_events"
        ).fetchone()
        attrs = json.loads(row[4])
        assert row[:4] == ("otlp_logs_json", "gen_ai.client.hook.Usage", "claude-sess-1", "native_otlp_log")
        assert attrs["reflect.turn.terminal"] is False
        assert attrs["gen_ai.client.name"] == "claude"
        assert attrs["gen_ai.request.model"] == "claude-opus-4-6"
        assert attrs["gen_ai.usage.output_tokens"] == 7238
        assert attrs["reflect.telemetry.origin"] == "native_otlp_log"
    finally:
        conn.close()


def test_codex_rollout_keeps_identity_after_archiving(tmp_path, monkeypatch):
    try:
        from compression import zstd
    except ImportError:
        from backports import zstd

    from reflect.conversation_adapters import CodexConversationAdapter
    from reflect.dashboard_sessions import _native_session_path
    from reflect.parsing import _discover_rich_session_files, _native_session_path_matches_id

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    plain = tmp_path / "sessions/rollout-codex-native-sess-1.jsonl"
    plain.parent.mkdir()
    _write_codex_session_file(plain)
    archive = plain.with_suffix(".jsonl.zst")
    archive.write_bytes(zstd.compress(plain.read_bytes()))
    def discover():
        return [path for agent, path in _discover_rich_session_files() if agent == "codex"]

    assert discover() == [plain]
    with closing(connect_sqlite(tmp_path / "archive.db")) as conn:
        migrate(conn)
        ingest_native_session_file(conn, agent="codex", file_path=plain)
        normalize_pending_raw_events(conn)
        initial = conn.execute("SELECT id FROM raw_events ORDER BY id").fetchall()
        plain.unlink()
        assert discover() == [archive]
        assert _native_session_path_matches_id(archive, "codex-native-sess-1")
        assert _native_session_path({"source_kind": "native_session",
                                     "source_ref": f"native_session:codex:{plain}"}) == archive
        assert CodexConversationAdapter().load("", archive).session_id == "codex-native-sess-1"
        result = ingest_native_session_file(conn, agent="codex", file_path=archive)
        assert result["inserted"] == 0
        assert conn.execute("SELECT id FROM raw_events ORDER BY id").fetchall() == initial


def test_ingest_native_codex_session_file(tmp_path):
    db = tmp_path / "reflect.db"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_native_session_file(conn, file_path=session_file, agent="codex")
        second = ingest_native_session_file(conn, file_path=session_file, agent="codex")

        assert first == {"inserted": 6, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 6}

        rows = conn.execute(
            """
            SELECT source_type, event_type, session_id, origin_kind, attrs_json
            FROM raw_events
            ORDER BY observed_at, event_type
            """
        ).fetchall()
        assert {row[0] for row in rows} == {"native_session"}
        assert {row[2] for row in rows} == {"codex-native-sess-1"}
        assert {row[3] for row in rows} == {"native_session"}
        attrs = [json.loads(row[4]) for row in rows]
        assert {attr["gen_ai.client.name"] for attr in attrs} == {"codex"}
        assert any(attr.get("gen_ai.client.tool_name") == "exec_command" for attr in attrs)
        assert any(attr.get("gen_ai.usage.input_tokens") == 750 for attr in attrs)
    finally:
        conn.close()


def test_normalize_codex_context_records_one_artifact_with_session_exposure(tmp_path):
    db = tmp_path / "reflect.db"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_session_file(session_file)
    _add_codex_memory_context(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_codex_context_file(
            conn,
            file_path=session_file,
        ) == {"inserted": 2, "skipped": 0, "unchanged": 0}
        assert normalize_pending_raw_events(conn) == {
            "processed": 2,
            "failed": 0,
            "skipped": 0,
        }

        memory = conn.execute(
            "SELECT id, type, source, content_preview_redacted FROM memories"
        ).fetchone()
        exposure = conn.execute(
            "SELECT memory_id, session_id, source, content_hash FROM context_exposures"
        ).fetchone()
        assert memory[1:] == (
            "codex_memory_summary",
            "codex_session_context",
            "[Codex memory summary]",
        )
        assert exposure[:3] == (memory[0], "codex-native-sess-1", "codex_session_context")
        assert exposure[3]
    finally:
        conn.close()


def test_ingest_native_session_enriches_session_already_created_from_otlp(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_logs_file(logs, session_id="codex-native-sess-1")
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_otlp_logs_file(conn, file_path=logs) == {
            "inserted": 1,
            "skipped": 0,
        }

        result = ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
            skip_existing_sessions=True,
            skip_unchanged=True,
        )

        assert result == {"inserted": 6, "skipped": 0, "unchanged": 0}
        assert conn.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0] == 7
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE source_type = 'native_session'"
        ).fetchone()[0] == 6
        assert normalize_pending_raw_events(conn) == {
            "processed": 7,
            "failed": 0,
            "skipped": 0,
        }
    finally:
        conn.close()


def test_ingest_keeps_codex_context_when_otlp_owns_the_session(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_logs_file(logs, session_id="codex-native-sess-1")
    _write_codex_session_file(session_file)
    _add_codex_memory_context(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_otlp_logs_file(conn, file_path=logs)

        assert ingest_codex_context_file(
            conn,
            file_path=session_file,
        ) == {"inserted": 2, "skipped": 0, "unchanged": 0}
        normalize_pending_raw_events(conn)

        assert conn.execute("SELECT COUNT(*) FROM context_exposures").fetchone()[0] == 1
        assert conn.execute(
            "SELECT source_kind FROM sessions WHERE id = 'codex-native-sess-1'"
        ).fetchone()[0] == "otlp_logs_json"
    finally:
        conn.close()


def test_ingest_native_session_enriches_normalized_otlp_without_tokens(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_logs_file(logs, session_id="codex-native-sess-1")
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_otlp_logs_file(conn, file_path=logs)
        normalize_pending_raw_events(conn)

        result = ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
            skip_existing_sessions=True,
            skip_unchanged=True,
        )
        assert result == {"inserted": 6, "skipped": 0, "unchanged": 0}

        normalize_pending_raw_events(conn)
        row = conn.execute(
            """
            SELECT source_kind, input_tokens, output_tokens, cache_read_tokens
            FROM sessions
            WHERE id = 'codex-native-sess-1'
            """
        ).fetchone()
        assert row == ("native_session", 750, 80, 250)
    finally:
        conn.close()


def test_ingest_native_session_does_not_duplicate_normalized_otlp_tokens(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_logs_file(logs, session_id="codex-native-sess-1")
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_otlp_logs_file(conn, file_path=logs)
        normalize_pending_raw_events(conn)
        conn.execute(
            "UPDATE sessions SET input_tokens = 25 WHERE id = 'codex-native-sess-1'"
        )
        conn.commit()

        result = ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
            skip_existing_sessions=True,
            skip_unchanged=True,
        )
        assert result == {"inserted": 6, "skipped": 0, "unchanged": 0}
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE source_type = 'native_session'"
        ).fetchone()[0] == 6
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE source_type = 'native_session' "
            "AND json_extract(attrs_json, '$.\"reflect.usage.enrichment_only\"') = 1"
        ).fetchone()[0] == 6
    finally:
        conn.close()


def test_ingest_native_session_allows_updates_from_the_owning_file(tmp_path):
    db = tmp_path / "reflect.db"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
            skip_existing_sessions=True,
            skip_unchanged=True,
        ) == {"inserted": 6, "skipped": 0, "unchanged": 0}
        assert normalize_pending_raw_events(conn) == {
            "processed": 6,
            "failed": 0,
            "skipped": 0,
        }
        with session_file.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "timestamp": "2026-05-08T00:42:20.256Z",
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {"type": "input_text", "text": "inspect the appended update"}
                            ],
                        },
                    }
                )
                + "\n"
            )

        result = ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
            skip_existing_sessions=True,
            skip_unchanged=True,
        )

        assert result["replaced_native_events"] == 2
        assert result["inserted"] == 3
        assert result["skipped"] == 4
        assert conn.execute(
            """
            SELECT COUNT(*)
            FROM raw_events
            WHERE event_type = 'gen_ai.client.hook.UserPromptSubmit'
            """
        ).fetchone()[0] == 2
    finally:
        conn.close()


def test_ingest_otlp_logs_skips_session_owned_by_native_file(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    session_file = tmp_path / "rollout-codex-native-sess-1.jsonl"
    _write_codex_logs_file(logs, session_id="codex-native-sess-1")
    _write_codex_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_native_session_file(
            conn,
            file_path=session_file,
            agent="codex",
        ) == {"inserted": 6, "skipped": 0}
        assert normalize_pending_raw_events(conn) == {
            "processed": 6,
            "failed": 0,
            "skipped": 0,
        }

        result = ingest_otlp_logs_file(conn, file_path=logs)

        assert result == {"inserted": 0, "skipped": 1}
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE source_type = 'otlp_logs_json'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_ingest_native_cursor_session_file_extracts_tool_and_mcp_calls(tmp_path):
    db = tmp_path / "reflect.db"
    session_file = tmp_path / "cursor-native-sess-1.jsonl"
    _write_cursor_session_file(session_file)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_native_session_file(conn, file_path=session_file, agent="cursor")
        second = ingest_native_session_file(conn, file_path=session_file, agent="cursor")

        assert first == {"inserted": 6, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 6}

        assert normalize_pending_raw_events(conn) == {"processed": 6, "failed": 0, "skipped": 0}
        assert apply_cursor_transcript_usage_estimates(conn, [session_file]) == {
            "updated": 1,
            "skipped": 0,
            "missing": 0,
            "session_ids": ["cursor-native-sess-1"],
        }
        assert rebuild_rollups(conn) == {"session_rollups": 1, "daily_rollups": 1, "tool_rollups": 2}
        rollup = conn.execute(
            """
            SELECT agent, input_tokens, output_tokens, total_cost
            FROM session_rollups
            WHERE session_id = 'cursor-native-sess-1'
            """
        ).fetchone()
        assert rollup[0] == "cursor"
        assert rollup[1] > 0
        assert rollup[2] > 0
        assert rollup[3] == 0
        raw_attrs = conn.execute(
            """
            SELECT attrs_json
            FROM raw_events
            WHERE source_id = ?
            ORDER BY event_type
            """,
            (f"native_session:cursor:{session_file}",),
        ).fetchall()
        assert raw_attrs
        assert all("estimated_cursor_transcript" not in row[0] for row in raw_attrs)
        assert all("gen_ai.usage.input_tokens" not in row[0] for row in raw_attrs)
        llm_rows = conn.execute(
            """
            SELECT input_tokens, output_tokens, raw_attrs_json
            FROM llm_calls
            WHERE session_id = 'cursor-native-sess-1'
            ORDER BY operation_name
            """
        ).fetchall()
        assert not any(row[0] > 0 for row in llm_rows)
        assert not any(row[1] > 0 for row in llm_rows)
        assert not any("estimated_cursor_transcript" in row[2] for row in llm_rows)
        token_step = conn.execute(
            """
            SELECT type, summary, raw_attrs_json
            FROM steps
            WHERE session_id = 'cursor-native-sess-1'
              AND type = 'token_estimate'
            """
        ).fetchone()
        assert token_step[0] == "token_estimate"
        assert token_step[1] == "cursor.transcript.token_estimate"
        assert "estimated_cursor_transcript" in token_step[2]
        tool = conn.execute(
            """
            SELECT tool_name, input_preview_redacted
            FROM tool_calls
            WHERE tool_name = 'Shell'
            """
        ).fetchone()
        assert tool[0] == "Shell"
        assert "git status --short" in tool[1]
        mcp = conn.execute(
            """
            SELECT server_name, tool_name
            FROM mcp_calls
            WHERE server_name = 'jira'
            """
        ).fetchone()
        assert tuple(mcp) == ("jira", "search")
    finally:
        conn.close()


def test_ingest_file_can_skip_unchanged_source_without_parsing(tmp_path, monkeypatch):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    _write_spans_file(spans)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_local_spans_file(conn, file_path=spans, skip_unchanged=True)

        def fail_if_parsed(_path):
            raise AssertionError("unchanged source should not be parsed")

        monkeypatch.setattr("reflect.store.ingest._load_json_lines", fail_if_parsed)
        second = ingest_local_spans_file(conn, file_path=spans, skip_unchanged=True)

        assert first == {"inserted": 1, "skipped": 0, "unchanged": 0}
        assert second == {"inserted": 0, "skipped": 0, "unchanged": 1}
    finally:
        conn.close()


def test_ingest_otlp_logs_normalizes_gemini_records(tmp_path):
    db = tmp_path / "reflect.db"
    logs = tmp_path / "otel-logs.json"
    _write_gemini_logs_file(logs)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_otlp_logs_file(conn, file_path=logs)
        second = ingest_otlp_logs_file(conn, file_path=logs)

        assert first == {"inserted": 2, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 2}

        rows = conn.execute(
            """
            SELECT source_type, event_type, session_id, attrs_json
            FROM raw_events
            ORDER BY observed_at, event_type
            """
        ).fetchall()
        assert [row[1] for row in rows] == [
            "gen_ai.client.hook.UserPromptSubmit",
            "gen_ai.client.hook.Stop",
        ]
        attrs = [json.loads(row[3]) for row in rows]
        assert {row[2] for row in rows} == {"gemini-sess-1"}
        assert {attr["gen_ai.client.name"] for attr in attrs} == {"gemini"}
        assert attrs[1]["gen_ai.request.model"] == "gemini-2.5-flash-lite"
        assert attrs[1]["gen_ai.usage.input_tokens"] == 100
        assert attrs[1]["gen_ai.usage.output_tokens"] == 25
        assert attrs[1]["gen_ai.usage.cache_read.input_tokens"] == 12

        assert normalize_pending_raw_events(conn) == {"processed": 2, "failed": 0, "skipped": 0}
        assert rebuild_rollups(conn) == {"session_rollups": 1, "daily_rollups": 1, "tool_rollups": 0}
        session = conn.execute(
            """
            SELECT sr.agent, sr.prompt_count, sr.input_tokens, sr.output_tokens, sr.cache_read_tokens
            FROM session_rollups sr
            WHERE sr.session_id = 'gemini-sess-1'
            """
        ).fetchone()
        assert tuple(session) == ("gemini", 1, 100, 25, 12)
        llm_call = conn.execute(
            "SELECT provider, response_model FROM llm_calls WHERE response_model IS NOT NULL"
        ).fetchone()
        assert tuple(llm_call) == ("google", "gemini-2.5-flash-lite")
    finally:
        conn.close()


def test_ingest_local_spans_dedupes(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    _write_spans_file(spans)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        first = ingest_local_spans_file(conn, file_path=spans)
        second = ingest_local_spans_file(conn, file_path=spans)

        assert first == {"inserted": 1, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 1}

        row = conn.execute(
            "SELECT source_type, event_type, session_id, attrs_json FROM raw_events"
        ).fetchone()
        assert row[:3] == ("local_spans_jsonl", "PreToolUse", "sess-2")
        assert json.loads(row[3])["gen_ai.client.tool_name"] == "Read"
    finally:
        conn.close()


def test_native_decoder_upgrade_repairs_dropped_mcp_namespace(tmp_path, monkeypatch):
    import reflect.parsing as parsing
    import reflect.store.ingest as ingestion
    path = tmp_path / 'namespace.jsonl'
    path.write_text('\n'.join(json.dumps(record) for record in [
        {'type':'session_meta','payload':{'id':'namespace-session'},'timestamp':'2026-11-01T00:00:00Z'},
        {'type':'response_item','payload':{'type':'function_call','name':'js','namespace':'mcp__cua_repl','call_id':'call1','arguments':'{}'},'timestamp':'2026-11-01T00:00:01Z'},
        {'type':'response_item','payload':{'type':'function_call_output','call_id':'call1','output':'ok'},'timestamp':'2026-11-01T00:00:02Z'},
    ]))
    conn = connect_sqlite(tmp_path / 'db.sqlite')
    try:
        migrate(conn)
        with monkeypatch.context() as old:
            old.setattr(ingestion, 'NATIVE_DECODER_VERSION', 4)
            old.setattr(parsing, 'qualify_mcp_tool_name', lambda name, namespace: name)
            ingest_native_session_file(conn, file_path=path, agent='codex', skip_unchanged=True)
            normalize_pending_raw_events(conn)
        assert conn.execute('SELECT COUNT(*) FROM mcp_calls').fetchone()[0] == 0
        repaired = ingest_native_session_file(conn, file_path=path, agent='codex', skip_unchanged=True)
        assert repaired['replaced_native_events'] > 0
        normalize_pending_raw_events(conn)
        assert [row[0] for row in conn.execute('SELECT tool_name FROM tool_calls')] == ['mcp__cua_repl__js']
        assert tuple(conn.execute('SELECT server_name,tool_name FROM mcp_calls').fetchone()) == ('cua_repl', 'js')
        assert ingest_native_session_file(conn, file_path=path, agent='codex', skip_unchanged=True)['unchanged'] == 1
    finally:
        conn.close()
