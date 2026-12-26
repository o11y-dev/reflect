import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from reflect.store import normalize as normalize_mod
from reflect.store.ingest import ingest_local_spans_file
from reflect.store.migrate import migrate
from reflect.store.normalize import (
    backfill_mcp_calls,
    backfill_tool_call_hashes,
    normalize_pending_raw_events,
    refresh_all_session_statuses,
    repair_telemetry_provenance,
)
from reflect.store.sqlite import connect_sqlite


def _write_spans(path):
    spans = [
        {
            "name": "chat",
            "traceId": "trace-1",
            "spanId": "span-1",
            "parentSpanId": "",
            "start_time_ns": 100,
            "end_time_ns": 200,
            "attributes": {
                "gen_ai.client.name": "claude",
                "gen_ai.client.session_id": "sess-1",
                "gen_ai.operation.name": "chat",
                "gen_ai.request.model": "claude-4.6-opus",
                "gen_ai.usage.input_tokens": 100,
                "gen_ai.usage.output_tokens": 50,
                "gen_ai.client.prompt.text": "Review the graph normalization",
                "gen_ai.client.output": "I will inspect the graph normalizer.",
            },
        },
        {
            "name": "PreToolUse",
            "traceId": "trace-1",
            "spanId": "span-2",
            "parentSpanId": "span-1",
            "start_time_ns": 300,
            "end_time_ns": 500,
            "attributes": {
                "gen_ai.client.name": "claude",
                "gen_ai.client.session_id": "sess-1",
                "gen_ai.client.tool_name": "Read",
                "gen_ai.client.tool.input": '{"path":"src/reflect/core.py"}',
                "gen_ai.client.tool.output": "[redacted file preview]",
            },
        },
        {
            "name": "BeforeMCPExecution",
            "traceId": "trace-1",
            "spanId": "span-3",
            "parentSpanId": "span-2",
            "start_time_ns": 600,
            "end_time_ns": 900,
            "attributes": {
                "gen_ai.client.name": "claude",
                "gen_ai.client.session_id": "sess-1",
                "gen_ai.client.mcp_server": "mcp-github",
                "gen_ai.client.mcp_tool": "get_issue",
            },
        },
    ]
    path.write_text("\n".join(json.dumps(span) for span in spans) + "\n", encoding="utf-8")


def test_pending_batch_uses_ordered_index_after_upgrade(tmp_path):
    from unittest.mock import patch

    from reflect.store.migrate import load_migrations
    from tests.schema_contract import LATEST_SCHEMA_VERSION

    spans = tmp_path / "spans.jsonl"
    _write_spans(spans)
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        previous = [migration for migration in load_migrations() if migration.version < 74]
        with patch("reflect.store.migrate.load_migrations", return_value=previous):
            migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)
        conn.execute("UPDATE raw_events SET observed_at = '2026-01-01T00:00:00+00:00'")
        conn.commit()
        assert migrate(conn) == list(range(74, LATEST_SCHEMA_VERSION + 1))
        statements = []
        conn.set_trace_callback(statements.append)
        assert normalize_pending_raw_events(conn, limit=2, batch_size=1)["processed"] == 2
        conn.set_trace_callback(None)
        query = next(
            sql for sql in statements
            if "WHERE normalized_status = 'pending'" in sql and "ORDER BY observed_at, id" in sql
        )
        plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]
        assert any("idx_raw_events_pending_order" in step for step in plan), plan
        assert not any("TEMP B-TREE" in step for step in plan), plan
        statuses = conn.execute("SELECT normalized_status FROM raw_events ORDER BY id")
        assert [row[0] for row in statuses] == ["ok", "ok", "pending"]
        assert migrate(conn) == []
        assert normalize_pending_raw_events(conn)["processed"] == 1
        assert normalize_pending_raw_events(conn)["processed"] == 0
    finally:
        conn.close()


