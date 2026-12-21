"""Source-owned context events survive replay without inventing capture coverage."""
import json

import pytest

from reflect.parsing import _iter_codex_context_spans
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite
from tests.schema_contract import LATEST_SCHEMA_VERSION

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
    assert migrate(db) == list(range(66, LATEST_SCHEMA_VERSION + 1))
    row = db.execute('SELECT memory_id,session_id,legacy_coalesced FROM context_exposures').fetchone()
    assert row == ('m', 's', 1)
    assert migrate(db) == []
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    db.close()


def _tool(conn, ident, name, output, *, status='ok'):
    conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,status,raw_attrs_json,created_at,updated_at) VALUES(?,'s',(SELECT COALESCE(MAX(seq),0)+1 FROM steps WHERE session_id='s'),'tool_call',?,'ok','{}',?,?)", (ident,NOW,NOW,NOW))
    conn.execute("INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,output_preview_redacted,raw_attrs_json,created_at,updated_at) VALUES(?,?,'s',?,?,?,'{}',?,?)", (ident,ident,name,status,json.dumps(output),NOW,NOW))
    conn.execute('UPDATE tool_calls SET raw_attrs_json=? WHERE id=?',(json.dumps({'reflect.tool.terminal':True,'reflect.tool.result_at':NOW}),ident))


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
    attrs = json.dumps({'gen_ai.client.hook.event':'ContextExposure','gen_ai.memory.id':'m','gen_ai.memory.type':'agent_instruction','gen_ai.memory.content_hash':'v1'})
    for seq in (1,2):
        db.execute("INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) VALUES(?,'s',?,'memory_event',?,?,?,?)",(str(seq),seq,NOW,attrs,NOW,NOW))
    db.execute("INSERT INTO memory_exposures(memory_id,session_id,step_id,source,observed_at,created_at,updated_at) VALUES('m','s','2','native',?1,?1,?1)",(NOW,))
    db.commit()
    assert migrate(db) == list(range(66, LATEST_SCHEMA_VERSION + 1))
    profile = ContextEvidenceStore(db).profiles({'s'})['s']
    assert profile.observed_counts == {'instruction':2}
    assert any('coalesced' in reason for reason in profile.warnings)
    assert db.execute('SELECT input_tokens,output_tokens FROM sessions').fetchone() == (120,20)
    assert not db.execute('PRAGMA foreign_key_check').fetchall()
    db.close()


def test_skill_resource_read_is_captured_without_reading_current_files(conn):
    from reflect.context_evidence import ContextEvidenceProjector, ContextEvidenceStore

    _tool(conn,'skill-resource','skills__read',{'resource':'skill://example/SKILL.md','contents':'# Instructions\nRun the checks.'})
    ContextEvidenceProjector(conn).refresh({'s'})
    profile = ContextEvidenceStore(conn).profiles({'s'})['s']
    assert profile.observed_counts == {'skill':1}
    assert profile.artifacts[0]['artifact_id']=='skill://example/SKILL.md'
    assert profile.artifacts[0]['content_hash']


def test_unknown_context_time_cannot_establish_session_inheritance(conn):
    from reflect.context_evidence import ContextEvidenceStore

    conn.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,created_at,updated_at) VALUES('later','s','test','2026-12-08T11:00:00Z','2026-12-08T11:10:00Z',?1,?1)",(NOW,))
    store = ContextEvidenceStore(conn)
    store.record(source_event_id='unknown-time',session_id='s',source='native',artifact_id='i',kind='instruction',observed_at=NOW,scope='session',time_provenance='unavailable')
    assert not store.observed_for_execution('later')
    assert any('times are unavailable' in warning for warning in store.profiles({'s'})['s'].warnings)


