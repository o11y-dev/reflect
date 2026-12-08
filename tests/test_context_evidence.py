"""Source-owned context events survive replay without inventing capture coverage."""
import json

import pytest

from reflect.parsing import _iter_codex_context_spans
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite

NOW = '2026-12-08T10:00:00Z'


@pytest.fixture
def conn(tmp_path):
    db = connect_sqlite(tmp_path / 'context.db')
    migrate(db)
    db.execute("INSERT INTO sessions(id,status,started_at,created_at,updated_at) VALUES('s','completed',?1,?1,?1)", (NOW,))
    db.commit()
    yield db
    db.close()


def test_repeated_context_deliveries_are_events_and_replay_is_idempotent(conn):
    from reflect.context_evidence import ContextEvidenceStore

    store = ContextEvidenceStore(conn)
    for event, at in [('first', NOW), ('second', '2026-12-08T10:10:00Z'), ('first', NOW)]:
        store.record(source_event_id=event, session_id='s', source='native',
                     artifact_id='instructions', kind='instruction', observed_at=at, content_hash='v1')
    rows = conn.execute('SELECT observed_at FROM context_exposures ORDER BY observed_at').fetchall()
    assert rows == [(NOW,), ('2026-12-08T10:10:00Z',)]
    profile = store.profiles({'s'})['s']
    assert profile.observed_counts == {'instruction': 2}
    assert len(profile.artifacts) == 1
    assert profile.coverage_state == 'unknown'
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='memory_exposures'").fetchone()


def test_selected_and_failed_skill_reads_do_not_become_observed_context(conn):
    from reflect.context_evidence import ContextEvidenceStore

    store = ContextEvidenceStore(conn)
    for event, state in [('selected', 'offered'), ('failed', 'attempted')]:
        store.record(source_event_id=event, session_id='s', source='reflect_context',
                     artifact_id='skill', kind='skill', observed_at=NOW, state=state)
    profile = store.profiles({'s'})['s']
    assert profile.observed_counts == {}
    assert profile.coverage_state == 'unknown'
    assert profile.other_counts == {'attempted': 1, 'offered': 1}


def test_declared_source_coverage_never_claims_hidden_context_absence(conn):
    from reflect.context_evidence import ContextEvidenceStore

    store = ContextEvidenceStore(conn)
    store.record_coverage(source_key='native-file', session_id='s',
        declared_scope='native_context_envelopes', decoder_version=3, checkpoint='100',
        started_at=NOW, ended_at='2026-12-08T10:05:00Z', state='complete_for_source')
    profile = store.profiles({'s'})['s']
    assert profile.coverage_state == 'partial'
    assert profile.coverage[0]['state'] == 'complete_for_source'
    assert profile.exposure == 'unknown'


def test_codex_context_after_record_64_and_capture_receipt_are_retained(tmp_path):
    path = tmp_path / 'rollout.jsonl'
    records = [{'type': 'session_meta', 'timestamp': NOW, 'payload': {'id': 's', 'cwd': str(tmp_path)}}]
    records += [{'type': 'event_msg', 'timestamp': NOW, 'payload': {'type': 'token_count'}} for _ in range(70)]
    instructions = f'# AGENTS.md instructions for {tmp_path}/AGENTS.md\n\n<INSTRUCTIONS>\nRun the checks.\n</INSTRUCTIONS>'
    records.append({'type': 'response_item', 'timestamp': NOW, 'payload': {
        'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': instructions}]}})
    path.write_text(''.join(json.dumps(record) + '\n' for record in records))
    spans = list(_iter_codex_context_spans(path))
    exposures = [s for s in spans if s['attributes'].get('gen_ai.memory.id')]
    assert len(exposures) == 1
    coverage = [s for s in spans if s['attributes'].get('reflect.context.coverage.scope')]
    assert len(coverage) == 1
    assert coverage[0]['attributes']['reflect.context.coverage.records'] == 72


def test_quoted_instruction_envelope_is_not_injected_context(tmp_path):
    from reflect.context_artifacts import codex_context_exposures

    quoted = f'Example only:\n```\n# AGENTS.md instructions for {tmp_path}/AGENTS.md\n<INSTRUCTIONS>\nDo something.\n</INSTRUCTIONS>\n```'
    assert codex_context_exposures(quoted, workspace_root=tmp_path) == ()


def test_context_migration_keeps_lost_history_explicit(tmp_path):
    from unittest.mock import patch

    from reflect.store.migrate import load_migrations

    db = connect_sqlite(tmp_path / 'legacy.db')
    old = [m for m in load_migrations() if m.version <= 65]
    with patch('reflect.store.migrate.load_migrations', return_value=old):
        migrate(db)
    db.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s',?1,?1,?1)", (NOW,))
    db.execute("INSERT INTO memories(id,scope,type,source,confidence,created_at,updated_at) VALUES('m','project','memory','native',1,?1,?1)", (NOW,))
    db.execute("INSERT INTO memory_exposures(memory_id,session_id,source,observed_at,created_at,updated_at) VALUES('m','s','native',?1,?1,?1)", (NOW,))
    db.commit()
    assert migrate(db) == [66]
    row = db.execute('SELECT memory_id,session_id,legacy_coalesced FROM context_exposures').fetchone()
    assert row == ('m', 's', 1)
    assert migrate(db) == []
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    db.close()