def test_normalize_pending_raw_events_populates_canonical_tables(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    _write_spans(spans)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_local_spans_file(conn, file_path=spans) == {"inserted": 3, "skipped": 0}
        result = normalize_pending_raw_events(conn)
        second = normalize_pending_raw_events(conn)

        assert result == {"processed": 3, "failed": 0, "skipped": 0}
        assert second == {"processed": 0, "failed": 0, "skipped": 0}
        assert conn.execute("SELECT COUNT(*) FROM raw_events WHERE normalized_status = 'ok'").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 1
        session = conn.execute(
            "SELECT id, input_tokens, output_tokens FROM sessions WHERE id = 'sess-1'"
        ).fetchone()
        assert tuple(session) == ("sess-1", 100, 50)
        assert conn.execute("SELECT COUNT(*) FROM steps WHERE session_id = 'sess-1'").fetchone()[0] == 3
        origins = conn.execute(
            "SELECT DISTINCT origin_kind FROM steps WHERE session_id = 'sess-1'"
        ).fetchall()
        assert origins == [("hook_jsonl",)]
        parent_rows = conn.execute(
            """
            SELECT child.summary, parent.summary
            FROM steps child
            LEFT JOIN steps parent ON parent.id = child.parent_step_id
            WHERE child.session_id = 'sess-1'
            """
        ).fetchall()
        parent_by_summary = {row[0]: row[1] for row in parent_rows}
        assert parent_by_summary == {
            "chat": None,
            "PreToolUse": "chat",
            "BeforeMCPExecution": "PreToolUse",
        }
        llm_call = conn.execute(
            """
            SELECT prompt_hash, response_hash, prompt_preview_redacted, response_preview_redacted
            FROM llm_calls
            """
        ).fetchone()
        assert llm_call[0]
        assert llm_call[1]
        assert llm_call[2] == "Review the graph normalization"
        assert llm_call[3] == "I will inspect the graph normalizer."
        tool_call = conn.execute(
            "SELECT input_hash, output_hash, input_preview_redacted, output_preview_redacted FROM tool_calls"
        ).fetchone()
        assert tuple(tool_call) == (
            hashlib.sha256(b'{"path":"src/reflect/core.py"}').hexdigest(),
            hashlib.sha256(b"[redacted file preview]").hexdigest(),
            '{"path":"src/reflect/core.py"}',
            "[redacted file preview]",
        )
        assert conn.execute("SELECT COUNT(*) FROM mcp_calls").fetchone()[0] == 1
    finally:
        conn.close()


def test_concurrent_normalizers_do_not_process_the_same_pending_events(tmp_path, monkeypatch):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    _write_spans(spans)
    conn = connect_sqlite(db)
    migrate(conn)
    ingest_local_spans_file(conn, file_path=spans)
    conn.close()
    entered = Event()
    release = Event()
    second_started = Event()
    original = normalize_mod._insert_agent

    def pause_first_writer(conn, attrs, timestamp):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return original(conn, attrs, timestamp)

    monkeypatch.setattr(normalize_mod, "_insert_agent", pause_first_writer)

    def run(started=None):
        conn = connect_sqlite(db)
        try:
            if started is not None:
                started.set()
            return normalize_pending_raw_events(conn)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run)
        try:
            assert entered.wait(5)
            second = pool.submit(run, second_started)
            assert second_started.wait(5)
        finally:
            release.set()
        results = [first.result(timeout=5), second.result(timeout=5)]
    assert sorted(r["processed"] for r in results) == [0, 3]
    assert all(r["failed"] == 0 for r in results)


def test_normalization_lock_timeout_leaves_events_retryable(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    _write_spans(spans)
    conn = connect_sqlite(db)
    migrate(conn)
    ingest_local_spans_file(conn, file_path=spans)
    conn.execute("PRAGMA busy_timeout = 10")
    writer = connect_sqlite(db)
    try:
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked") as error:
            normalize_pending_raw_events(conn)
        assert error.value.__context__ is None  # No second failed-status write.
        assert not conn.in_transaction
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE normalized_status = 'pending' "
            "AND normalization_error IS NULL"
        ).fetchone()[0] == 3
        writer.rollback()
        assert normalize_pending_raw_events(conn) == {"processed": 3, "failed": 0, "skipped": 0}
    finally:
        writer.close()
        conn.close()