def test_rewritten_native_source_retracts_removed_exposures(tmp_path):
    from reflect.store.ingest import ingest_codex_context_file
    from reflect.store.normalize import normalize_pending_raw_events

    path = tmp_path/'rollout.jsonl'
    header = {'type':'session_meta','timestamp':NOW,'payload':{'id':'s','cwd':str(tmp_path)}}
    body = {'type':'response_item','timestamp':NOW,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':f'# AGENTS.md instructions for {tmp_path}/AGENTS.md\n<INSTRUCTIONS>\nReal instructions\n</INSTRUCTIONS>'}]}}
    path.write_text(json.dumps(header)+'\n'+json.dumps(body)+'\n')
    db = connect_sqlite(tmp_path/'rewrite.db')
    migrate(db)
    ingest_codex_context_file(db,file_path=path)
    normalize_pending_raw_events(db)
    assert db.execute("SELECT COUNT(*) FROM context_exposures WHERE state='observed'").fetchone()[0]==1
    body['payload']['content'][0]['text']='Quoted example only, no injected instructions.'
    path.write_text(json.dumps(header)+'\n'+json.dumps(body)+'\n')
    ingest_codex_context_file(db,file_path=path)
    normalize_pending_raw_events(db)
    assert db.execute("SELECT COUNT(*) FROM context_exposures WHERE state='observed'").fetchone()[0]==0
    assert db.execute('SELECT COUNT(*) FROM llm_calls').fetchone()[0]==0
    assert migrate(db)==[]
    db.close()


def test_real_instruction_hash_keeps_fenced_commands(tmp_path):
    from reflect.context_artifacts import codex_context_exposures

    def instruction(command):
        return f'# AGENTS.md instructions for {tmp_path}/AGENTS.md\n<INSTRUCTIONS>\nRun:\n```sh\n{command}\n```\n</INSTRUCTIONS>'
    a,b = (codex_context_exposures(instruction(command),workspace_root=tmp_path)[0] for command in ('pytest','ruff check .'))
    assert a.content_hash != b.content_hash


def test_pretool_reads_and_invalid_context_replies_do_not_prove_delivery(conn):
    from reflect.context_evidence import ContextEvidenceProjector, ContextEvidenceStore

    _tool(conn,'pre','Read',{'unused':True})
    conn.execute("UPDATE tool_calls SET raw_attrs_json=?,input_preview_redacted=? WHERE id='pre'",(json.dumps({'gen_ai.client.hook.event':'PreToolUse'}),json.dumps({'file_path':'/project/skill/SKILL.md'})))
    _tool(conn,'invalid','reflect_context',{})
    ContextEvidenceProjector(conn).refresh({'s'})
    profile = ContextEvidenceStore(conn).profiles({'s'})['s']
    assert profile.observed_counts == {}
    assert profile.other_counts == {'attempted':1}
    assert profile.coverage == []


def test_partial_reply_and_replaced_failure_do_not_keep_complete_receipts(conn):
    from reflect.context_evidence import ContextEvidenceProjector, ContextEvidenceStore

    _tool(conn,'reply','reflect_context',{'selected_skills':[{'skill_id':'skill','instructions':'Excerpt','content_hash':'full-version','instructions_truncated':True}]})
    projector = ContextEvidenceProjector(conn)
    projector.refresh({'s'})
    profile = ContextEvidenceStore(conn).profiles({'s'})['s']
    assert profile.coverage[0]['state']=='partial'
    artifact = profile.artifacts[0]
    assert artifact['content_hash'] != artifact['version_hash'] == 'full-version'
    assert artifact['capture_state']=='partial'
    conn.execute("UPDATE tool_calls SET status='error' WHERE id='reply'")
    projector.refresh({'s'})
    profile = ContextEvidenceStore(conn).profiles({'s'})['s']
    assert profile.observed_counts=={}
    assert profile.coverage==[]


def test_upgrade_projects_retained_tool_replies_without_raw_reingestion(tmp_path):
    from unittest.mock import patch

    from reflect.context_evidence import ContextEvidenceStore
    from reflect.store.migrate import load_migrations

    db = connect_sqlite(tmp_path/'retained-reply.db')
    with patch('reflect.store.migrate.load_migrations',return_value=[m for m in load_migrations() if m.version<=65]):
        migrate(db)
    db.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s',?1,?1,?1)",(NOW,))
    _tool(db,'delivery','reflect_context',{'memories':[{'id':'retained','content':'Actual delivery'}]})
    db.commit()
    assert db.execute('SELECT COUNT(*) FROM raw_events').fetchone()[0]==0
    assert migrate(db)==list(range(66, LATEST_SCHEMA_VERSION + 1))
    assert ContextEvidenceStore(db).profiles({'s'})['s'].observed_counts=={'memory':1}
    assert migrate(db)==[]
    db.close()


def test_native_context_decoder_upgrade_does_not_double_count_old_envelopes(tmp_path):
    from reflect.store.ingest import (
        SourceFingerprint,
        SourceIngestionState,
        _ingest_spans,
        ingest_codex_context_file,
    )
    from reflect.store.normalize import normalize_pending_raw_events

    path = tmp_path/'rollout.jsonl'
    records = [{'type':'session_meta','timestamp':NOW,'payload':{'id':'s','cwd':str(tmp_path)}},
        {'type':'response_item','timestamp':NOW,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':f'# AGENTS.md instructions for {tmp_path}/AGENTS.md\n<INSTRUCTIONS>\nRun tests.\n</INSTRUCTIONS>'}]}}]
    path.write_text(''.join(json.dumps(row)+'\n' for row in records))
    source = f'native_context:codex:{path}'
    db = connect_sqlite(tmp_path/'decoder.db')
    migrate(db)
    old = [span for span in _iter_codex_context_spans(path) if span['attributes'].get('gen_ai.memory.id')]
    for span in old:
        span['attributes'].pop('reflect.time.provenance')
    _ingest_spans(db,spans=old,source=source,source_type='native_context')
    normalize_pending_raw_events(db)
    SourceIngestionState(db).record(source,'native_context',SourceFingerprint.from_path(path),processed_offset_bytes=path.stat().st_size,checkpoint_tail_sha256='')
    db.execute('UPDATE source_ingestion_state SET decoder_version=2 WHERE source_id=?',(source,))
    db.commit()
    statements = []
    db.set_trace_callback(statements.append)
    ingest_codex_context_file(db,file_path=path)
    db.set_trace_callback(None)
    replay = next(sql for sql in statements if sql.startswith('UPDATE raw_events') and 'reflect.context.coverage.scope' in sql)
    plan = db.execute('EXPLAIN QUERY PLAN ' + replay).fetchall()
    assert any('source_id=?' in row[3] for row in plan), (replay, [tuple(row) for row in plan])
    normalize_pending_raw_events(db)
    assert db.execute("SELECT COUNT(*) FROM context_exposures WHERE state='observed'").fetchone()[0]==1
    ingest_codex_context_file(db,file_path=path)
    normalize_pending_raw_events(db)
    assert db.execute("SELECT COUNT(*) FROM context_exposures WHERE state='observed'").fetchone()[0]==1
    db.close()


def test_native_context_append_decodes_only_new_bytes(tmp_path,monkeypatch):
    import reflect.store.ingest as ingest
    from reflect.store.normalize import normalize_pending_raw_events

    path = tmp_path/'rollout.jsonl'
    path.write_text(json.dumps({'type':'session_meta','timestamp':NOW,'payload':{'id':'s','cwd':str(tmp_path)}})+'\n')
    original = ingest._iter_codex_context_spans
    offsets = []
    def captured(path,**kwargs):
        offsets.append(kwargs['start_offset'])
        return original(path,**kwargs)
    monkeypatch.setattr(ingest,'_iter_codex_context_spans',captured)
    db = connect_sqlite(tmp_path/'append.db')
    migrate(db)
    ingest.ingest_codex_context_file(db,file_path=path)
    normalize_pending_raw_events(db)
    previous_size = path.stat().st_size
    with path.open('a') as stream:
        stream.write(json.dumps({'type':'response_item','timestamp':NOW,'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':f'# AGENTS.md instructions for {tmp_path}/AGENTS.md\n<INSTRUCTIONS>\nLate instructions\n</INSTRUCTIONS>'}]}})+'\n')
    ingest.ingest_codex_context_file(db,file_path=path)
    normalize_pending_raw_events(db)
    assert offsets == [0,previous_size]
    assert db.execute("SELECT COUNT(*) FROM context_exposures WHERE state='observed'").fetchone()[0]==1
    assert db.execute('SELECT COUNT(*) FROM context_capture_receipts').fetchone()[0]==2
    db.close()


