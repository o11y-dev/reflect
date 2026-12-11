from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from reflect.store.cursor_usage import (
    apply_cursor_transcript_usage_estimates,
    repair_misattributed_cursor_transcript_usage,
)
from reflect.store.migrate import migrate
from reflect.store.pending_refresh import PendingRefreshState
from reflect.store.sqlite import connect_sqlite

NOW = datetime(2026, 8, 6, tzinfo=UTC).isoformat()


def test_prepared_estimates_agree_with_detail_card_and_usage_service(tmp_path):
    from reflect.dashboard_query_common import session_card_from_row
    from reflect.dashboard_sessions import load_session_detail
    from reflect.store.sqlite import mark_snapshot
    from reflect.usage import UsageService

    transcript = tmp_path / 'unicode.jsonl'
    transcript.write_text('\n'.join(json.dumps({'role': role, 'message': {'content': content}}) for role, content in [
        ('user', ' abcdef '), ('assistant', '你好世界🙂'),
    ]) + '\n')
    db = tmp_path / 'estimate.db'
    with connect_sqlite(db) as conn:
        migrate(conn)
        _seed_session(conn, agent='cursor', session_id='unicode')
        apply_cursor_transcript_usage_estimates(conn, [transcript])
        mark_snapshot(conn, ready=True)
        usage = UsageService(conn).report(session_id='unicode')
        cursor = conn.execute('SELECT * FROM sessions WHERE id=?', ('unicode',))
        row = dict(zip((c[0] for c in cursor.description), cursor.fetchone(), strict=True))
        card = session_card_from_row(row)
        assert (usage.totals.input_tokens, usage.totals.output_tokens) == (1, 1)
        assert (card['input_tokens'], card['output_tokens']) == (1, 1)
    detail = load_session_detail(db, 'unicode')
    assert 'token_usage' in detail
    assert (detail['token_usage']['input_tokens'], detail['token_usage']['output_tokens']) == (1, 1)
    assert detail['token_usage']['provenance'] == 'estimated_cursor_transcript'
    assert detail['token_usage']['algorithm'] == 'characters_div4_v1'


def test_detail_does_not_turn_an_uncaptured_token_bucket_into_zero(tmp_path):
    from reflect.dashboard_sessions import load_session_detail
    from reflect.store.sqlite import mark_snapshot
    from tests.test_measurements import call, session

    db = tmp_path / 'partial-tokens.db'
    with connect_sqlite(db) as conn:
        migrate(conn)
        session(conn)
        call(conn, input_tokens=0, output_tokens=3)
        conn.execute('UPDATE llm_calls SET raw_attrs_json=?', (json.dumps({
            'gen_ai.usage.output_tokens': 3, 'reflect.usage.grain': 'request',
        }),))
        mark_snapshot(conn, ready=True)
    detail = load_session_detail(db, 's1')
    assert detail['token_usage']['input_tokens'] is None
    assert detail['token_usage']['output_tokens'] == 3


@pytest.mark.parametrize('known_input',[0,10])
def test_detail_withholds_partial_lifetime_bucket_totals(tmp_path,known_input):
    from reflect.dashboard_sessions import load_session_detail
    from reflect.store.sqlite import mark_snapshot
    from tests.test_measurements import call, session

    db = tmp_path / 'partial-lifetime.db'
    with connect_sqlite(db) as conn:
        migrate(conn)
        session(conn)
        call(conn,key='one',input_tokens=known_input,output_tokens=3)
        call(conn,key='two',input_tokens=0,output_tokens=3)
        conn.execute("UPDATE llm_calls SET raw_attrs_json=json_remove(raw_attrs_json,'$.\"gen_ai.usage.input_tokens\"') WHERE id='two'")
        mark_snapshot(conn,ready=True)
    usage = load_session_detail(db,'s1')['token_usage']
    assert usage['input_tokens'] is None
    assert usage['output_tokens'] == 6


def _seed_session(conn, *, agent: str, session_id: str, input_tokens: int = 0) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO agents(id, name, raw_json, created_at, updated_at)
        VALUES (?, ?, '{}', ?, ?)
        """,
        (agent, agent, NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO sessions(
          id, agent_id, started_at, status, input_tokens, source_kind,
          source_ref, created_at, updated_at
        ) VALUES (?, ?, ?, 'ok', ?, 'native_session', ?, ?, ?)
        """,
        (session_id, agent, NOW, input_tokens, f"native_session:{agent}:/tmp/source", NOW, NOW),
    )


