import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from reflect.improvements.repository import _observation_id
from reflect.improvements.rules import MissingVerificationRule
from reflect.store.migrate import load_migrations, migrate
from reflect.store.sqlite import connect_sqlite


def _apply_migrations_through(conn, version: int) -> None:
    from reflect.improvements.workflow_identity import workflow_identity_from_json

    conn.create_function(
        "reflect_workflow_contract_signature",
        2,
        lambda title, content: workflow_identity_from_json(title, content).contract_signature,
        deterministic=True,
    )
    conn.create_function(
        "reflect_workflow_revision_hash",
        2,
        lambda title, content: workflow_identity_from_json(title, content).revision_hash,
        deterministic=True,
    )
    for migration in load_migrations():
        if migration.version > version:
            break
        conn.executescript(migration.sql)
        conn.execute(
            """
            INSERT OR IGNORE INTO schema_migrations(version, name, applied_at)
            VALUES (?, ?, '2026-07-29T00:00:00+00:00')
            """,
            (migration.version, migration.name),
        )
    conn.commit()


def test_provenance_covering_index_preserves_counts_without_raw_payload_reads(tmp_path):
    from reflect.views.overview import list_source_provenance

    conn = connect_sqlite(tmp_path / "provenance.db")
    try:
        through_40 = [migration for migration in load_migrations() if migration.version <= 40]
        with patch("reflect.store.migrate.load_migrations", return_value=through_40):
            migrate(conn)
        conn.executemany("""INSERT INTO raw_events(id,source_id,source_type,event_type,
            session_id,observed_at,received_at,attrs_json,content_hash,created_at,origin_kind)
            VALUES (?, 'fixture','fixture','event',?,'2026-11-07','2026-11-07',?,?,
                '2026-11-07',?)""", [
            ("one", "selected", json.dumps({"large_output": "x" * 100_000}), "one", "hook"),
            ("two", "selected", "{}", "two", "native"),
            ("three", "other", "{}", "three", "hook"),
        ])
        conn.commit()
        before = list_source_provenance(conn, session_ids={"selected"})
        assert migrate(conn) == [41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert list_source_provenance(conn, session_ids={"selected"}) == before
        plans = conn.execute("""EXPLAIN QUERY PLAN SELECT origin_kind,COUNT(*)
            FROM raw_events WHERE session_id IN (?) GROUP BY origin_kind""", ("selected",)).fetchall()
        assert any("COVERING INDEX idx_raw_events_session_origin" in row[-1] for row in plans)
        assert conn.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0] == 3
        assert migrate(conn) == []
    finally:
        conn.close()


