from contextlib import closing

import pytest

from reflect.preparation_pipeline import reprice_sql_store
from reflect.pricing import ModelPricing, PricingTable
from reflect.store.ingest import _ingest_spans, ingest_native_session_file
from reflect.store.migrate import migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.sqlite import connect_sqlite
from tests.schema_contract import LATEST_SCHEMA_VERSION
from tests.store.test_capture_contract import codex_record, write_records


def native_records():
    return [
        codex_record("session_meta", {"id": "mixed"}, 0),
        codex_record("turn_context", {"turn_id": "turn", "model": "priced"}, 1),
        codex_record("event_msg", {"type": "token_count", "request_id": "early",
                     "info": {"last_token_usage": {"input_tokens": 30, "cached_input_tokens": 20, "output_tokens": 1}}}, 2),
        codex_record("event_msg", {"type": "token_count", "request_id": "late",
                     "info": {"last_token_usage": {"input_tokens": 90, "cached_input_tokens": 50, "output_tokens": 2}}}, 12),
    ]


def hook(name, second, tokens, **fields):
    stamp = (1793527200 + second) * 1_000_000_000
    return {"name": "gen_ai.client.hook.Usage", "traceId": "trace", "spanId": name,
            "start_time_ns": stamp, "end_time_ns": stamp, "attributes": {
                "gen_ai.client.name": "codex", "session.id": "mixed", "gen_ai.client.hook.event": "Usage",
                "gen_ai.request.model": "priced", "gen_ai.usage.output_tokens": tokens, **fields}}


@pytest.mark.parametrize("first", ["rollout", "telemetry"])
def test_native_requests_own_overlap_and_distinct_telemetry_survives_replay_and_retraction(tmp_path, first):
    path = tmp_path / "rollout.jsonl"
    rows = native_records()
    write_records(path, rows)
    spans = [
        hook("matched", 12, 2, **{"gen_ai.request.id": "late", "gen_ai.usage.reasoning_output_tokens": 1}),
        hook("distinct", 6, 3, **{"gen_ai.request.id": "separate"}),
        hook("ambiguous", 5, 250, **{"reflect.usage.grain": "session"}),
    ]
    with closing(connect_sqlite(tmp_path / "accounting.db")) as conn:
        migrate(conn)

        def load(source):
            if source == "rollout":
                ingest_native_session_file(conn, file_path=path, agent="codex")
            else:
                _ingest_spans(conn, spans=spans, source="hooks", source_type="otlp_traces_json")
            assert normalize_pending_raw_events(conn)["failed"] == 0

        def totals():
            return conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens,reasoning_tokens FROM sessions").fetchone()

        for source in (first, "telemetry" if first == "rollout" else "rollout", first):
            load(source)
        assert totals() == (50, 70, 6, 1)
        reasons = dict(conn.execute("""SELECT json_extract(raw_attrs_json,'$."reflect.usage.exclusion"'),count(*)
             FROM llm_calls WHERE json_extract(raw_attrs_json,'$."reflect.usage.exclusion"') IS NOT NULL GROUP BY 1"""))
        assert reasons == {"matching_request": 1, "unresolved_overlap": 1}
        prices = PricingTable({"priced": ModelPricing("priced", 1, 2, None, 0.1)}, "fixture", 0)
        reprice_sql_store(conn, pricing_table=prices, aliases={})
        assert totals() == (50, 70, 6, 1)
        assert conn.execute("SELECT estimated_cost_usd FROM sessions").fetchone()[0] == pytest.approx(69)
        # Removing the second native request lets the hook supply its original fields again.
        write_records(path, rows[:-1])
        load("rollout")
        assert totals() == (10, 20, 6, 1)


def test_migration_recovers_retained_usage_without_native_file(tmp_path):
    from unittest.mock import patch

    from reflect.store.migrate import load_migrations

    path = tmp_path / "rollout.jsonl"
    write_records(path, native_records())
    with closing(connect_sqlite(tmp_path / "upgrade.db")) as conn:
        with patch("reflect.store.migrate.load_migrations", return_value=[m for m in load_migrations() if m.version <= 63]):
            migrate(conn)
        _ingest_spans(conn, spans=[hook("overlap", 12, 2, **{"gen_ai.request.id": "late"})],
                      source="hooks", source_type="otlp_traces_json")
        with (patch('reflect.context_evidence.ContextEvidenceProjector.refresh'),
              patch('reflect.store.normalize.refresh_skill_invocation_names'),
              patch('reflect.store.normalize.pending_project_repairs', return_value=set())):
            normalize_pending_raw_events(conn)
        ingest_native_session_file(conn, file_path=path, agent="codex")
        with (patch('reflect.context_evidence.ContextEvidenceProjector.refresh'),
              patch('reflect.store.normalize.refresh_skill_invocation_names'),
              patch('reflect.store.normalize.pending_project_repairs', return_value=set())):
            normalize_pending_raw_events(conn)
        # Reproduce v63's enrichment-only projection. Retained raw evidence survives.
        conn.execute("""DELETE FROM llm_calls WHERE step_id IN (
            SELECT id FROM steps WHERE origin_kind='native_session')""")
        conn.execute("""UPDATE steps SET type='conversation_event',raw_attrs_json='{}'
            WHERE origin_kind='native_session' AND summary='gen_ai.client.hook.Usage'""")
        conn.execute("UPDATE sessions SET input_tokens=0,cache_read_tokens=0,output_tokens=2")
        path.unlink()
        assert migrate(conn) == list(range(64, LATEST_SCHEMA_VERSION + 1))
        normalize_pending_raw_events(conn)
        assert conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens FROM sessions").fetchone() == (50, 70, 3)
        assert migrate(conn) == []
        assert normalize_pending_raw_events(conn)["processed"] == 0


def test_cumulative_native_interval_does_not_bill_an_earlier_hook_twice():
    from reflect.codex_usage import CodexUsageRecord, select_codex_usage

    native = CodexUsageRecord("counter", {"reflect.usage.grain": "session"}, 50)
    earlier = CodexUsageRecord("early", {"gen_ai.request.id": "id"}, 10)
    later = CodexUsageRecord("later", {"reflect.usage.grain": "request"}, 60)
    selected = select_codex_usage({"native_session": [native], "native_otlp_log": [earlier, later]})
    assert {r.key: reason for r, reason, _ in selected} == {
        "counter": None, "early": "unresolved_overlap", "later": None}


def test_replaying_an_old_codex_response_log_counts_one_request(tmp_path):
    from reflect.parsing import _iter_codex_log_spans

    record = {"attributes": {"service.name": "codex_cli_rs",
        "conversation.id": "mixed", "event.name": "codex.sse_event", "event.kind": "response.completed",
        "event.timestamp": "2026-11-01T10:00:12Z", "model": "priced", "input_token_count": "11",
        "output_token_count": "7", "cached_token_count": "8",
    }}
    spans = list(_iter_codex_log_spans([record]))
    assert len(spans) == 1
    from reflect.store.ingest import _insert_raw_span

    with closing(connect_sqlite(tmp_path / "old-log.db")) as conn:
        migrate(conn)
        # v2 captured primary log rows with file-local identity.
        _insert_raw_span(conn, span=spans[0], source="old", source_type="otlp_logs_json",
                         created_at="2026-11-01T10:00:12Z")
        conn.commit()
        normalize_pending_raw_events(conn)
        _ingest_spans(conn, spans=spans, source="rotated", source_type="otlp_logs_json")
        normalize_pending_raw_events(conn)
        assert conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens FROM sessions").fetchone() == (3, 8, 7)
