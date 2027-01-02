import json

import pytest

from reflect.heuristics import GROUPING_RULE_VERSION
from reflect.improvements.archetypes import TaskArchetypeService
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


@pytest.fixture
def conn(tmp_path):
    c=connect_sqlite(tmp_path/'intent.db')
    migrate(c)
    for sid in ('s1','s2'):
        c.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES(?,?,?,?)",(sid,'now','now','now'))
        c.execute("INSERT INTO execution_units(id,session_id,source,started_at,created_at,updated_at) VALUES(?,?,'native_turn','now','now','now')",(sid,sid))
    yield c
    c.close()


def prompt(conn, unit, text):
    conn.execute("INSERT INTO steps(id,session_id,seq,type,raw_attrs_json,started_at,created_at,updated_at) VALUES(?,?,0,'prompt',?,'now','now','now')",(unit+'p',unit,json.dumps({'gen_ai.client.prompt.text':text})))
    conn.execute("INSERT INTO execution_unit_steps(execution_unit_id,step_id,session_id,created_at) VALUES(?,?,?,'now')",(unit,unit+'p',unit))


def test_intent_is_supported_by_own_captured_user_request(conn):
    prompt(conn,'s1','Please review this merge request.')
    result=TaskArchetypeService(conn).intent_for_execution('s1')
    assert result.state == 'inferred'
    assert result.basis == 'keyword_rules'
    assert result.matched_terms == ['review']
    assert result.family == 'review'
    assert result.source_refs[0].step_id == 's1p'
    assert TaskArchetypeService(conn).intent_for_execution('s2').state == 'unknown'


@pytest.mark.parametrize('text,state',[
    ('Review the merge request and implement the requested feature.','mixed'),
    ('Example: "Review this merge request" is a common request.','unknown'),
    ('```\nReview this merge request\n```','unknown'),
    ('The tool reported an error.','unknown'),
])
def test_mixed_missing_and_quoted_intent_abstains(conn,text,state):
    prompt(conn,'s1',text)
    result=TaskArchetypeService(conn).intent_for_execution('s1')
    assert result.state == state
    assert result.family is None


@pytest.mark.parametrize(('text', 'family', 'score', 'mixed'), [
    ('Implement worker change and run pytest tests.', 'implementation', .65, False),
    ('Test worker behavior.', 'testing', .58, False),
    ('Fix the dependency and run pytest tests.', 'testing', .65, False),
    ('Review this change and implement the feature.', None, .65, True),
    ('Diagnose vulnerabilities and document it.', None, 0, True),
])
def test_execution_group_uses_captured_intent_without_lowering_score_gate(conn, text, family, score, mixed):
    prompt(conn, 's1', text)
    conn.execute("UPDATE execution_units SET source_confidence=.65 WHERE id='s1'")
    TaskArchetypeService(conn).refresh(session_ids={'s1'})
    row = conn.execute("SELECT task_archetype_id,rule_score,mixed,features_json FROM execution_unit_archetypes WHERE execution_unit_id='s1'").fetchone()
    if family:
        assert row[0] == family
    assert row[1] == pytest.approx(score)
    assert bool(row[2]) is mixed
    features = json.loads(row[3])
    assert features['rule_version'] == GROUPING_RULE_VERSION
    assert features['minimum_rule_score'] == .65
    assert features['task_equivalence_verified'] is False
    assert features['task_intent']['basis'] == 'keyword_rules'


def test_obsolete_grouping_refreshes_without_rewriting_captured_steps(conn):
    prompt(conn, 's1', 'Implement worker change and run pytest tests.')
    conn.execute("UPDATE execution_units SET source_confidence=.65 WHERE id='s1'")
    service = TaskArchetypeService(conn)
    service.refresh(session_ids={'s1'})
    before = [tuple(row) for row in conn.execute('SELECT * FROM steps')]
    conn.execute("UPDATE execution_unit_archetypes SET task_archetype_id='testing',features_json=json_set(features_json,'$.rule_version',2),updated_at='9999' WHERE execution_unit_id='s1'")
    assert service.outdated_execution_unit_ids(session_ids={'s1'}) == {'s1'}
    assert service.outdated_execution_unit_ids(session_ids=set()) == set()
    service.refresh()
    assert conn.execute("SELECT task_archetype_id FROM execution_unit_archetypes WHERE execution_unit_id='s1'").fetchone()[0] == 'implementation'
    assert service.outdated_execution_unit_ids() == set()
    assert [tuple(row) for row in conn.execute('SELECT * FROM steps')] == before


def test_captured_intent_does_not_raise_weak_execution_boundary_support(conn):
    prompt(conn, 's1', 'Implement worker change and run pytest tests.')
    conn.execute("UPDATE execution_units SET source_confidence=.4 WHERE id='s1'")
    result = TaskArchetypeService(conn).refresh(session_ids={'s1'})
    assert result['excluded_execution_units'] == 1
    family, score = conn.execute("SELECT task_archetype_id,rule_score FROM execution_unit_archetypes WHERE execution_unit_id='s1'").fetchone()
    assert family == 'implementation' and score == .4


def test_grouping_upgrade_queues_acknowledged_work_without_changing_source(conn):
    from reflect.store.pending_refresh import PendingRefreshState

    prompt(conn, 's1', 'Implement worker change and run pytest tests.')
    TaskArchetypeService(conn).refresh(session_ids={'s1'})
    before = [tuple(row) for row in conn.execute('SELECT * FROM steps')]
    conn.execute("UPDATE execution_unit_archetypes SET features_json=json_set(features_json,'$.rule_version',2) WHERE execution_unit_id='s1'")
    conn.execute("INSERT INTO store_metadata(key,value,updated_at) VALUES('analysis_inputs_v1','old','now')")
    conn.execute("INSERT INTO store_metadata(key,value,updated_at) VALUES('assessed_contract_inputs_v1','old','now')")
    conn.execute('DELETE FROM schema_migrations WHERE version=72')
    assert not PendingRefreshState(conn).capture().pending_for('improvements')
    assert migrate(conn) == [72]
    assert PendingRefreshState(conn).capture().pending_for('improvements') == {'s1'}
    assert PendingRefreshState(conn).capture().step_scope('improvements') == {'s1': None}
    assert conn.execute("SELECT value FROM store_metadata WHERE key='analysis_inputs_v1'").fetchone() is None
    assert conn.execute("SELECT value FROM store_metadata WHERE key='assessed_contract_inputs_v1'").fetchone() is None
    assert [tuple(row) for row in conn.execute('SELECT * FROM steps')] == before
    assert migrate(conn) == []
