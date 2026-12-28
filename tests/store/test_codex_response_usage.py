"""Recorded Codex response usage remains authoritative after an interrupted turn."""
from contextlib import closing

from reflect.parsing import _iter_codex_session_spans
from reflect.store.ingest import ingest_native_session_file
from reflect.store.migrate import migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.sqlite import connect_sqlite
from tests.store.test_capture_contract import codex_record, write_records


def response_records():
    first = {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 10}
    interrupted = {"input_tokens": 80, "cached_input_tokens": 30, "output_tokens": 5}
    total = {"input_tokens": 180, "cached_input_tokens": 50, "output_tokens": 15}
    return [
        codex_record("session_meta", {"id": "response-usage"}, 0),
        codex_record("turn_context", {"turn_id": "turn", "model": "observed-model"}, 1),
        codex_record("token_usage_record", {"response_id": "resp_first", "usage": first,
                                         "thread_token_usage": first}, 2),
        codex_record("event_msg", {"type": "token_count", "info": {
            "total_token_usage": first, "last_token_usage": first}}, 3),
        codex_record("token_usage_record", {"response_id": "resp_interrupted", "usage": interrupted,
                                         "thread_token_usage": total}, 4),
        # Codex 0.172 updates the cumulative counter but leaves this last-usage
        # value pointing at the previous completed response after output cutoff.
        codex_record("event_msg", {"type": "token_count", "info": {
            "total_token_usage": total, "last_token_usage": first}}, 5),
        codex_record("event_msg", {"type": "task_complete", "turn_id": "turn",
                                 "error": {"message": "Incomplete response returned, reason: max_output_tokens"}}, 6),
    ]


def test_interrupted_response_uses_exact_response_usage_once(tmp_path):
    path = tmp_path / "recording.jsonl"
    write_records(path, response_records())
    usages = [span["attributes"] for span in _iter_codex_session_spans(path)
              if span["attributes"].get("gen_ai.client.hook.event") == "Usage"]
    assert [(u["gen_ai.usage.input_tokens"], u["gen_ai.usage.cache_read.input_tokens"],
             u["gen_ai.usage.output_tokens"]) for u in usages] == [(80, 20, 10), (50, 30, 5)]
    assert [u["gen_ai.response.id"] for u in usages] == ["resp_first", "resp_interrupted"]
    assert [u["gen_ai.request.id"] for u in usages] == ["resp_first", "resp_interrupted"]


def test_response_ids_deduplicate_replays_but_not_equal_usage(tmp_path):
    path = tmp_path / "recording.jsonl"
    rows = response_records()[:4]
    rows.append(codex_record("token_usage_record", rows[2]["payload"], 4))
    first = rows[2]["payload"]["usage"]
    doubled = {key: value * 2 for key, value in first.items()}
    rows.extend([
        codex_record("token_usage_record", {"response_id": "resp_equal_usage", "usage": first,
                                         "thread_token_usage": doubled}, 5),
        codex_record("event_msg", {"type": "token_count", "info": {
            "total_token_usage": doubled, "last_token_usage": first}}, 6),
    ])
    write_records(path, rows)
    usage = [span["attributes"] for span in _iter_codex_session_spans(path)
             if span["attributes"].get("gen_ai.client.hook.event") == "Usage"]
    assert len(usage) == 2
    assert sum(row["gen_ai.usage.input_tokens"] for row in usage) == 160
    assert [row["gen_ai.response.id"] for row in usage] == ["resp_first", "resp_equal_usage"]


def test_decoder_upgrade_repairs_populated_usage_and_then_skips_unchanged(tmp_path, monkeypatch):
    from reflect.store import ingest

    path = tmp_path / "recording.jsonl"
    legacy = tmp_path / "legacy-projection.jsonl"
    rows = response_records()
    write_records(path, rows)
    write_records(legacy, [row for row in rows if row["type"] != "token_usage_record"])
    legacy_spans = list(_iter_codex_session_spans(legacy))
    with closing(connect_sqlite(tmp_path / "usage.db")) as conn:
        migrate(conn)
        with monkeypatch.context() as old:
            old.setattr(ingest, "NATIVE_DECODER_VERSION", 9)
            old.setattr(ingest, "_iter_codex_session_spans", lambda _: iter(legacy_spans))
            ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)
            assert normalize_pending_raw_events(conn)["failed"] == 0
        assert conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens FROM sessions").fetchone() == (160, 40, 20)
        result = ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)
        assert result.get("replaced_native_events", 0) > 0
        assert normalize_pending_raw_events(conn)["failed"] == 0
        assert conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens FROM sessions").fetchone() == (130, 50, 15)
        assert ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)["unchanged"] == 1
        assert normalize_pending_raw_events(conn)["processed"] == 0


def test_legacy_only_upgrade_preserves_existing_derived_rows(tmp_path, monkeypatch):
    from reflect.store import ingest

    path = tmp_path / "legacy.jsonl"
    usage = {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 10}
    write_records(path, [
        codex_record("session_meta", {"id": "legacy"}, 0),
        codex_record("turn_context", {"turn_id": "turn", "model": "observed-model"}, 1),
        *[codex_record("event_msg", {"type": "token_count", "info": {"last_token_usage": usage}}, second)
          for second in (2, 3)],
    ])
    with closing(connect_sqlite(tmp_path / "usage.db")) as conn:
        migrate(conn)
        with monkeypatch.context() as old:
            old.setattr(ingest, "NATIVE_DECODER_VERSION", 9)
            ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)
            assert normalize_pending_raw_events(conn)["failed"] == 0
        prior = conn.execute("SELECT id,created_at FROM steps ORDER BY id").fetchall()
        result = ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)
        assert result.get("replaced_native_events", 0) == 0
        assert normalize_pending_raw_events(conn)["processed"] == 0
        assert conn.execute("SELECT id,created_at FROM steps ORDER BY id").fetchall() == prior
        assert conn.execute("SELECT input_tokens,cache_read_tokens,output_tokens FROM sessions").fetchone() == (160, 40, 20)
        assert ingest_native_session_file(conn, file_path=path, agent="codex", skip_unchanged=True)["unchanged"] == 1