def test_tool_outcome_migration_repairs_retained_results_without_usage_replay(tmp_path):
    from reflect.store.ingest import ingest_local_spans_file
    from reflect.store.normalize import normalize_pending_raw_events
    from reflect.store.rollups import rebuild_rollups, rollup_rebuild_pending

    conn = connect_sqlite(tmp_path / "outcomes.db")
    try:
        _apply_migrations_through(conn, 32)
        events = []
        for sid, output in (
            ("bad", {"isError": True, "content": [{"type": "text", "text": "Disconnected"}]}),
            ("quoted", {"exit_code": 0, "output": "Too many open files (os error 24)"}),
        ):
            for phase in ("PreToolUse", "PostToolUse"):
                events.append({
                    "name": phase, "traceId": sid, "spanId": sid + phase,
                    "start_time_ns": 1791183100000000000, "end_time_ns": 1791183101000000000,
                    "attributes": {
                        "gen_ai.client.name": "copilot", "gen_ai.client.session_id": sid,
                        "gen_ai.client.hook.event": phase, "gen_ai.client.tool_name": "run",
                        "gen_ai.tool.call.id": sid,
                        **({"gen_ai.client.tool.output": json.dumps(output), "gen_ai.usage.input_tokens": 7}
                           if phase == "PostToolUse" else {}),
                    },
                })
        path = tmp_path / "events.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in events))
        ingest_local_spans_file(conn, file_path=path)
        # Seed the historical schema before applying the current derived projections.
        with (
            patch("reflect.store.normalize.refresh_command_projection"),
            patch("reflect.store.normalize.refresh_skill_invocation_names"),
            patch("reflect.store.normalize.TaskRunReconciler.reconcile"),
            patch("reflect.store.normalize.PendingRefreshState.mark"),
            patch("reflect.store.normalize.PendingRefreshState.mark_steps"),
            patch("reflect.store.normalize.PendingRefreshState.capture") as pending_capture,
            patch("reflect.store.normalize.PendingRefreshState.acknowledge"),
            patch("reflect.store.invocations.refresh_invocations"),
            patch("reflect.context_evidence.ContextEvidenceProjector.refresh"),
            patch("reflect.store.git_activity.refresh_git_activity"),
        ):
            pending_capture.return_value.pending_for.return_value = set()
            normalize_pending_raw_events(conn)
        # Simulate the old classifier, retaining original raw attributes/outputs.
        conn.execute("UPDATE steps SET status = 'ok'")
        conn.execute("UPDATE tool_calls SET status = 'ok', error_type = NULL, error_message_redacted = NULL")
        with patch("reflect.store.rollups.refresh_tool_contributions"):
            rebuild_rollups(conn)
        conn.commit()
        before_tokens = conn.execute("SELECT SUM(input_tokens) FROM sessions").fetchone()[0]
        assert migrate(conn) == [33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.execute("SELECT status, failure_count FROM sessions WHERE id='bad'").fetchone() == ("error", 1)
        assert conn.execute("SELECT failure_count FROM sessions WHERE id='quoted'").fetchone()[0] == 0
        assert conn.execute("SELECT status, error_type, error_message_redacted FROM tool_calls WHERE session_id='bad'").fetchone() == ("error", "tool_error", "Disconnected")
        assert conn.execute("SELECT SUM(input_tokens) FROM sessions").fetchone()[0] == before_tokens
        assert normalize_pending_raw_events(conn)["processed"] == 0
        assert rollup_rebuild_pending(conn)
        rebuild_rollups(conn)
        assert not rollup_rebuild_pending(conn)
        assert conn.execute("SELECT error_count FROM session_rollups WHERE session_id='bad'").fetchone()[0] == 1
        assert migrate(conn) == []
    finally:
        conn.close()


def test_migrate_applies_initial_schema(tmp_path):
    db_path = tmp_path / "reflect.db"
    conn = connect_sqlite(db_path)
    try:
        applied = migrate(conn)
        assert applied == [
            1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72
        ]
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "raw_events" in tables
        assert "schema_migrations" in tables
        assert "agents" in tables
        assert "repos" in tables
        assert "workspaces" in tables
        assert "files" in tables
        assert "sessions" in tables
        assert "steps" in tables
        assert "llm_calls" in tables
        assert "tool_calls" in tables
        assert "mcp_calls" in tables
        assert "conversation_facts" in tables
        assert "agent_events" in tables
        assert "specs" in tables
        assert "requirements" in tables
        assert "evidence" in tables
        assert "memories" in tables
        assert "context_exposures" in tables
        assert "privacy_findings" in tables
        assert "session_rollups" in tables
        assert "daily_rollups" in tables
        assert "tool_rollups" in tables
        assert "graph_nodes" in tables
        assert "graph_edges" in tables
        assert "memory_fts" in tables
        assert "memory_candidates" in tables
        assert "source_ingestion_state" in tables
        assert "rule_definitions" in tables
        assert "observations" in tables
        assert "observation_evidence" in tables
        assert "observation_sessions" in tables
        assert "pruned_sessions" in tables
        assert "store_metadata" in tables
        assert "workflow_candidates" in tables
        assert "workflow_versions" in tables
        assert "interventions" in tables
        assert "measurements" in tables
        assert "operator_feedback" in tables
        assert "session_task_archetypes" not in tables
        assert "evaluations" in tables
        assert "loop_patterns" in tables
        assert "loop_occurrences" in tables
        assert "skills" in tables
        assert "skill_versions" in tables
        assert "skill_evidence" in tables
        assert "skill_installations" in tables
        assert "skill_usage" in tables
        assert "skill_measurements" in tables
        assert "mcp_task_runs" in tables
        assert "execution_units" in tables
        assert "execution_unit_steps" in tables
        assert "execution_unit_archetypes" in tables
        assert "change_reviews" in tables
        session_columns = {
            row[1] for row in conn.execute("PRAGMA table_info('sessions')")
        }
        assert "last_observed_at" in session_columns
        assert "token_provenance" in session_columns
        outcome_columns = {
            row[1] for row in conn.execute("PRAGMA table_info('session_outcomes')")
        }
        feedback_columns = {
            row[1] for row in conn.execute("PRAGMA table_info('operator_feedback')")
        }
        assert "pruned_session_id" in outcome_columns
        assert "pruned_session_id" in feedback_columns
        task_run_columns = {
            row[1] for row in conn.execute("PRAGMA table_info('mcp_task_runs')")
        }
        assert "selected_memories_json" in task_run_columns
        assert "memory_exposure_recorded_count" in task_run_columns
        assert {
            "tool_call_id",
            "server_name",
            "tool_name",
        } <= {row[1] for row in conn.execute("PRAGMA table_info('mcp_calls')")}
        assert "status" not in {
            row[1] for row in conn.execute("PRAGMA table_info('mcp_calls')")
        }
        assert "contract_signature" in {
            row[1] for row in conn.execute("PRAGMA table_info('workflow_candidates')")
        }
        assert {
            "decoder_version",
            "record_cursor_time",
            "record_cursor_id",
        } <= {
            row[1] for row in conn.execute("PRAGMA table_info('source_ingestion_state')")
        }
    finally:
        conn.close()


def test_token_provenance_migration_repairs_lifecycle_llm_calls(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 31)
        now = "2026-08-11T10:00:00+00:00"
        conn.executemany(
            """
            INSERT INTO sessions(
              id, started_at, input_tokens, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("local", now, 100, now, now),
                ("estimated", now, 25, now, now),
                ("measured-zero", now, 0, now, now),
                ("missing", now, 0, now, now),
            ],
        )
        steps = [
            (
                "prompt",
                "local",
                0,
                "llm_call",
                "UserPromptSubmit",
                '{"gen_ai.client.hook.event":"UserPromptSubmit"}',
            ),
            (
                "stop-weak",
                "local",
                1,
                "llm_call",
                "Stop",
                '{"gen_ai.client.hook.event":"Stop"}',
            ),
            (
                "stop-model",
                "local",
                2,
                "llm_call",
                "Stop",
                '{"gen_ai.client.hook.event":"Stop","gen_ai.request.model":"gpt-test"}',
            ),
            (
                "session-end",
                "local",
                3,
                "llm_call",
                "SessionEnd",
                '{"gen_ai.client.hook.event":"SessionEnd","gen_ai.usage.input_tokens":100}',
            ),
            (
                "estimate",
                "estimated",
                0,
                "token_estimate",
                "cursor.transcript.token_estimate",
                '{"reflect.token.source":"estimated_cursor_transcript"}',
            ),
            (
                "zero-usage",
                "measured-zero",
                0,
                "llm_call",
                "SessionEnd",
                '{"gen_ai.client.hook.event":"SessionEnd","gen_ai.usage.input_tokens":0}',
            ),
        ]
        conn.executemany(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'ok', ?, ?, ?, ?)
            """,
            [(*row[:4], now, row[4], row[5], now, now) for row in steps],
        )
        conn.executemany(
            """
            INSERT INTO llm_calls(
              id, step_id, session_id, request_model, operation_name,
              input_tokens, raw_attrs_json, created_at, updated_at
            ) VALUES (?, ?, 'local', ?, ?, ?, ?, ?, ?)
            """,
            [
                ("llm-prompt", "prompt", None, "UserPromptSubmit", 0, steps[0][5], now, now),
                ("llm-stop-weak", "stop-weak", None, "Stop", 0, steps[1][5], now, now),
                ("llm-stop-model", "stop-model", "gpt-test", "Stop", 0, steps[2][5], now, now),
                ("llm-session-end", "session-end", None, "SessionEnd", 100, steps[3][5], now, now),
            ],
        )
        conn.commit()

        assert migrate(conn) == [32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        provenance = dict(conn.execute("SELECT id, token_provenance FROM sessions"))
        assert provenance == {
            "estimated": "estimated_cursor_transcript",
            "local": "local_telemetry",
            "measured-zero": "local_telemetry",
            "missing": "unavailable",
        }
        assert {row[0] for row in conn.execute("SELECT id FROM llm_calls")} == {
            "llm-session-end",
            "llm-stop-model",
        }
        step_types = dict(conn.execute("SELECT id, type FROM steps"))
        assert step_types["prompt"] == "conversation_event"
        assert step_types["stop-weak"] == "conversation_event"
        assert step_types["stop-model"] == "llm_call"
        assert step_types["session-end"] == "llm_call"
        assert step_types["zero-usage"] == "lifecycle"
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        assert migrate(conn) == [
            1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72
        ]
        assert migrate(conn) == []
    finally:
        conn.close()


def test_relational_source_cursor_migration_preserves_existing_checkpoints(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 30)
        conn.execute(
            """
            INSERT INTO source_ingestion_state(
              source_id, source_type, size_bytes, modified_ns, updated_at
            ) VALUES ('native_session:opencode:/tmp/opencode.db', 'native_session', 10, 20, '2026-08-10')
            """
        )
        conn.commit()

        assert migrate(conn) == [31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        row = conn.execute(
            """
            SELECT size_bytes, modified_ns, record_cursor_time, record_cursor_id
            FROM source_ingestion_state
            """
        ).fetchone()

        assert tuple(row) == (10, 20, None, None)
    finally:
        conn.close()


def test_context_artifact_migration_backfills_exposures_without_replaying_sessions(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 25)
        now = "2026-08-06T08:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('codex', 'codex', ?, ?)",
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('session-1', 'codex', ?, 'ok', ?, ?)
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO memories(
              id, scope, type, session_id, content_hash, confidence,
              sensitivity, source, last_seen_at, raw_attrs_json, created_at, updated_at
            ) VALUES (
              'memory-1', 'user', 'codex_memory_summary', 'session-1', 'hash', 1.0,
              'private', 'codex_session_context', ?, '{}', ?, ?
            )
            """,
            (now, now, now),
        )
        conn.executemany(
            """
            INSERT INTO source_ingestion_state(
              source_id, source_type, size_bytes, modified_ns, updated_at,
              processed_offset_bytes
            ) VALUES (?, 'native_session', 1, 1, ?, 1)
            """,
            [
                ("native_session:codex:/codex.jsonl", now),
                ("native_session:claude:/claude.jsonl", now),
            ],
        )
        conn.commit()

        assert migrate(conn) == [26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]

        assert tuple(conn.execute(
            "SELECT memory_id, session_id FROM context_exposures"
        ).fetchone()) == ("memory-1", "session-1")
        assert conn.execute(
            "SELECT COUNT(*) FROM source_ingestion_state WHERE source_type = 'native_session'"
        ).fetchone()[0] == 2
        assert "task_contract_id" in {
            row[1] for row in conn.execute("PRAGMA table_info('mcp_task_runs')")
        }
        assert "task_contract_hash" in {
            row[1] for row in conn.execute("PRAGMA table_info('mcp_task_runs')")
        }
        assert "content_hash" in {
            row[1] for row in conn.execute("PRAGMA table_info('specs')")
        }
    finally:
        conn.close()


def test_migrate_indexes_session_retention_foreign_key_paths(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        expected = {
            "execution_unit_steps": {"session_id"},
            "loop_occurrences": {"session_id"},
            "skill_usage": {"session_id"},
            "workflow_exposures": {"session_id"},
            "evidence": {"step_id"},
            "llm_calls": {"step_id"},
            "memories": {"step_id"},
            "context_exposures": {"session_id", "step_id"},
            "observation_evidence": {"step_id", "llm_call_id", "tool_call_id"},
            "privacy_findings": {"step_id"},
            "tool_calls": {"step_id"},
        }
        for table, columns in expected.items():
            leading_columns = {
                str(info[2])
                for index in conn.execute(f"PRAGMA index_list('{table}')")
                for info in conn.execute(f"PRAGMA index_info('{index[1]}')")
                if int(info[0]) == 0
            }
            assert columns <= leading_columns
    finally:
        conn.close()


def test_migrate_serializes_concurrent_background_requests(tmp_path):
    db_path = tmp_path / "reflect.db"

    def run_migration():
        conn = connect_sqlite(db_path)
        try:
            return migrate(conn)
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: run_migration(), range(2)))

    versions = [migration.version for migration in load_migrations()]
    assert sorted(len(result) for result in results) == [0, len(versions)]
    assert sorted(version for result in results for version in result) == versions


def test_template_wrapper_backfill_marks_only_new_evidence(tmp_path):
    from reflect.store.invocations import refresh_invocations
    from reflect.store.pending_refresh import PendingRefreshState
    from tests.store.test_git_activity import add_call

    with connect_sqlite(tmp_path / 'reflect.db') as conn:
        through_64 = [entry for entry in load_migrations() if entry.version <= 64]
        with patch('reflect.store.migrate.load_migrations', return_value=through_64):
            migrate(conn)
        template = 'text(await tools.exec_command({cmd:`pytest tests`}));'
        for session, code, output in (
            ('template', template, '{"exit_code":2}'),
            ('queued', template, '{"exit_code":0}'),
            ('known', template, '{"exit_code":0}'),
            ('dynamic', template.replace('tests', '${tests}'), '{"exit_code":0}'),
            ('unfinished', template, 'Script running with cell ID 9'),
            ('ordinary', 'text(await tools.exec_command({cmd:"pytest tests"}));', '{"exit_code":0}'),
        ):
            add_call(conn, session, session + '0', '')
            conn.execute('''UPDATE tool_calls SET tool_name='exec', raw_attrs_json=?,
                input_preview_redacted=NULL, output_preview_redacted=NULL WHERE id=?''', (
                json.dumps({'gen_ai.client.tool.input': code, 'gen_ai.client.tool.output': output}), session + '0',
            ))
        refresh_invocations(conn, {'known'})
        pending = PendingRefreshState(conn)
        pending.mark({'queued'}, phases=('improvements', 'cost'))
        before_cost = [entry for entry in pending.capture().entries if entry[0] == 'cost']
        with patch('reflect.store.migrate.load_migrations', return_value=[entry for entry in load_migrations() if entry.version <= 65]):
            assert migrate(conn) == [65]
        assert conn.execute('''SELECT parent_call_id, json_extract(attrs,'$."process.exit.code"')
            FROM wrapped_invocations ORDER BY parent_call_id''').fetchall() == [
            ('known0', 0), ('queued0', 0), ('template0', 2),
        ]
        after = pending.capture()
        assert after.pending_for() == {'queued', 'template'}
        assert after.step_scope('improvements') == {'queued': None, 'template': {'template0'}}
        assert [entry for entry in after.entries if entry[0] == 'cost'] == before_cost
        with patch('reflect.store.migrate.load_migrations', return_value=[entry for entry in load_migrations() if entry.version <= 65]):
            assert migrate(conn) == []
        assert pending.capture() == after


def test_migrate_uses_read_only_fast_path_when_schema_is_current(tmp_path):
    db_path = tmp_path / "reflect.db"
    writer = connect_sqlite(db_path)
    reader = connect_sqlite(db_path)
    try:
        migrate(writer)
        writer.execute("BEGIN IMMEDIATE")

        assert migrate(reader) == []
    finally:
        writer.rollback()
        reader.close()
        writer.close()


def test_migrate_can_preserve_a_caller_owned_transaction(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 21)
        conn.execute("BEGIN IMMEDIATE")

        assert migrate(conn, commit=False) == [22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.in_transaction is True
        assert conn.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0] == 72

        conn.rollback()
        assert conn.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0] == 21
    finally:
        conn.close()


def test_migrate_creates_rollup_indexes(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        indexes = {row[1] for row in conn.execute("PRAGMA index_list('session_rollups')")}
        assert "idx_session_rollups_agent_started" in indexes

        indexes = {row[1] for row in conn.execute("PRAGMA index_list('tool_rollups')")}
        assert "idx_tool_rollups_call_count" in indexes
    finally:
        conn.close()


def test_migrate_creates_graph_foreign_keys(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        foreign_keys = {
            (row[2], row[3], row[4])
            for row in conn.execute("PRAGMA foreign_key_list('graph_edges')")
        }
        assert ("graph_nodes", "target_node_id", "id") in foreign_keys
        assert ("graph_nodes", "source_node_id", "id") in foreign_keys
    finally:
        conn.close()


def test_migrate_creates_canonical_indexes(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        session_indexes = {row[1] for row in conn.execute("PRAGMA index_list('sessions')")}
        assert "idx_sessions_agent_started" in session_indexes
        assert "idx_sessions_repo_started" in session_indexes
        assert "idx_sessions_workspace_started" in session_indexes
        assert "idx_sessions_parent_started" in session_indexes

        step_indexes = {row[1] for row in conn.execute("PRAGMA index_list('steps')")}
        assert "idx_steps_session_seq" in step_indexes
        assert "idx_steps_session_type" in step_indexes
        assert "idx_steps_hook_event_id" in step_indexes
        assert "idx_steps_hook_contract" in step_indexes
        assert "idx_steps_native_context" in step_indexes
        assert "idx_steps_origin_kind" in step_indexes

        raw_indexes = {row[1] for row in conn.execute("PRAGMA index_list('raw_events')")}
        assert "idx_raw_events_origin_kind" in raw_indexes
        assert "idx_raw_events_session_source_time" in raw_indexes

        llm_indexes = {row[1] for row in conn.execute("PRAGMA index_list('llm_calls')")}
        assert "idx_llm_calls_provider_model" in llm_indexes
        assert "idx_llm_calls_session_request_model" in llm_indexes

        tool_indexes = {row[1] for row in conn.execute("PRAGMA index_list('tool_calls')")}
        assert "idx_tool_calls_session_status" in tool_indexes
        assert "idx_tool_calls_input_fingerprint" in tool_indexes

        mcp_indexes = {row[1] for row in conn.execute("PRAGMA index_list('mcp_calls')")}
        assert "idx_mcp_calls_server_name" in mcp_indexes

        graph_indexes = {row[1] for row in conn.execute("PRAGMA index_list('graph_nodes')")}
        assert "idx_graph_nodes_session_kind" in graph_indexes
        assert "idx_graph_nodes_kind_identity" in graph_indexes
        graph_edge_indexes = {row[1] for row in conn.execute("PRAGMA index_list('graph_edges')")}
        assert "idx_graph_edges_session_kind" in graph_edge_indexes

        memory_indexes = {row[1] for row in conn.execute("PRAGMA index_list('memories')")}
        assert "idx_live_memories" in memory_indexes
        assert "idx_memories_session_type_seen" in memory_indexes

        feedback_indexes = {
            row[1] for row in conn.execute("PRAGMA index_list('operator_feedback')")
        }
        assert "idx_operator_feedback_session" in feedback_indexes
        assert "idx_operator_feedback_pruned_session" in feedback_indexes
    finally:
        conn.close()


def test_logical_tool_call_migration_merges_invocation_and_result(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 24)
        now = "2026-08-05T10:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('a', 'codex', ?, ?)",
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('s', 'a', ?, 'completed', ?, ?)
            """,
            (now, now, now),
        )
        attrs = json.dumps({"gen_ai.client.tool_use_id": "call-1"})
        for index, status in enumerate(("unknown",) * 12_000 + ("ok",)):
            conn.execute(
                """
                INSERT INTO steps(
                  id, session_id, seq, type, started_at, status,
                  raw_attrs_json, created_at, updated_at
                ) VALUES (?, 's', ?, 'tool_call', ?, ?, ?, ?, ?)
                """,
                (f"step-{index}", index, now, status, attrs, now, now),
            )
            conn.execute(
                """
                INSERT INTO tool_calls(
                  id, step_id, session_id, tool_name, status, duration_ms,
                  output_preview_redacted, raw_attrs_json, created_at, updated_at
                ) VALUES (?, ?, 's', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"tool-{index}",
                    f"step-{index}",
                    "CallMcpTool" if index == 0 else "mcp__reflect__reflect_context",
                    status,
                    index * 20,
                    "done" if index else None,
                    attrs,
                    now,
                    now,
                ),
            )
        conn.commit()

        assert migrate(conn) == [25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        row = conn.execute(
            """
            SELECT logical_call_id, tool_name, status, duration_ms,
                   output_preview_redacted
            FROM tool_calls
            """
        ).fetchone()
        assert tuple(row) == (
            "call-1",
            "mcp__reflect__reflect_context",
            "ok",
            240_000,
            "done",
        )
        assert conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0] == 1
    finally:
        conn.close()


def test_mcp_identity_migration_merges_invocation_and_result(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 26)
        now = "2026-08-06T10:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, created_at, updated_at) VALUES ('a', 'codex', ?, ?)",
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(id, agent_id, started_at, status, created_at, updated_at)
            VALUES ('s', 'a', ?, 'completed', ?, ?)
            """,
            (now, now, now),
        )
        for index, status in enumerate(("unknown", "ok")):
            conn.execute(
                """
                INSERT INTO steps(
                  id, session_id, seq, type, started_at, status,
                  raw_attrs_json, created_at, updated_at
                ) VALUES (?, 's', ?, 'mcp_call', ?, ?, '{}', ?, ?)
                """,
                (f"step-{index}", index, now, status, now, now),
            )
            conn.execute(
                """
                INSERT INTO mcp_calls(
                  id, step_id, session_id, tool_call_id, server_name, tool_name,
                  status, duration_ms, raw_attrs_json, created_at, updated_at
                ) VALUES (?, ?, 's', 'call-1', 'reflect', 'reflect_context',
                          ?, ?, '{}', ?, ?)
                """,
                (f"mcp-{index}", f"step-{index}", status, index * 20, now, now),
            )
        conn.commit()

        assert migrate(conn) == [27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert tuple(
            conn.execute(
                """
                SELECT tc.status, tc.duration_ms
                FROM mcp_calls AS mc
                JOIN tool_calls AS tc ON tc.id = mc.tool_call_id
                WHERE tc.logical_call_id = 'call-1'
                """
            ).fetchone()
        ) == ("ok", 20)
        assert conn.execute("SELECT COUNT(*) FROM mcp_calls").fetchone()[0] == 1
        assert conn.execute(
            """
            SELECT COUNT(*)
            FROM mcp_calls AS mc
            JOIN tool_calls AS tc ON tc.id = mc.tool_call_id
            WHERE tc.logical_call_id = 'call-1'
              AND mc.server_name = 'reflect'
              AND mc.tool_name = 'reflect_context'
            """
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_migrate_creates_canonical_foreign_keys(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        step_foreign_keys = {
            (row[2], row[3], row[4])
            for row in conn.execute("PRAGMA foreign_key_list('steps')")
        }
        assert ("sessions", "session_id", "id") in step_foreign_keys

        tool_foreign_keys = {
            (row[2], row[3], row[4])
            for row in conn.execute("PRAGMA foreign_key_list('tool_calls')")
        }
        assert ("steps", "step_id", "id") in tool_foreign_keys
        assert ("sessions", "session_id", "id") in tool_foreign_keys

        evidence_foreign_keys = {
            (row[2], row[3], row[4])
            for row in conn.execute("PRAGMA foreign_key_list('evidence')")
        }
        assert ("requirements", "requirement_id", "id") in evidence_foreign_keys
        assert ("files", "file_id", "id") in evidence_foreign_keys
    finally:
        conn.close()


def test_database_doctor_reports_healthy_migrated_store(tmp_path):
    from reflect.store.doctor import inspect_database

    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        status = inspect_database(conn)
    finally:
        conn.close()

    assert status["ok"] is True
    assert status["pending_migrations"] == []
    assert status["foreign_key_issues"] == []
    assert status["pragma_ok"] is True


def test_database_doctor_reports_pending_migrations(tmp_path):
    from reflect.store.doctor import inspect_database

    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        status = inspect_database(conn)
    finally:
        conn.close()

    assert status["ok"] is False
    assert status["applied_migrations"] == []
    assert status["pending_migrations"] == [
            1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72
    ]


def test_migrate_adds_task_reconciliation_state_without_losing_phase_one_runs(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        for migration in load_migrations():
            if migration.version > 16:
                break
            conn.executescript(migration.sql)
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(version, name, applied_at)
                VALUES (?, ?, '2026-07-24T00:00:00+00:00')
                """,
                (migration.version, migration.name),
            )
        conn.execute(
            """
            INSERT INTO mcp_task_runs(
              id, workspace_path, question_hash, selected_skills_json,
              status, started_at, created_at, updated_at
            ) VALUES ('mcp_task_existing', '/workspace/repo', 'hash', '[]',
                      'started', '2026-07-24T00:00:00+00:00',
                      '2026-07-24T00:00:00+00:00', '2026-07-24T00:00:00+00:00')
            """
        )
        conn.commit()

        assert migrate(conn) == [17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        row = conn.execute(
            """
            SELECT id, session_linked_at, session_outcome_recorded,
                   skill_usage_recorded_count
            FROM mcp_task_runs
            """
        ).fetchone()

        assert tuple(row) == ("mcp_task_existing", None, 0, 0)
    finally:
        conn.close()


def test_migrate_adds_change_reviews_without_changing_phase_two_task_runs(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        for migration in load_migrations():
            if migration.version > 17:
                break
            conn.executescript(migration.sql)
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(version, name, applied_at)
                VALUES (?, ?, '2026-07-25T00:00:00+00:00')
                """,
                (migration.version, migration.name),
            )
        conn.execute(
            """
            INSERT INTO mcp_task_runs(
              id, workspace_path, question_hash, selected_skills_json,
              status, started_at, created_at, updated_at,
              session_outcome_recorded, skill_usage_recorded_count
            ) VALUES ('mcp_task_phase_two', '/workspace/repo', 'hash', '[]',
                      'completed', '2026-07-25T00:00:00+00:00',
                      '2026-07-25T00:00:00+00:00',
                      '2026-07-25T00:00:00+00:00', 1, 2)
            """
        )
        conn.commit()

        assert migrate(conn) == [18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert tuple(
            conn.execute(
                """
                SELECT id, status, session_outcome_recorded,
                       skill_usage_recorded_count
                FROM mcp_task_runs
                """
            ).fetchone()
        ) == ("mcp_task_phase_two", "completed", 1, 2)
        assert conn.execute(
            "SELECT COUNT(*) FROM change_reviews"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_migrate_reingests_codex_desktop_logs_and_removes_noisy_trace_session(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        for migration in load_migrations():
            if migration.version > 18:
                break
            conn.executescript(migration.sql)
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations(version, name, applied_at)
                VALUES (?, ?, '2026-07-26T00:00:00+00:00')
                """,
                (migration.version, migration.name),
            )
        now = "2026-07-26T00:00:00+00:00"
        conn.execute(
            """
            INSERT INTO agents(id, name, kind, raw_json, created_at, updated_at)
            VALUES ('codex-desktop', 'Codex Desktop', 'native', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, status, source_kind, source_ref,
              created_at, updated_at
            ) VALUES (
              'session-noisy', 'codex-desktop', ?, 'ok', 'otlp_traces_json',
              '/tmp/otel-traces.json', ?, ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, raw_attrs_json,
              created_at, updated_at
            ) VALUES (
              'step-noisy', 'session-noisy', 1, 'FramedRead::poll_next', ?,
              'ok', '{"service.name":"Codex Desktop","code.module.name":"h2::codec"}',
              ?, ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO raw_events(
              id, source_id, source_type, event_type, trace_id, span_id,
              observed_at, received_at, attrs_json, body_json,
              normalized_status, content_hash, created_at
            ) VALUES (
              'raw-noisy', '/tmp/otel-traces.json', 'otlp_traces_json',
              'FramedRead::poll_next', 'trace', 'span', ?, ?,
              '{"service.name":"Codex Desktop","code.module.name":"h2::codec"}',
              '{}', 'ok', 'hash', ?
            )
            """,
            (now, now, now),
        )
        conn.execute(
            """
            INSERT INTO session_rollups(session_id, agent, started_at, updated_at)
            VALUES ('session-noisy', 'Codex Desktop', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO graph_nodes(
              id, kind, label, session_id, attrs_json, created_at, updated_at
            ) VALUES ('node-noisy', 'session', 'noisy', 'session-noisy', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO daily_rollups(
              day, agent, session_count, prompt_count, updated_at
            ) VALUES ('2026-07-26', 'claude', 1, 1, ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO tool_rollups(
              tool_name, agent, call_count, success_count, updated_at
            ) VALUES ('Read', 'claude', 1, 1, ?)
            """,
            (now,),
        )
        conn.executemany(
            """
            INSERT INTO source_ingestion_state(
              source_id, source_type, size_bytes, modified_ns, updated_at
            ) VALUES (?, ?, 100, 100, ?)
            """,
            [
                ("/tmp/otel-traces.json", "otlp_traces_json", now),
                ("/tmp/otel-logs.json", "otlp_logs_json", now),
            ],
        )
        conn.commit()

        assert migrate(conn) == [19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.execute(
            "SELECT COUNT(*) FROM source_ingestion_state"
        ).fetchone()[0] == 0
        raw = conn.execute(
            "SELECT normalized_status, session_id, attrs_json FROM raw_events"
        ).fetchone()
        assert raw[:2] == ("ignored", None)
        assert json.loads(raw[2])["reflect.telemetry.classification"] == "runtime_internal"
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM session_rollups").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0] == 0
        assert conn.execute(
            "SELECT agent FROM daily_rollups"
        ).fetchone()[0] == "claude"
        assert conn.execute(
            "SELECT agent FROM tool_rollups"
        ).fetchone()[0] == "claude"
        assert conn.execute(
            """
            SELECT COUNT(*) FROM maintenance_tasks
            WHERE task = 'rebuild_rollups_after_codex_desktop_otel'
            """
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_retention_migration_keeps_unrecoverable_epoch_start(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 21)
        now = "2026-07-29T00:00:00+00:00"
        conn.execute(
            """
            INSERT INTO agents(id, name, created_at, updated_at)
            VALUES ('agent-epoch', 'codex', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO sessions(
              id, agent_id, started_at, status, created_at, updated_at
            ) VALUES ('session-epoch', 'agent-epoch',
                      '1970-01-01T00:00:00+00:00', 'completed', ?, ?)
            """,
            (now, now),
        )
        conn.commit()

        assert migrate(conn) == [22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.execute(
            "SELECT started_at FROM sessions WHERE id = 'session-epoch'"
        ).fetchone()[0] == "1970-01-01T00:00:00+00:00"
    finally:
        conn.close()


def test_canonical_workflow_migration_removes_legacy_session_ledger_rebuild(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        _apply_migrations_through(conn, 20)
        now = "2026-07-29T00:00:00+00:00"
        conn.execute(
            """
            INSERT INTO agents(id, name, created_at, updated_at)
            VALUES ('agent-ledger', 'codex', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO repos(id, full_name, created_at, updated_at)
            VALUES ('repo-ledger', 'example/ledger', ?, ?)
            """,
            (now, now),
        )
        for index in range(25):
            session_id = f"session-ledger-{index:02d}"
            step_id = f"step-ledger-{index:02d}"
            conn.execute(
                """
                INSERT INTO sessions(
                  id, agent_id, repo_id, started_at, ended_at, status,
                  created_at, updated_at
                ) VALUES (?, 'agent-ledger', 'repo-ledger', ?, ?, 'completed', ?, ?)
                """,
                (session_id, now, now, now, now),
            )
            conn.execute(
                """
                INSERT INTO steps(
                  id, session_id, seq, type, started_at, status,
                  raw_attrs_json, created_at, updated_at
                ) VALUES (?, ?, 1, 'tool_call', ?, 'ok', '{}', ?, ?)
                """,
                (step_id, session_id, now, now, now),
            )
            conn.execute(
                """
                INSERT INTO tool_calls(
                  id, step_id, session_id, tool_name, status,
                  raw_attrs_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'Write', 'ok', '{}', ?, ?)
                """,
                (f"tool-ledger-{index:02d}", step_id, session_id, now, now),
            )
        conn.commit()

        rule = MissingVerificationRule()
        draft = rule.detect(conn)[0]
        observation_id = _observation_id(draft)
        conn.execute(
            """
            INSERT INTO rule_definitions(
              id, version, category, title, description, detector_config_json,
              required_signals_json, lifecycle_state, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule.definition.id,
                rule.definition.version,
                rule.definition.category,
                rule.definition.title,
                rule.definition.description,
                json.dumps(rule.definition.detector_config),
                json.dumps(rule.definition.required_signals),
                rule.definition.lifecycle_state,
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO observations(
              id, rule_id, rule_version, scope_type, scope_id, repo_id,
              category, title, summary, metric_name, metric_value, metric_unit,
              metric_direction, baseline_value, baseline_query_json,
              impact_score, severity, confidence, first_seen_at, last_seen_at,
              last_evaluated_at, occurrence_count, affected_session_count,
              status, actionability, fingerprint, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?)
            """,
            (
                observation_id,
                draft.rule_id,
                draft.rule_version,
                draft.scope_type,
                draft.scope_id,
                draft.repo_id,
                draft.category,
                draft.title,
                draft.summary,
                draft.metric_name,
                draft.metric_value,
                draft.metric_unit,
                draft.metric_direction,
                draft.baseline_value,
                json.dumps(draft.baseline_query),
                draft.impact_score,
                draft.severity.value,
                draft.rule_score,
                now,
                now,
                now,
                draft.occurrence_count,
                draft.affected_session_count,
                draft.actionability,
                draft.fingerprint,
                now,
                now,
            ),
        )
        for index, evidence in enumerate(draft.evidence):
            conn.execute(
                """
                INSERT INTO observation_evidence(
                  id, observation_id, entity_type, entity_id, session_id,
                  summary_redacted, confidence, attrs_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"evidence-ledger-{index:02d}",
                    observation_id,
                    evidence.entity_type,
                    evidence.entity_id,
                    evidence.session_id,
                    evidence.summary_redacted,
                    evidence.rule_score,
                    json.dumps(evidence.attrs),
                    now,
                ),
            )
        conn.commit()

        migration_21 = next(
            migration for migration in load_migrations() if migration.version == 21
        )
        conn.executescript(migration_21.sql)
        conn.execute(
            """
            INSERT INTO schema_migrations(version, name, applied_at)
            VALUES (21, ?, ?)
            """,
            (migration_21.name, now),
        )
        conn.commit()
        assert conn.execute(
            "SELECT COUNT(*) FROM observation_sessions WHERE observation_id = ?",
            (observation_id,),
        ).fetchone()[0] == 20

        assert migrate(conn) == [22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.execute(
            """
            SELECT value FROM store_metadata
            WHERE key = 'observation_session_ledger_v1'
            """
        ).fetchone() is None
        assert conn.execute(
            "SELECT COUNT(*) FROM observation_sessions WHERE observation_id = ?",
            (observation_id,),
        ).fetchone()[0] == 20
    finally:
        conn.close()


def test_evidence_integrity_migration_repairs_merged_failure_metadata(tmp_path):
    from reflect.store.rollups import rebuild_rollups, rollup_rebuild_pending

    conn = connect_sqlite(tmp_path / 'integrity.db')
    try:
        # Prior outcome migration has no data to classify in this empty legacy fixture.
        conn.create_function('reflect_tool_failure', 2, lambda _event, _attrs: None)
        _apply_migrations_through(conn, 34)
        conn.execute("INSERT INTO sessions(id, started_at, status, input_tokens, created_at, updated_at) VALUES ('s', '2026-01-01', 'unknown', 123, 'now', 'now')")
        conn.execute("INSERT INTO steps(id, session_id, seq, type, started_at, status, created_at, updated_at) VALUES ('step', 's', 1, 'tool_call', '2026-01-01', 'unknown', 'now', 'now')")
        conn.execute("INSERT INTO tool_calls(id, step_id, session_id, tool_name, status, error_type, created_at, updated_at) VALUES ('call', 'step', 's', 'exec', 'unknown', 'tool_result', 'now', 'now')")
        conn.execute("INSERT INTO steps(id, session_id, seq, type, started_at, status, created_at, updated_at) VALUES ('step2', 's', 2, 'tool_call', '2026-01-01', 'unknown', 'now', 'now')")
        conn.execute("INSERT INTO tool_calls(id, step_id, session_id, tool_name, status, created_at, updated_at) VALUES ('call2', 'step2', 's', 'exec', 'error', 'now', 'now')")
        conn.commit()
        assert migrate(conn) == [35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        assert conn.execute('SELECT status FROM tool_calls').fetchone()[0] == 'error'
        assert conn.execute('SELECT status FROM steps').fetchone()[0] == 'error'
        assert conn.execute("SELECT COUNT(*) FROM steps WHERE status <> 'error'").fetchone()[0] == 0
        assert rollup_rebuild_pending(conn)
        rebuild_rollups(conn)
        assert conn.execute('SELECT failure_count, input_tokens FROM sessions').fetchone() == (2, 123)
        assert conn.execute('SELECT error_count FROM session_rollups').fetchone()[0] == 2
        assert migrate(conn) == []
    finally:
        conn.close()


def test_measurement_migration_preserves_legacy_tokens_but_rejects_config_model(tmp_path):
    from reflect.preparation_pipeline import reprice_sql_store
    from reflect.pricing import ModelPricing, PricingTable
    from reflect.views.measurements import build_measurements

    conn = connect_sqlite(tmp_path / "legacy-model.db")
    try:
        previous = [item for item in load_migrations() if item.version <= 38]
        with patch("reflect.store.migrate.load_migrations", return_value=previous):
            migrate(conn)
        now = "2026-11-01T10:00:00Z"
        attrs = {
            "gen_ai.request.model": "fixture",
            "gen_ai.request.model_source": "codex_config_default",
            "gen_ai.usage.input_tokens": 100,
            "gen_ai.usage.output_tokens": 20,
            "gen_ai.usage.cache_read.input_tokens": 10,
            "gen_ai.usage.cache_creation.input_tokens": 0,
        }
        conn.execute("""INSERT INTO sessions(id,started_at,input_tokens,output_tokens,
            cache_read_tokens,reasoning_tokens,estimated_cost_usd,created_at,updated_at)
            VALUES('legacy',?,100,20,10,5,9,?,?)""", (now, now, now))
        conn.execute("""INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at)
            VALUES('legacy-step','legacy',1,'llm_call',?,?,?,?)""", (now, json.dumps(attrs), now, now))
        conn.execute("""INSERT INTO llm_calls(id,step_id,session_id,request_model,response_model,
            input_tokens,output_tokens,cache_read_input_tokens,reasoning_output_tokens,
            estimated_cost_usd,raw_attrs_json,created_at,updated_at)
            VALUES('legacy-call','legacy-step','legacy','fixture','fixture',100,20,10,5,9,?,?,?)""",
            (json.dumps(attrs), now, now))
        conn.commit()

        assert migrate(conn) == [39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        for table in ("steps", "llm_calls"):
            migrated = json.loads(conn.execute(f"SELECT raw_attrs_json FROM {table}").fetchone()[0])
            assert migrated["reflect.model.provenance"] == "config_default"
            assert {key: migrated[key] for key in attrs} == attrs
        table = PricingTable({"fixture": ModelPricing("fixture", 3e-6, 15e-6, 3.75e-6, .3e-6)}, "fixture", 0)
        for _ in range(2):
            reprice_sql_store(conn, pricing_table=table, aliases={})
            measured = build_measurements(conn)
            assert measured.coverage["known_model_usage"] == 0
            assert measured.coverage["priced_usage"] == 0
            assert measured.coverage["cost_status"] == "unavailable"
            assert measured.model_mix[0]["model"] is None
            assert measured.totals["estimated_cost_usd"] == 0
            assert (measured.totals["input_tokens"], measured.totals["output_tokens"],
                    measured.totals["cache_read_tokens"], measured.totals["reasoning_tokens"]) == (100, 20, 10, 5)
            assert conn.execute("SELECT input_tokens,output_tokens,cache_read_tokens,reasoning_tokens FROM sessions").fetchone() == (100, 20, 10, 5)
            assert conn.execute("SELECT request_model,response_model FROM llm_calls").fetchone() == ("fixture", "fixture")
        assert migrate(conn) == []
    finally:
        conn.close()


def test_graph_rank_indexes_preserve_evidence_and_cover_only_metadata(tmp_path):
    conn = connect_sqlite(tmp_path / "graph-rank.db")
    try:
        with patch("reflect.store.migrate.load_migrations", return_value=[
            migration for migration in load_migrations() if migration.version <= 56
        ]):
            migrate(conn)
        for identifier in ("source", "target"):
            conn.execute("""INSERT INTO graph_nodes
                (id,kind,label,session_id,attrs_json,created_at,updated_at)
                VALUES (?,'Path',?,'session',?,'2026-01-01','2026-01-01')""",
                (identifier, identifier, json.dumps({"evidence": "x" * 100_000})))
        conn.execute("""INSERT INTO graph_edges
            (id,source_node_id,target_node_id,kind,session_id,attrs_json,created_at,updated_at)
            VALUES ('edge','source','target','touched_path','session',?,'2026-01-01','2026-01-01')""",
            (json.dumps({"evidence": "y" * 100_000}),))
        before = {table: conn.execute(f"SELECT * FROM {table}").fetchall()
                  for table in ("graph_nodes", "graph_edges")}
        conn.commit()
        assert migrate(conn) == [57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72]
        for table, index, fields in (
            ("graph_nodes", "idx_graph_nodes_rank", "id,kind,label,first_seen_at,last_seen_at,session_id,rowid"),
            ("graph_edges", "idx_graph_edges_rank", "id,kind,weight,first_seen_at,last_seen_at,session_id,rowid"),
        ):
            assert conn.execute(f"SELECT * FROM {table}").fetchall() == before[table]
            plan = conn.execute(f"EXPLAIN QUERY PLAN SELECT {fields} FROM {table} "
                                f"INDEXED BY {index} WHERE session_id='session'").fetchall()
            assert any(f"COVERING INDEX {index}" in row[-1] for row in plan)
            assert "attrs_json" not in {row[2] for row in conn.execute(f"PRAGMA index_info({index})")}
        assert migrate(conn) == []
    finally:
        conn.close()