def test_cursor_estimate_refuses_session_owned_by_another_agent(tmp_path):
    transcript = tmp_path / "shared-session.jsonl"
    transcript.write_text(
        "\n".join(
            [
                json.dumps({"role": "user", "message": {"content": "Please fix it"}}),
                json.dumps({"role": "assistant", "message": {"content": "Fixed"}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        _seed_session(conn, agent="claude", session_id="shared-session")

        result = apply_cursor_transcript_usage_estimates(conn, [transcript])

        assert result == {
            "updated": 0,
            "skipped": 1,
            "missing": 0,
            "session_ids": [],
        }
        assert conn.execute(
            "SELECT input_tokens FROM sessions WHERE id = 'shared-session'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM steps WHERE session_id = 'shared-session'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_repair_removes_misattributed_cursor_estimate_and_tokens(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        _seed_session(conn, agent="claude", session_id="contaminated", input_tokens=123)
        conn.execute(
            "UPDATE sessions SET output_tokens = 45, estimated_cost_usd = 1.5 WHERE id = 'contaminated'"
        )
        conn.execute(
            """
            INSERT INTO steps(
              id, session_id, seq, type, started_at, status, summary,
              raw_attrs_json, created_at, updated_at
            ) VALUES (
              'estimate-step', 'contaminated', 0, 'token_estimate', ?, 'ok',
              'cursor.transcript.token_estimate',
              '{"reflect.token.source":"estimated_cursor_transcript"}', ?, ?
            )
            """,
            (NOW, NOW, NOW),
        )
        conn.commit()

        result = repair_misattributed_cursor_transcript_usage(conn)

        assert result == {"repaired": 1, "session_ids": ["contaminated"]}
        session = conn.execute(
            """
            SELECT input_tokens, output_tokens, estimated_cost_usd
            FROM sessions WHERE id = 'contaminated'
            """
        ).fetchone()
        assert tuple(session) == (0, 0, 0.0)
        assert conn.execute(
            "SELECT COUNT(*) FROM steps WHERE id = 'estimate-step'"
        ).fetchone()[0] == 0
        reader = connect_sqlite(tmp_path / "reflect.db")
        try:
            assert PendingRefreshState(reader).capture().pending_for("cost") == {"contaminated"}
        finally:
            reader.close()
    finally:
        conn.close()


def test_repair_uses_estimate_index_without_decoding_unrelated_step_json(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        _seed_session(conn, agent="claude", session_id="contaminated", input_tokens=123)
        _seed_session(conn, agent="cursor", session_id="cursor", input_tokens=456)
        estimate = json.dumps({"reflect.token.source": "estimated_cursor_transcript"})
        unrelated = json.dumps({"large_tool_output": "x" * 65536})
        conn.executemany(
            """INSERT INTO steps(
                 id, session_id, seq, type, raw_attrs_json, started_at, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("bad-estimate", "contaminated", 0, "token_estimate", estimate, NOW, NOW, NOW),
                ("valid-estimate", "cursor", 0, "token_estimate", estimate, NOW, NOW, NOW),
                *[(f"tool-{i}", "contaminated", i + 1, "tool_call", unrelated, NOW, NOW, NOW)
                  for i in range(16)],
            ],
        )
        conn.commit()

        def extract_estimate_source(document, path):
            if path != '$."reflect.token.source"':
                return None  # Other indexed attributes are absent from this fixture.
            assert document != unrelated, "Repair decoded an unrelated tool payload"
            return json.loads(document).get("reflect.token.source")

        conn.create_function("json_extract", 2, extract_estimate_source, deterministic=True)
        queries = []
        conn.set_trace_callback(queries.append)
        assert repair_misattributed_cursor_transcript_usage(conn) == {
            "repaired": 1, "session_ids": ["contaminated"],
        }
        candidate_query = next(sql for sql in queries if "SELECT DISTINCT st.session_id" in sql)
        plan = conn.execute("EXPLAIN QUERY PLAN " + candidate_query).fetchall()
        assert any("SEARCH st USING INDEX" in row[3] for row in plan)
        assert conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 17
        assert conn.execute("SELECT input_tokens FROM sessions WHERE id='cursor'").fetchone()[0] == 456

        before = conn.total_changes
        assert repair_misattributed_cursor_transcript_usage(conn) == {
            "repaired": 0, "session_ids": [],
        }
        assert conn.total_changes == before
    finally:
        conn.close()


def test_estimate_commits_dirty_scope_with_canonical_tokens(tmp_path):
    transcript = tmp_path / "cursor-session.jsonl"
    transcript.write_text(json.dumps({"role": "user", "message": {"content": "Estimate these captured tokens"}}))
    conn = connect_sqlite(tmp_path / "reflect.db")
    try:
        migrate(conn)
        _seed_session(conn, agent="cursor", session_id="cursor-session")
        assert apply_cursor_transcript_usage_estimates(conn, [transcript])["updated"] == 1
        reader = connect_sqlite(tmp_path / "reflect.db")
        try:
            assert reader.execute("SELECT input_tokens FROM sessions").fetchone()[0] > 0
            assert PendingRefreshState(reader).capture().pending_for("cost") == {"cursor-session"}
            assert PendingRefreshState(reader).capture().pending_for("improvements") == {"cursor-session"}
        finally:
            reader.close()
    finally:
        conn.close()