def test_normalization_store_failure_rolls_back_the_batch(tmp_path, monkeypatch):
    spans = tmp_path / "spans.jsonl"
    _write_spans(spans)
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    ingest_local_spans_file(conn, file_path=spans)
    original = normalize_mod._insert_agent
    calls = 0

    def fail_second(conn, attrs, timestamp):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return original(conn, attrs, timestamp)

    monkeypatch.setattr(normalize_mod, "_insert_agent", fail_second)
    try:
        with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
            normalize_pending_raw_events(conn)
        assert not conn.in_transaction
        assert conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM raw_events WHERE normalized_status = 'pending'"
        ).fetchone()[0] == 3
        monkeypatch.setattr(normalize_mod, "_insert_agent", original)
        assert normalize_pending_raw_events(conn)["processed"] == 3
    finally:
        conn.close()


@pytest.mark.parametrize("agent", ["copilot", "codex"])
def test_normalize_keeps_lifecycle_only_events_out_of_llm_calls(tmp_path, agent):
    spans = tmp_path / f"{agent}-lifecycle.jsonl"
    session_id = f"{agent}-session"
    events = [
        {
            "name": "gen_ai.client.hook.UserPromptSubmit",
            "traceId": "trace-lifecycle",
            "spanId": "prompt",
            "start_time_ns": 100,
            "end_time_ns": 100,
            "attributes": {
                "gen_ai.client.name": agent,
                "gen_ai.client.session_id": session_id,
                "gen_ai.client.hook.event": "UserPromptSubmit",
                "gen_ai.request.model": "gpt-test",
                "gen_ai.client.prompt": "Review the implementation",
            },
        },
        {
            "name": "gen_ai.client.hook.Stop",
            "traceId": "trace-lifecycle",
            "spanId": "stop-without-model",
            "start_time_ns": 200,
            "end_time_ns": 200,
            "attributes": {
                "gen_ai.client.name": agent,
                "gen_ai.client.session_id": session_id,
                "gen_ai.client.hook.event": "Stop",
                "gen_ai.client.output": "Done",
            },
        },
        {
            "name": "gen_ai.client.hook.Stop",
            "traceId": "trace-lifecycle",
            "spanId": "model-response",
            "start_time_ns": 300,
            "end_time_ns": 300,
            "attributes": {
                "gen_ai.client.name": agent,
                "gen_ai.client.session_id": session_id,
                "gen_ai.client.hook.event": "Stop",
                "gen_ai.response.model": "gpt-test",
                "gen_ai.client.output": "Model response",
            },
        },
        {
            "name": "gen_ai.client.hook.SessionEnd",
            "traceId": "trace-lifecycle",
            "spanId": "session-end",
            "start_time_ns": 400,
            "end_time_ns": 400,
            "attributes": {
                "gen_ai.client.name": agent,
                "gen_ai.client.session_id": session_id,
                "gen_ai.client.hook.event": "SessionEnd",
                "gen_ai.usage.input_tokens": 100,
                "gen_ai.usage.output_tokens": 20,
            },
        },
    ]
    spans.write_text(
        "\n".join(json.dumps(event) for event in events) + "\n",
        encoding="utf-8",
    )
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)
        assert normalize_pending_raw_events(conn) == {
            "processed": 4,
            "failed": 0,
            "skipped": 0,
        }

        llm_calls = conn.execute(
            "SELECT operation_name, response_model FROM llm_calls"
        ).fetchall()
        assert {tuple(row) for row in llm_calls} == {
            ("Stop", "gpt-test"),
            ("SessionEnd", None),
        }
        step_type_counts = dict(
            conn.execute("SELECT type, COUNT(*) FROM steps GROUP BY type")
        )
        assert step_type_counts == {
            "conversation_event": 2,
            "llm_call": 2,
        }
        session = conn.execute(
            "SELECT input_tokens, output_tokens, token_provenance FROM sessions"
        ).fetchone()
        assert tuple(session) == (100, 20, "local_telemetry")
    finally:
        conn.close()


