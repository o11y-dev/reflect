import json
from dataclasses import asdict
from unittest.mock import patch

import pytest

from reflect.improvements.archetypes import _classify_text
from reflect.session_comparisons import SessionComparisonService
from reflect.store.migrate import load_migrations, migrate
from reflect.store.sqlite import connect_sqlite
from tests.improvements.test_service import (
    _insert_contract_execution,
    _measurement_policy_fixture,
    _service,
)
from tests.schema_contract import LATEST_SCHEMA_VERSION


def test_unmatched_text_is_unknown_instead_of_an_implementation_claim():
    result = _classify_text('Hello there')
    assert result.archetype_id is None
    assert asdict(result)['rule_score'] == 0
    assert 'confidence' not in asdict(result)


def test_keyword_grouping_is_retained_with_explicit_nonprobabilistic_basis(tmp_path):
    match = _classify_text('Please translate this quote: "error error error".')
    assert match.archetype_id == 'debugging'
    assert 'confidence' not in asdict(match)
    service, conn = _service(tmp_path)
    try:
        service.refresh()
        options = SessionComparisonService(conn).options().model_dump()
        assert options['grouping_basis']['method'] == 'keyword_rules'
        assert options['grouping_basis']['rule_version'] == 3
        assert options['grouping_basis']['task_equivalence_verified'] is False
        findings = service.repository.list_observations()
        assert findings
        assert 'confidence' not in findings[0].model_dump()
        assert 0 <= findings[0].rule_score <= 1
    finally:
        conn.close()


@pytest.mark.parametrize('features', [{'matched_terms': []}, {}])
def test_upgrade_keeps_raw_evidence_and_withdraws_unmatched_family(tmp_path, features):
    with connect_sqlite(tmp_path / 'upgrade.db') as conn:
        with patch('reflect.store.migrate.load_migrations', return_value=[m for m in load_migrations() if m.version <= 69]):
            migrate(conn)
        conn.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s','2026-12-10','now','now')")
        conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) VALUES('p','s',1,'prompt','2026-12-10','{\"prompt\":\"Hello there\"}','now','now')")
        conn.execute("INSERT INTO execution_units(id,session_id,source,source_confidence,started_at,created_at,updated_at) VALUES('u','s','session_fallback',0.5,'2026-12-10','now','now')")
        conn.execute("INSERT INTO task_archetypes(id,name,description,created_at,updated_at) VALUES('implementation','implementation','Prototype','now','now')")
        conn.execute("INSERT INTO execution_unit_archetypes VALUES('u','implementation',0.35,0,?, 'now','now')", (json.dumps(features),))
        before = conn.execute('SELECT * FROM steps').fetchall()
        assert migrate(conn) == list(range(70, LATEST_SCHEMA_VERSION + 1))
        assert conn.execute('SELECT * FROM steps').fetchall() == before
        family, score, raw = conn.execute('SELECT task_archetype_id,rule_score,features_json FROM execution_unit_archetypes').fetchone()
        assert family is None
        assert score == 0
        assert json.loads(raw)['method'] == 'keyword_rules'
        assert migrate(conn) == []


def test_old_api_clients_get_a_version_mismatch(tmp_path):
    from reflect.backend_client import API_VERSION
    from tests.test_dashboard_sql_api import _job_client

    client, runner = _job_client(tmp_path / 'api.db', refresh=False)
    try:
        for old_version in ('2','7'):
            response = client.get('/api/backend', headers={'X-Reflect-API-Version': old_version})
            assert response.status_code == 409
        current = client.get('/api/backend', headers={'X-Reflect-API-Version': str(API_VERSION)})
        assert current.status_code == 200
        assert current.json()['api_version'] == API_VERSION
        client.headers.pop('x-reflect-api-version', None)
        assert client.get('/api/jobs').status_code == 409
    finally:
        client.close()


@pytest.mark.parametrize('last_version', [69, 70])
def test_old_publication_is_preparing_until_upgraded(tmp_path, last_version):
    import pytest

    from reflect.store.snapshots import PublishedSnapshotStore, SnapshotReadContext
    from reflect.store.sqlite import SnapshotNotReadyError, mark_snapshot

    db = tmp_path / 'old.db'
    with connect_sqlite(db) as conn:
        with patch('reflect.store.migrate.load_migrations', return_value=[m for m in load_migrations() if m.version <= last_version]):
            migrate(conn)
        mark_snapshot(conn, ready=True)
    publications = PublishedSnapshotStore(db, reserve_bytes=0)
    publications.publish(evidence_revision='old')
    with pytest.raises(SnapshotNotReadyError, match='upgrade'), SnapshotReadContext(db):
        pytest.fail('old schema must not reach current read models')
    with connect_sqlite(db) as conn:
        migrate(conn)
        mark_snapshot(conn, ready=True)
    publications.publish(evidence_revision='current')
    with SnapshotReadContext(db) as read:
        assert read.connection.execute('SELECT rule_score FROM observations').fetchall() == []


def test_upgrade_preserves_frozen_members_during_revalidation(tmp_path):
    service, conn, candidate, _ = _measurement_policy_fixture(tmp_path)
    try:
        for index in range(3):
            _insert_contract_execution(conn, f'baseline-{index}',
                                       started_at=f'2026-07-0{index+3}T10:00:00Z',
                                       sequence_base=200 + index*3)
        first = service.measurements.measure(candidate)
        before = first['cohort']['before_execution_unit_ids']
        after = first['cohort']['after_execution_unit_ids']
        assert len(before) == 3 and after
        # Restore the pre-70 column contract and a recorded policy-2 cohort.
        # The nullable archetype difference does not affect these matched rows.
        for table in ('observations','workflow_candidates','loop_patterns','execution_unit_archetypes'):
            conn.execute(f'ALTER TABLE {table} RENAME COLUMN rule_score TO confidence')
        for table in ('measurements','skill_measurements'):
            conn.execute(f'ALTER TABLE {table} ADD COLUMN confidence REAL NOT NULL DEFAULT 0')
        conn.execute("UPDATE measurements SET cohort_json=json_set(cohort_json,'$.policy_version',2)")
        conn.execute('DROP TRIGGER evidence_revision_memories_update')
        conn.execute('ALTER TABLE memories DROP COLUMN reported_confidence')
        conn.execute('ALTER TABLE memories RENAME COLUMN legacy_confidence TO confidence')
        conn.execute('ALTER TABLE memory_candidates RENAME COLUMN rule_score TO confidence')
        conn.execute('DELETE FROM schema_migrations WHERE version>=70')
        conn.commit()
        assert migrate(conn) == list(range(70, LATEST_SCHEMA_VERSION + 1))
        stored = json.loads(conn.execute('SELECT cohort_json FROM measurements WHERE id=?', (first['id'],)).fetchone()[0])
        assert stored['before_execution_unit_ids'] == before
        assert stored['after_execution_unit_ids'] == after
        _insert_contract_execution(conn, 'late-baseline', started_at='2026-07-09T10:00:00Z', sequence_base=260)
        current = service.measurements.measure(candidate)
        assert current['cohort']['policy_version'] == 3
        assert current['cohort']['before_execution_unit_ids'] == before
        assert current['cohort']['after_execution_unit_ids'] == after
        assert 'confidence' not in current
    finally:
        conn.close()
