from reflect.dashboard_query_common import session_card_from_row
from reflect.session_quality import quality_from_summary


def test_absent_quality_is_unavailable_instead_of_a_zero_score():
    quality = quality_from_summary({'id': 'missing'})
    assert quality.score is None
    assert quality.coverage_pct == 0
    assert quality.available_dimensions == []
    assert quality.rules_fingerprint


def test_quality_rule_identity_and_inputs_match_the_dashboard_card():
    row = {'session_id': 's', 'status': 'completed', 'tool_call_count': 10,
           'failure_count': 1, 'input_tokens': 1000, 'output_tokens': 200,
           'duration_ms': 60_000, 'token_provenance': 'local_telemetry'}
    quality = quality_from_summary(row)
    card = session_card_from_row(row)
    assert quality.score is not None
    assert card['quality_score'] == quality.score
    assert card['quality_coverage_pct'] == quality.coverage_pct
    assert card['quality_rules_fingerprint'] == quality.rules_fingerprint
    assert card['quality_breakdown'] == quality.breakdown
    assert quality.rule_versions['efficiency'] == 2
    assert quality_from_summary(dict(row)).model_dump() == quality.model_dump()


def test_usage_and_cards_share_canonical_lifetime_quality(tmp_path):
    from reflect.session_quality import read_session_quality
    from reflect.store.migrate import migrate
    from reflect.store.sqlite import connect_sqlite
    from reflect.usage import UsageService
    from tests.test_measurements import call, session

    conn = connect_sqlite(tmp_path / 'quality.db')
    migrate(conn)
    session(conn, status='completed')
    call(conn)
    evidence = read_session_quality(conn, {'s1'})['s1']
    report = UsageService(conn).report(session_id='s1')
    assert report.quality['s1'] == evidence
    assert evidence.scope == 'session_lifetime'
    card = session_card_from_row({'id': 's1'}, quality_evidence=evidence)
    assert card['quality_score'] == evidence.score
    assert card['quality_rules_fingerprint'] == evidence.rules_fingerprint
    conn.close()


def test_empty_canonical_session_has_no_quality_inputs(tmp_path):
    from reflect.session_quality import read_session_quality
    from reflect.store.migrate import migrate
    from reflect.store.sqlite import connect_sqlite

    with connect_sqlite(tmp_path/'empty.db') as conn:
        migrate(conn)
        conn.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('empty','2026-12-08','now','now')")
        quality = read_session_quality(conn,{'empty'})['empty']
        assert quality.score is None
        assert quality.coverage_pct == 0
        assert quality.available_dimensions == []


def test_partial_usage_does_not_score_efficiency(tmp_path):
    from reflect.session_quality import read_session_quality
    from reflect.store.migrate import migrate
    from reflect.store.sqlite import connect_sqlite
    from tests.test_measurements import call, session

    with connect_sqlite(tmp_path/'partial.db') as conn:
        migrate(conn)
        session(conn,status='completed')
        call(conn,input_tokens=100,cache_read=None)
        quality = read_session_quality(conn,{'s1'})['s1']
        assert 'efficiency' not in quality.available_dimensions