def test_delivery_after_closed_execution_is_not_earlier_task_exposure(conn):
    from reflect.context_evidence import ContextEvidenceStore

    conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES('dispatch','s',1,'tool_call','2026-12-08T09:00:00Z',?1,?1)",(NOW,))
    conn.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,created_at,updated_at) VALUES('task','s','test','2026-12-08T09:00:00Z','2026-12-08T09:30:00Z',?1,?1)",(NOW,))
    conn.execute("INSERT INTO execution_unit_steps(execution_unit_id,session_id,step_id,created_at) VALUES('task','s','dispatch',?)",(NOW,))
    store = ContextEvidenceStore(conn)
    store.record(source_event_id='late-reply',session_id='s',step_id='dispatch',source='reflect_context',artifact_id='m',kind='memory',observed_at=NOW)
    assert not store.observed_for_execution('task')


def test_paired_reply_uses_result_time_and_survives_a_late_invocation(conn):
    from datetime import datetime

    from reflect.context_evidence import ContextEvidenceStore
    from reflect.store.ingest import _ingest_spans
    from reflect.store.normalize import normalize_pending_raw_events

    start = int(datetime.fromisoformat(NOW.replace('Z','+00:00')).timestamp()*1e9)
    def ingest(ident,event,offset,**extra):
        attrs = {'gen_ai.client.name':'codex','gen_ai.session.id':'s','gen_ai.client.tool_name':'reflect_context',
                 'gen_ai.tool.call.id':'paired','gen_ai.client.hook.event':event,'gen_ai.client.status':'ok',**extra}
        _ingest_spans(conn,spans=[{'name':event,'traceId':'trace','spanId':ident,
            'start_time_ns':start+offset,'end_time_ns':start+offset,'attributes':attrs}],source='paired',source_type='otlp_traces_json')
        assert normalize_pending_raw_events(conn)['failed']==0
    ingest('pre','PreToolUse',0,**{'reflect.tool.terminal':False})
    ingest('post','PostToolUse',60_000_000_000,**{'gen_ai.client.tool.output':json.dumps({'memories':[{'id':'delivered','content':'Actual reply'}]})})
    row = conn.execute("SELECT observed_at FROM context_exposures WHERE state='observed'").fetchone()
    assert row[0].startswith('2026-12-08T10:01:00')
    ingest('late-pre','PreToolUse',1,**{'reflect.tool.terminal':False})
    assert ContextEvidenceStore(conn).profiles({'s'})['s'].observed_counts=={'memory':1}