def test_normalize_merges_mcp_invocation_and_result_by_logical_call_id(tmp_path):
    spans_path = tmp_path / "mcp-spans.jsonl"
    base_attrs = {
        "gen_ai.client.name": "codex",
        "gen_ai.client.session_id": "mcp-session",
        "gen_ai.tool.call.id": "mcp-call-1",
        "gen_ai.client.mcp_server": "reflect",
        "gen_ai.client.mcp_tool": "reflect_context",
    }
    spans = [
        {
            "name": "BeforeMCPExecution",
            "traceId": "trace-mcp",
            "spanId": "span-mcp-start",
            "start_time_ns": 100,
            "end_time_ns": 100,
            "attributes": {**base_attrs, "gen_ai.client.hook.event": "BeforeMCPExecution"},
        },
        {
            "name": "AfterMCPExecution",
            "traceId": "trace-mcp",
            "spanId": "span-mcp-end",
            "start_time_ns": 100,
            "end_time_ns": 500,
            "attributes": {
                **base_attrs,
                "gen_ai.client.hook.event": "AfterMCPExecution",
                "gen_ai.client.status": "ok",
            },
        },
    ]
    spans_path.write_text(
        "\n".join(json.dumps(span) for span in spans) + "\n",
        encoding="utf-8",
    )
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans_path)
        normalize_pending_raw_events(conn)

        row = conn.execute(
            """
            SELECT tc.logical_call_id, mc.server_name, mc.tool_name,
                   tc.status, tc.duration_ms
            FROM mcp_calls AS mc
            JOIN tool_calls AS tc ON tc.id = mc.tool_call_id
            """
        ).fetchone()
        assert tuple(row) == (
            "mcp-call-1",
            "reflect",
            "reflect_context",
            "ok",
            0,
        )
        assert conn.execute("SELECT COUNT(*) FROM mcp_calls").fetchone()[0] == 1
    finally:
        conn.close()