def _tool(conn, ident, name, output, *, status='ok'):
    conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,status,raw_attrs_json,created_at,updated_at) VALUES(?,'s',(SELECT COALESCE(MAX(seq),0)+1 FROM steps WHERE session_id='s'),'tool_call',?,'ok','{}',?,?)", (ident,NOW,NOW,NOW))
    conn.execute("INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,output_preview_redacted,raw_attrs_json,created_at,updated_at) VALUES(?,?,'s',?,?,?,'{}',?,?)", (ident,ident,name,status,json.dumps(output),NOW,NOW))


def test_actual_memory_reply_without_memory_record_is_observed_and_replays(conn):
    from reflect.context_evidence import ContextEvidenceProjector, ContextEvidenceStore

    _tool(conn,'delivery','reflect_context',{'memories':[{'id':'remote-memory','content':'Actual reply','content_hash':'v1'}]})
    projector = ContextEvidenceProjector(conn)
    projector.refresh({'s'})
    projector.refresh({'s'})
    profile = ContextEvidenceStore(conn).profiles({'s'})['s']
    assert profile.observed_counts == {'memory':1}
    assert profile.coverage[0]['declared_scope'] == 'reflect_context_reply'
    assert profile.artifacts[0]['memory_id'] is None
    conn.execute("DELETE FROM sessions WHERE id='s'")
    assert conn.execute('SELECT COUNT(*) FROM context_exposures').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM context_capture_receipts').fetchone()[0] == 0


def test_selected_skill_without_delivered_instructions_and_failed_reply_are_not_observed(conn):
    from reflect.context_evidence import ContextEvidenceProjector, ContextEvidenceStore

    _tool(conn,'empty','reflect_context',{'selected_skills':[{'skill_id':'skill'}]})
    _tool(conn,'failed','reflect_context',{'memories':[{'id':'m','content':'text'}]},status='error')
    ContextEvidenceProjector(conn).refresh({'s'})
    assert ContextEvidenceStore(conn).profiles({'s'})['s'].observed_counts == {}


def test_session_context_is_available_only_after_observed_delivery(conn):
    from reflect.context_evidence import ContextEvidenceStore

    conn.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,created_at,updated_at) VALUES('early','s','test','2026-12-08T09:00:00Z','2026-12-08T09:10:00Z',?1,?1)",(NOW,))
    conn.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,created_at,updated_at) VALUES('later','s','test','2026-12-08T11:00:00Z','2026-12-08T11:10:00Z',?1,?1)",(NOW,))
    store = ContextEvidenceStore(conn)
    store.record(source_event_id='instruction',session_id='s',source='native',artifact_id='i',kind='instruction',observed_at=NOW,scope='session')
    assert not store.observed_for_execution('early')
    assert store.observed_for_execution('later')


def test_truncated_native_context_receipt_is_partial(tmp_path):
    path = tmp_path / 'rollout.jsonl'
    path.write_text(json.dumps({'type':'session_meta','timestamp':NOW,'payload':{'id':'s'}}) + '\n{"type":')
    receipt = list(_iter_codex_context_spans(path))[-1]['attributes']
    assert receipt['reflect.context.coverage.state'] == 'partial'


def test_migration_recovers_retained_repeated_events_without_replaying_tokens(tmp_path):
    from unittest.mock import patch

    from reflect.context_evidence import ContextEvidenceStore
    from reflect.store.migrate import load_migrations

    db = connect_sqlite(tmp_path / 'retained.db')
    with patch('reflect.store.migrate.load_migrations',return_value=[m for m in load_migrations() if m.version<=65]):
        migrate(db)
    db.execute("INSERT INTO sessions(id,started_at,input_tokens,output_tokens,created_at,updated_at) VALUES('s',?1,120,20,?1,?1)",(NOW,))
    db.execute("INSERT INTO memories(id,scope,type,source,confidence,created_at,updated_at) VALUES('m','project','agent_instruction','native',1,?1,?1)",(NOW,))
    attrs = json.dumps({'gen_ai.memory.id':'m','gen_ai.memory.type':'agent_instruction','gen_ai.memory.content_hash':'v1'})
    for seq in (1,2):
        db.execute("INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) VALUES(?,'s',?,'memory_event',?,?,?,?)",(str(seq),seq,NOW,attrs,NOW,NOW))
    db.execute("INSERT INTO memory_exposures(memory_id,session_id,step_id,source,observed_at,created_at,updated_at) VALUES('m','s','2','native',?1,?1,?1)",(NOW,))
    db.commit()
    assert migrate(db) == [66]
    profile = ContextEvidenceStore(db).profiles({'s'})['s']
    assert profile.observed_counts == {'instruction':2}
    assert any('coalesced' in reason for reason in profile.warnings)
    assert db.execute('SELECT input_tokens,output_tokens FROM sessions').fetchone() == (120,20)
    assert not db.execute('PRAGMA foreign_key_check').fetchall()
    db.close()