def test_epoch_placeholder_does_not_establish_context_timing(conn):
    from reflect.context_evidence import ContextEvidenceStore

    store = ContextEvidenceStore(conn)
    store.record(source_event_id='missing-time',session_id='s',source='native',artifact_id='instruction',kind='instruction',observed_at='1970-01-01T00:00:00Z',scope='session')
    assert any('times are unavailable' in warning for warning in store.profiles({'s'})['s'].warnings)


def test_recording_a_memory_artifact_does_not_prove_context_delivery(tmp_path):
    from reflect.context_evidence import ContextEvidenceStore
    from reflect.store.ingest import _ingest_spans
    from reflect.store.normalize import normalize_pending_raw_events

    db = connect_sqlite(tmp_path/'memory-write.db')
    migrate(db)
    _ingest_spans(db,spans=[{'name':'MemoryWrite','traceId':'trace','spanId':'write',
        'start_time_ns':1796724000000000000,'end_time_ns':1796724000000000000,
        'attributes':{'gen_ai.session.id':'s','gen_ai.client.name':'codex','gen_ai.client.hook.event':'MemoryWrite',
                      'gen_ai.memory.id':'generated-memory','gen_ai.memory.type':'instruction'}}],source='memory',source_type='local_spans_jsonl')
    assert normalize_pending_raw_events(db)['failed']==0
    profile = ContextEvidenceStore(db).profiles({'s'})['s']
    assert profile.observed_counts=={}
    assert profile.other_counts=={'mentioned':1}
    assert profile.exposure=='unknown'
    db.close()


@pytest.mark.parametrize("exit_code, expected", [(0, "observed"), (1, "attempted")])
def test_context_refresh_limits_step_reads_and_removes_stale_evidence(conn, exit_code, expected):
    from reflect.context_evidence import ContextEvidenceProjector

    _tool(conn, "search", "Search", {"memories": [{"id": "irrelevant", "content": "example"}]})
    _tool(conn, "ordinary", "Read", {})
    _tool(conn, "command", "functions.exec_command", {})
    conn.execute("UPDATE tool_calls SET input_preview_redacted=? WHERE id='ordinary'",
                 (json.dumps({"path": "/project/README.md"}),))
    attrs = {"reflect.tool.terminal": True, "process.exit.code": exit_code,
             "gen_ai.client.command": "cat /project/SKILL.md"}
    conn.execute("UPDATE tool_calls SET raw_attrs_json=? WHERE id='command'", (json.dumps(attrs),))
    conn.execute("UPDATE steps SET ended_at=?, raw_attrs_json=? WHERE id='command'",
                 (NOW, json.dumps({"reflect.tool.terminal": True})))

    projector = ContextEvidenceProjector(conn)
    statements = []
    conn.set_trace_callback(statements.append)
    projector.refresh({"s"})
    conn.set_trace_callback(None)
    lookups = [sql for sql in statements if "FROM steps WHERE id=" in sql]
    assert len(lookups) == 1 and "'command'" in lookups[0]
    assert conn.execute("SELECT state, time_provenance FROM context_exposures").fetchall() == [(expected, "observed")]

    conn.execute("UPDATE tool_calls SET tool_name='Search' WHERE id='command'")
    projector.refresh({"s"})
    assert conn.execute("SELECT COUNT(*) FROM context_exposures").fetchone()[0] == 0