def test_backfill_tool_call_hashes_repairs_existing_rows_idempotently(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        conn.execute(
            """
            INSERT INTO agents(id, name, created_at, updated_at)
            VALUES ('agent-1', 'codex', '2026-07-01', '2026-07-01')
            """
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('session-1', 'agent-1', '2026-07-01', 'completed', '2026-07-01', '2026-07-01')
            """
        )
        conn.execute(
            """
            INSERT INTO steps(id, session_id, seq, type, started_at, status, raw_attrs_json, created_at, updated_at)
            VALUES ('step-1', 'session-1', 1, 'tool_call', '2026-07-01', 'ok', '{}', '2026-07-01', '2026-07-01')
            """
        )
        conn.execute(
            """
            INSERT INTO tool_calls(
              id, step_id, session_id, tool_name, status,
              input_preview_redacted, output_preview_redacted, raw_attrs_json, created_at, updated_at
            ) VALUES ('tool-1', 'step-1', 'session-1', 'Read', 'ok', 'same input', 'safe output', '{}', '2026-07-01', '2026-07-01')
            """
        )

        assert backfill_tool_call_hashes(conn) == {"updated": 1}
        assert backfill_tool_call_hashes(conn) == {"updated": 0}
        assert conn.execute("SELECT input_hash FROM tool_calls").fetchone()[0] == hashlib.sha256(
            b"same input"
        ).hexdigest()
    finally:
        conn.close()


def test_normalize_derives_session_status_from_hook_outcomes(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    spans_data = [
        {
            "name": "gen_ai.client.hook.PreToolUse",
            "traceId": "trace-status-1",
            "spanId": "span-status-1",
            "start_time_ns": 100,
            "end_time_ns": 200,
            "attributes": {
                "gen_ai.client.name": "cursor",
                "gen_ai.client.session_id": "sess-error",
                "gen_ai.client.tool_name": "Read",
            },
        },
        {
            "name": "gen_ai.client.hook.PostToolUseFailure",
            "traceId": "trace-status-1",
            "spanId": "span-status-2",
            "parentSpanId": "span-status-1",
            "start_time_ns": 300,
            "end_time_ns": 400,
            "attributes": {
                "gen_ai.client.name": "cursor",
                "gen_ai.client.session_id": "sess-error",
                "gen_ai.client.tool_name": "Read",
            },
        },
        {
            "name": "gen_ai.client.hook.SessionEnd",
            "traceId": "trace-status-2",
            "spanId": "span-status-3",
            "start_time_ns": 500,
            "end_time_ns": 600,
            "attributes": {
                "gen_ai.client.name": "codex",
                "gen_ai.client.session_id": "sess-ok",
            },
        },
    ]
    spans.write_text("\n".join(json.dumps(span) for span in spans_data) + "\n", encoding="utf-8")

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        assert ingest_local_spans_file(conn, file_path=spans) == {"inserted": 3, "skipped": 0}
        assert normalize_pending_raw_events(conn) == {"processed": 3, "failed": 0, "skipped": 0}

        statuses = dict(conn.execute("SELECT id, status FROM sessions").fetchall())
        assert statuses == {"sess-error": "error", "sess-ok": "ok"}
        failures = dict(conn.execute("SELECT id, failure_count FROM sessions").fetchall())
        assert failures == {"sess-error": 1, "sess-ok": 0}
        step_statuses = dict(conn.execute("SELECT summary, status FROM steps").fetchall())
        assert step_statuses["gen_ai.client.hook.PostToolUseFailure"] == "error"
        assert step_statuses["gen_ai.client.hook.SessionEnd"] == "ok"
    finally:
        conn.close()


def test_normalize_mcp_call_falls_back_to_tool_input_payload(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    spans.write_text(
        json.dumps(
            {
                "name": "BeforeMCPExecution",
                "traceId": "trace-mcp-fallback",
                "spanId": "span-mcp-fallback",
                "parentSpanId": "",
                "start_time_ns": 100,
                "end_time_ns": 200,
                "attributes": {
                    "gen_ai.client.name": "cursor",
                    "gen_ai.client.session_id": "sess-mcp-fallback",
                    "gen_ai.client.tool_name": "CallMcpTool",
                    "gen_ai.client.tool.input": json.dumps(
                        {"server": "mcp-github", "toolName": "search_code"}
                    ),
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)
        normalize_pending_raw_events(conn)
        mcp_row = conn.execute(
            """
            SELECT mc.server_name, mc.tool_name
            FROM mcp_calls AS mc
            JOIN tool_calls AS tc ON tc.id = mc.tool_call_id
            WHERE tc.session_id = 'sess-mcp-fallback'
            """
        ).fetchone()
        assert tuple(mcp_row) == ("mcp-github", "search_code")
    finally:
        conn.close()


def test_normalize_native_codex_mcp_span_attributes(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    spans.write_text(
        json.dumps(
            {
                "name": "mcp.tools.call",
                "traceId": "trace-native-mcp",
                "spanId": "span-native-mcp",
                "start_time_ns": 100,
                "end_time_ns": 200,
                "attributes": {
                    "gen_ai.client.name": "codex",
                    "gen_ai.client.session_id": "sess-native-mcp",
                    "mcp.server.name": "reflect",
                    "mcp.transport": "stdio",
                    "tool.name": "reflect_context",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)
        normalize_pending_raw_events(conn)
        row = conn.execute(
            "SELECT server_name, tool_name, transport FROM mcp_calls"
        ).fetchone()
        assert tuple(row) == ("reflect", "reflect_context", "stdio")
    finally:
        conn.close()


def test_backfill_mcp_calls_attaches_metadata_to_canonical_tool_call(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        conn.execute(
            """
            INSERT INTO agents(id, name, created_at, updated_at)
            VALUES ('agent-claude', 'claude', '2026-07-19', '2026-07-19')
            """
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('sess-encoded-mcp', 'agent-claude', '2026-07-19T15:01:41+00:00',
                    'ok', '2026-07-19', '2026-07-19')
            """
        )
        attrs_json = json.dumps(
            {
                "gen_ai.client.hook.event": "PostToolUse",
                "gen_ai.client.tool_name": "mcp__reflect__reflect_context",
                "gen_ai.client.tool_use_id": "tool-call-1",
            },
            sort_keys=True,
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              origin_kind, raw_attrs_json, created_at, updated_at
            ) VALUES ('step-hook', 'sess-encoded-mcp', 1, 'tool_call',
                      '2026-07-19T15:01:42.051817+00:00', 'ok', 'PostToolUse',
                      'hook_otlp_trace', ?, '2026-07-19', '2026-07-19')
            """,
            (attrs_json,),
        )
        conn.execute(
            """
            INSERT INTO tool_calls(
              id, step_id, session_id, logical_call_id, tool_name, tool_type,
              status, raw_attrs_json, created_at, updated_at
            ) VALUES ('tool-call-row', 'step-hook', 'sess-encoded-mcp', 'tool-call-1',
                      'mcp__reflect__reflect_context', 'mcp', 'ok', ?,
                      '2026-07-19', '2026-07-19')
            """,
            (attrs_json,),
        )

        changed: set[str] = set()
        assert backfill_mcp_calls(conn, session_ids=set()) == {
            "inserted": 0,
            "skipped_duplicates": 0,
            "updated_status": 0,
        }
        assert conn.execute("SELECT COUNT(*) FROM mcp_calls").fetchone()[0] == 0
        assert backfill_mcp_calls(conn, changed_session_ids=changed) == {
            "inserted": 1,
            "skipped_duplicates": 0,
            "updated_status": 0,
        }
        row = conn.execute(
            """
            SELECT mc.tool_call_id, mc.server_name, mc.tool_name, tc.status
            FROM mcp_calls AS mc
            JOIN tool_calls AS tc ON tc.id = mc.tool_call_id
            """
        ).fetchone()
        assert tuple(row) == ("tool-call-row", "reflect", "reflect_context", "ok")
        assert changed == {"sess-encoded-mcp"}
        from reflect.store.pending_refresh import PendingRefreshState
        pending = PendingRefreshState(conn).capture()
        assert pending.pending_for("graph") == changed
        assert backfill_mcp_calls(conn) == {
            "inserted": 0,
            "skipped_duplicates": 0,
            "updated_status": 0,
        }
        assert PendingRefreshState(conn).capture() == pending
    finally:
        conn.close()


def test_refresh_all_session_statuses_repairs_existing_unknown_rows(tmp_path):
    db = tmp_path / "reflect.db"
    conn = connect_sqlite(db)
    try:
        migrate(conn)
        conn.execute(
            """
            INSERT INTO agents(id, name, raw_json, created_at, updated_at)
            VALUES ('agent-1', 'codex', '{}', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('sess-old', 'agent-1', '2026-01-01T00:00:00+00:00', 'unknown',
                    '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO steps(id, session_id, seq, type, started_at, status, summary, raw_attrs_json, created_at, updated_at)
            VALUES ('step-old', 'sess-old', 0, 'unknown', '2026-01-01T00:00:01+00:00',
                    'ok', 'gen_ai.client.hook.SessionEnd', '{}',
                    '2026-01-01T00:00:01+00:00', '2026-01-01T00:00:01+00:00')
            """
        )

        assert refresh_all_session_statuses(conn) == {"sessions": 1}

        session = conn.execute("SELECT status, failure_count FROM sessions WHERE id = 'sess-old'").fetchone()
        assert tuple(session) == ("ok", 0)
    finally:
        conn.close()


def test_repair_telemetry_provenance_backfills_existing_raw_events_and_steps(tmp_path):
    db = tmp_path / "reflect.db"
    conn = connect_sqlite(db)
    try:
        migrate(conn)
        raw_event_id = "raw-old-native-log"
        step_id = normalize_mod._stable_id("step", raw_event_id)
        attrs = json.dumps(
            {
                "service.name": "claude-code",
                "gen_ai.client.name": "claude",
                "gen_ai.client.hook.event": "Stop",
                "session.id": "sess-old-native-log",
            },
            sort_keys=True,
        )
        conn.execute(
            """
            INSERT INTO raw_events(
              id, source_id, source_type, event_type, trace_id, span_id, parent_span_id,
              session_id, observed_at, received_at, attrs_json, body_json,
              normalized_status, normalization_error, content_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw_event_id,
                "otel-logs.json",
                "otlp_logs_json",
                "gen_ai.client.hook.Stop",
                "",
                "",
                "",
                "sess-old-native-log",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:01+00:00",
                attrs,
                "{}",
                "ok",
                None,
                "hash-old-native-log",
                "2026-01-01T00:00:01+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO agents(id, name, raw_json, created_at, updated_at)
            VALUES ('agent-claude', 'claude', '{}', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, source_kind, source_ref, created_at, updated_at)
            VALUES (
              'sess-old-native-log', 'agent-claude', '2026-01-01T00:00:00+00:00', 'ok',
              'otlp_logs_json', 'otel-logs.json', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, ended_at, duration_ms, status,
              summary, raw_attrs_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                step_id,
                "sess-old-native-log",
                0,
                "llm_call",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:01+00:00",
                1000,
                "ok",
                "gen_ai.client.hook.Stop",
                attrs,
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        conn.commit()

        repaired = repair_telemetry_provenance(conn)

        assert repaired == {"raw_events": 1, "steps": 1}
        raw_row = conn.execute(
            "SELECT origin_kind, attrs_json FROM raw_events WHERE id = ?",
            (raw_event_id,),
        ).fetchone()
        step_row = conn.execute(
            "SELECT origin_kind, raw_attrs_json FROM steps WHERE id = ?",
            (step_id,),
        ).fetchone()
        assert raw_row[0] == "native_otlp_log"
        assert step_row[0] == "native_otlp_log"
        assert json.loads(raw_row[1])["reflect.telemetry.origin"] == "native_otlp_log"
        assert json.loads(step_row[1])["reflect.telemetry.origin"] == "native_otlp_log"
    finally:
        conn.close()


def test_normalize_promotes_memory_and_privacy_attrs(tmp_path):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    span = {
        "name": "MemoryWrite",
        "traceId": "trace-2",
        "spanId": "span-4",
        "start_time_ns": 100,
        "end_time_ns": 200,
        "attributes": {
            "gen_ai.client.session_id": "sess-2",
            "gen_ai.memory.id": "mem-1",
            "gen_ai.memory.scope": "repo",
            "gen_ai.memory.type": "repo_convention",
            "gen_ai.memory.source": "opentelemetry_hook",
            "gen_ai.privacy.finding_type": "secret",
            "gen_ai.privacy.severity": "high",
            "gen_ai.privacy.action_taken": "redacted",
        },
    }
    spans.write_text(json.dumps(span) + "\n", encoding="utf-8")

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)
        assert normalize_pending_raw_events(conn) == {"processed": 1, "failed": 0, "skipped": 0}

        memory = conn.execute("SELECT id, scope, type FROM memories").fetchone()
        assert tuple(memory) == ("mem-1", "repo", "repo_convention")
        finding = conn.execute("SELECT finding_type, severity, action_taken FROM privacy_findings").fetchone()
        assert tuple(finding) == ("secret", "high", "redacted")
    finally:
        conn.close()


def test_normalize_rolls_back_partial_event_on_failure(tmp_path, monkeypatch):
    db = tmp_path / "reflect.db"
    spans = tmp_path / "spans.jsonl"
    span = {
        "name": "PreToolUse",
        "traceId": "trace-3",
        "spanId": "span-5",
        "start_time_ns": 100,
        "end_time_ns": 200,
        "attributes": {
            "gen_ai.client.name": "cursor",
            "gen_ai.client.session_id": "sess-fail",
            "gen_ai.client.tool_name": "Shell",
        },
    }
    spans.write_text(json.dumps(span) + "\n", encoding="utf-8")

    def _raise_after_step_inserted(*_args, **_kwargs):
        raise RuntimeError("forced call insert failure")

    monkeypatch.setattr(normalize_mod, "_insert_call_record", _raise_after_step_inserted)

    conn = connect_sqlite(db)
    try:
        migrate(conn)
        ingest_local_spans_file(conn, file_path=spans)

        assert normalize_pending_raw_events(conn) == {"processed": 0, "failed": 1, "skipped": 0}
        raw = conn.execute(
            "SELECT normalized_status, normalization_error FROM raw_events"
        ).fetchone()
        assert raw[0] == "failed"
        assert "forced call insert failure" in raw[1]
        assert conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0] == 0
    finally:
        conn.close()
