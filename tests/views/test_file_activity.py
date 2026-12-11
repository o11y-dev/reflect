import json

import pytest

from reflect.dashboard_sessions import load_session_detail
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite

NOW = '2026-12-10T12:00:00Z'


def seed_activity(db, rows):
    with connect_sqlite(db) as conn:
        migrate(conn)
        conn.execute('INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES(?,?,?,?)', ('s', NOW, NOW, NOW))
        for index, (name, path, status, terminal) in enumerate(rows):
            attrs = {'gen_ai.client.file_path': path, 'reflect.tool.terminal': terminal}
            key = f'call-{index}'
            conn.execute('INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                         (key, 's', index, 'tool_call', NOW, json.dumps(attrs), NOW, NOW))
            conn.execute('INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,raw_attrs_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                         (key, key, 's', name, status, json.dumps(attrs), NOW, NOW))


def test_detail_distinguishes_reads_failed_edits_and_confirmed_mutations(tmp_path):
    db = tmp_path / 'activity.db'
    seed_activity(db, [
        ('Read', 'README.md', 'ok', True),
        ('Write', 'created.py', 'ok', True),
        ('Edit', 'failed.py', 'error', True),
        ('Write', 'pending.py', 'ok', False),
        ('credit_lookup', 'unknown.txt', 'ok', True),
    ])
    detail = load_session_detail(db, 's')
    assert 'file_activity' in detail
    rows = {item['path']: item for item in detail['file_activity']['items']}
    assert [(rows[path]['operation'], rows[path]['state'], rows[path]['mutation_confirmed']) for path in
            ('README.md', 'created.py', 'failed.py', 'pending.py', 'unknown.txt')] == [
        ('read', 'observed', False), ('write', 'observed', True),
        ('edit', 'failed', False), ('write', 'attempted', False), ('unknown', 'observed', False),
    ]
    assert rows['created.py']['evidence_ref'] == {'step_id': 'call-1', 'call_id': 'call-1'}


def test_file_activity_is_bounded_and_discloses_truncation(tmp_path):
    db = tmp_path / 'many.db'
    seed_activity(db, [('Write', f'{index}.py', 'ok', True) for index in range(105)])
    page = load_session_detail(db, 's')['file_activity']
    assert len(page['items']) == 100
    assert page['truncated'] is True
    assert len({row['evidence_ref']['call_id'] for row in page['items']}) == 100


def test_failed_file_hook_does_not_confirm_a_mutation(tmp_path):
    db = tmp_path / 'hook.db'
    seed_activity(db, [])
    with connect_sqlite(db) as conn:
        attrs = {'gen_ai.client.hook.event': 'AfterFileEdit', 'gen_ai.client.file_path': 'failed.py',
                 'gen_ai.client.status': 'error'}
        conn.execute('INSERT INTO steps(id,session_id,seq,type,summary,started_at,raw_attrs_json,created_at,updated_at) '
                     'VALUES(?,?,?,?,?,?,?,?,?)', ('hook','s',1,'file','AfterFileEdit',NOW,json.dumps(attrs),NOW,NOW))
    row = load_session_detail(db, 's')['file_activity']['items'][0]
    assert row['state'] == 'failed'
    assert row['mutation_confirmed'] is False


def test_result_duration_distinguishes_missing_from_captured_zero(tmp_path):
    db = tmp_path / 'duration.db'
    seed_activity(db, [('Read','README.md','ok',True), ('Write','created.py','ok',True)])
    with connect_sqlite(db) as conn:
        conn.execute("UPDATE tool_calls SET duration_ms=0 WHERE id='call-1'")
    results = {event['tool_name']:event for event in load_session_detail(db,'s')['conversation']
               if event['type'] == 'tool_result'}
    assert results['Read']['duration_ms'] is None
    assert results['Write']['duration_ms'] == 0


@pytest.mark.parametrize('native_child',[False,True])
def test_wrapped_file_activity_uses_each_own_result_and_native_identity(tmp_path,native_child):
    from reflect.store.invocations import refresh_invocations
    from tests.store.test_git_activity import add_call

    db = tmp_path / 'wrapped.db'
    with connect_sqlite(db) as conn:
        migrate(conn)
        add_call(conn,'sample','wrapper1','')
        conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='wrapper1'",
                     (json.dumps({'cell.id':'cell','call_id':'wrapper1'}),))
        conn.execute("UPDATE tool_calls SET tool_name='exec',status='ok',input_preview_redacted=?,output_preview_redacted=? WHERE id='wrapper1'",
                     ('text(await Promise.all([tools.Write({path:"good.py"}),tools.Edit({path:"failed.py"}),tools.Edit({path:"pending.py"})]));',
                      json.dumps([{'isError':False},{'isError':True},{}])))
        if native_child:
            add_call(conn,'sample','native2','',result={'isError':False},
                     attrs={'cell.id':'cell','runtime_tool_call_id':'child','reflect.tool.terminal':True})
            conn.execute("UPDATE tool_calls SET tool_name='Write',input_preview_redacted=? WHERE id='native2'",
                         ('{"path":"good.py"}',))
        refresh_invocations(conn,{'sample'})
    rows = {item['path']:item for item in load_session_detail(db,'sample')['file_activity']['items']}
    assert [(rows[p]['state'],rows[p]['mutation_confirmed']) for p in ('good.py','failed.py','pending.py')] == [
        ('observed',True),('failed',False),('attempted',False)]
    if native_child:
        assert rows['good.py']['evidence_ref']['call_id'] == 'native2'
