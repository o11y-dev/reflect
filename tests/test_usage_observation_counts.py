"""Usage observation grains must not be inferred from storage-row counts."""
import json

from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite
from reflect.usage import UsageService
from reflect.views.measurements import build_measurements
from tests.test_measurements import call, session, step


def test_usage_counts_distinguish_records_requests_aggregates_and_unknowns(tmp_path):
    conn = connect_sqlite(tmp_path / 'counts.db')
    migrate(conn)
    session(conn)
    call(conn, key='request', request='r1')
    call(conn, key='duplicate', request='r1')
    call(conn, key='zero', request='r2', input_tokens=0, output_tokens=0, cache_read=0, cache_write=0)
    for name, grain in [('interval', 'interval'), ('cumulative', 'session'), ('unknown', 'unknown')]:
        call(conn, key=name)
        conn.execute('UPDATE llm_calls SET raw_attrs_json=json_set(raw_attrs_json, ?, ?) WHERE id=?',
                     ('$."reflect.usage.grain"', grain, name))
    step(conn, 's1', 'model-only', '2026-11-01T10:01:00Z', 'Stop')
    conn.execute("""INSERT INTO llm_calls(id,session_id,step_id,request_model,created_at,updated_at)
        VALUES('model-only','s1','model-only','fixture','2026-11-01','2026-11-01')""")
    conn.commit()

    measured = build_measurements(conn)
    assert measured.counts.model_dump() == {
        'model_activity_records': 7, 'request_usage_observations': 2,
        'aggregate_usage_observations': 2, 'unclassified_usage_observations': 1,
    }
    assert measured.coverage['observed_usage'] == 5
    assert measured.totals['input_tokens'] == 1200
    assert measured.totals['output_tokens'] == 200
    assert measured.model_mix[0]['usage_observations'] == 5
    assert 'calls' not in measured.model_mix[0]
    report = UsageService(conn).report(session_id='s1')
    for key, value in measured.counts.model_dump().items():
        assert getattr(report.totals, key) == value
    assert 'llm_calls' not in report.totals.model_dump()
    conn.close()


def test_window_counts_exclude_undated_aggregate_usage_without_losing_records(tmp_path):
    conn = connect_sqlite(tmp_path / 'window.db')
    migrate(conn)
    session(conn)
    call(conn, key='dated')
    call(conn, key='undated')
    attrs = json.loads(conn.execute("SELECT raw_attrs_json FROM llm_calls WHERE id='undated'").fetchone()[0])
    attrs.update({'reflect.usage.grain': 'session', 'reflect.usage.time_provenance': 'unknown_interval'})
    conn.execute("UPDATE llm_calls SET raw_attrs_json=? WHERE id='undated'", (json.dumps(attrs),))
    result = build_measurements(conn, date_from='2026-11-01T00:00:00Z', date_to='2026-11-02T00:00:00Z')
    assert result.counts.model_activity_records == 2
    assert result.counts.request_usage_observations == 1
    assert result.counts.aggregate_usage_observations == 0
    assert result.coverage['undated_usage'] == 1
    assert result.totals['input_tokens'] == 300
    conn.close()
