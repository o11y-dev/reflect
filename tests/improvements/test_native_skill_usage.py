"""Skill evidence must survive native decoding and canonical call reconciliation."""
from __future__ import annotations

import json

import pytest

from reflect.improvements.skills import SkillRegistryService
from reflect.store.graph_normalize import rebuild_graph
from reflect.store.ingest import ingest_native_session_file
from reflect.store.normalize import normalize_pending_raw_events
from reflect.views.report_tabs import build_report_tab
from tests.schema_contract import LATEST_SCHEMA_VERSION


@pytest.fixture
def native_skills(tmp_path, request):
    from unittest.mock import patch

    from reflect.store.migrate import load_migrations
    from reflect.store.sqlite import connect_sqlite

    conn = connect_sqlite(tmp_path / 'reflect.db')
    versions = load_migrations()
    if getattr(request, 'param', None) == 66:
        versions = [version for version in versions if version.version <= 66]
    with patch('reflect.store.migrate.load_migrations', return_value=versions):
        registry = SkillRegistryService(conn)
    path = tmp_path / 'repo/.agents/skills/verify-first/SKILL.md'
    path.parent.mkdir(parents=True)
    path.write_text('---\nname: verify-first\ndescription: Verify changes\n---\nRun tests.\n')
    registry.sync_paths([path])
    yield conn, registry, path
    conn.close()


def ingest(native_skills, agent, calls, *, prompt='Inspect this fixture.', legacy=False):
    conn, registry, path = native_skills
    sid = f'native-skills-{agent}'
    def record(kind, payload, second):
        return {'type': kind, 'timestamp': f'2026-12-08T12:00:{second:02d}Z', 'payload': payload}

    if agent == 'codex':
        rows = [record('session_meta', {'id': sid, 'cwd': str(path.parents[3]), 'source': 'cli'}, 0),
                record('response_item', {'type': 'message', 'role': 'user',
                    'content': [{'type': 'input_text', 'text': prompt}]}, 1)]
        for index, (name, arguments, output, failed) in enumerate(calls):
            call_id = f'{sid}-{index}'
            invocation = {'type':'custom_tool_call','name':name,'call_id':call_id,'input':arguments} if isinstance(arguments,str) else {
                'type':'function_call','name':name,'call_id':call_id,'arguments':json.dumps(arguments)}
            rows.append(
                record('response_item', invocation, 2+index*2))
            if output is not None:
                rows.append(record('response_item', {'type': 'custom_tool_call_output' if isinstance(arguments,str) else 'function_call_output', 'call_id': call_id,
                    'output': json.dumps({'exit_code': 1 if failed else 0, 'output': output})}, 3+index*2))
    else:
        def claude(kind, message, second):
            return {'type': kind, 'uuid': f'{sid}-{second}', 'sessionId': sid,
                    'cwd': str(path.parents[3]), 'timestamp': f'2026-12-08T12:00:{second:02d}Z', 'message': message}
        rows = [claude('user', {'role': 'user', 'content': prompt}, 0)]
        for index, (name, arguments, output, failed) in enumerate(calls):
            call_id = f'{sid}-{index}'
            rows.extend([
                claude('assistant', {'role': 'assistant', 'id': call_id, 'model': 'claude-sonnet-4',
                    'content': [{'type': 'tool_use', 'id': call_id, 'name': name, 'input': arguments}]}, 1+index*2),
                claude('user', {'role': 'user', 'content': [{'type': 'tool_result',
                    'tool_use_id': call_id, 'content': output, 'is_error': failed}]}, 2+index*2),
            ])
    source = path.parents[3] / f'{sid}.jsonl'
    source.write_text(''.join(json.dumps(row)+'\n' for row in rows))
    ingest_native_session_file(conn, file_path=source, agent=agent)
    if legacy:
        from unittest.mock import patch

        with (patch('reflect.store.normalize.refresh_skill_invocation_names'),
              patch('reflect.store.normalize.pending_project_repairs', return_value=set())):
            assert normalize_pending_raw_events(conn)['failed'] == 0
    else:
        assert normalize_pending_raw_events(conn)['failed'] == 0
    rebuild_graph(conn)
    if legacy:
        registry.sync_paths([path])
        registry.sync_usage()
    else:
        registry.refresh(scan_paths=[path])
    return sid, {} if legacy else build_report_tab(conn, 'tools', session_ids={sid})


def test_native_sed_range_read_is_observed(native_skills):
    _, registry, path = native_skills
    _, tools = ingest(native_skills, 'codex', [
        ('exec_command', {'cmd': f"sed -n '1,40p' {path}"}, path.read_text(), False),
    ])
    assert tools['skills_by_count'] == {'verify-first': 1}
    occurrences = registry.show('verify-first').usage_occurrences
    assert len(occurrences) == 1
    assert occurrences[0].evidence['relationship'] == 'loaded'
    assert occurrences[0].skill_version_id is None


@pytest.mark.parametrize('command', [
    "sed -n '1,40p' PATH; true",
    "sed -i '1,40p' PATH",
    "sed -n '1,40d' PATH",
    "sed -n '1,40p;w /tmp/copy' PATH",
])
def test_sed_does_not_claim_a_confirmed_read_for_other_scripts(native_skills, command):
    _, _, path = native_skills
    _, tools = ingest(native_skills, 'codex', [
        ('exec_command', {'cmd': command.replace('PATH', str(path))}, '', False),
    ])
    assert tools['skills_by_count'] == {}


def test_repeated_native_reads_do_not_add_dispatch_attempts(native_skills):
    _, registry, path = native_skills
    _, tools = ingest(native_skills, 'codex', [
        ('exec_command', {'cmd': f'cat {path}'}, path.read_text(), False),
        ('exec_command', {'cmd': f'cat {path}'}, path.read_text(), False),
    ])
    assert tools['skills_by_count'] == {'verify-first': 2}
    assert tools['skill_attempts_by_count'] == {}
    assert len(registry.show('verify-first').usage_occurrences) == 2


def test_appended_result_replaces_the_scoped_dispatch_attempt(native_skills):
    conn, registry, path = native_skills
    sid, tools = ingest(native_skills, 'codex', [('exec_command', {'cmd': f'cat {path}'}, None, False)])
    assert tools['skill_attempts_by_count'] == {'verify-first': 1}
    source = path.parents[3] / f'{sid}.jsonl'
    with source.open('a') as stream:
        stream.write(json.dumps({'type':'response_item','timestamp':'2026-12-08T12:00:03Z',
            'payload':{'type':'function_call_output','call_id':sid+'-0',
                       'output':json.dumps({'exit_code':0,'output':path.read_text()})}})+'\n')
    ingest_native_session_file(conn,file_path=source,agent='codex')
    assert normalize_pending_raw_events(conn)['failed'] == 0
    result_step = conn.execute("SELECT id FROM steps WHERE session_id=? AND json_extract(raw_attrs_json,'$.\"gen_ai.client.hook.event\"')='PostToolUse'",(sid,)).fetchone()[0]
    registry.sync_usage(step_ids={result_step})
    tools = build_report_tab(conn,'tools',session_ids={sid})
    assert tools['skills_by_count'] == {'verify-first':1}
    assert tools['skill_attempts_by_count'] == {}
    assert len(registry.show('verify-first').usage_occurrences) == 1


@pytest.mark.parametrize('agent,tool_name,arguments', [
    ('codex', 'exec_command', {'cmd': 'cat PATH'}),
    ('claude', 'Read', {'file_path': 'PATH'}),
])
def test_observed_skill_load_is_not_also_a_graph_mention(native_skills, agent, tool_name, arguments):
    _, _, path = native_skills
    arguments = json.loads(json.dumps(arguments).replace('PATH', str(path)))
    _, tools = ingest(native_skills, agent, [(tool_name, arguments, path.read_text(), False)],
                      prompt='Consider the `verify-first` skill.')
    assert tools['skills_by_count'] == {'verify-first': 1}
    # The prompt is a separate mention; the attributed tool reference is not.
    assert tools['skill_mentions_by_count'] == {'verify-first': 1}


@pytest.mark.parametrize('ambiguous', [False, True])
def test_named_invocation_is_observed_without_assigning_registry_identity(native_skills, ambiguous):
    conn, registry, path = native_skills
    if ambiguous:
        other = path.parents[4] / 'other/skills/verify-first/SKILL.md'
        other.parent.mkdir(parents=True)
        other.write_text(path.read_text())
        registry.sync_paths([path, other])
    _, tools = ingest(native_skills, 'claude', [
        ('Skill', {'skill': 'verify-first'}, 'Launching skill: verify-first', False),
    ])
    assert tools['skills_by_count'] == {'verify-first': 1}
    assert tools['skill_unresolved_invocations_by_count'] == {'verify-first': 1}
    assert tools['skill_mentions_by_count'] == {}
    assert all(registry.show(skill.id).usage_occurrences == [] for skill in registry.list())
    assert conn.execute('SELECT COUNT(*) FROM skills').fetchone()[0] == (2 if ambiguous else 1)
    conn.execute('DELETE FROM skills')
    assert build_report_tab(conn, 'tools')['skill_unresolved_invocations_by_count'] == {'verify-first':1}


@pytest.mark.parametrize('tool_name', ['Skill', 'functions.Skill', 'mcp__plugin__use_skill'])
def test_explicit_skill_identity_is_counted_once_and_keeps_unknown_version(native_skills, tool_name):
    _, registry, _ = native_skills
    skill_id = registry.resolve_id('verify-first')
    _, tools = ingest(native_skills, 'claude', [
        (tool_name, {'skill': 'verify-first', 'skill_id': skill_id}, 'Launched', False),
    ])
    assert tools['skills_by_count'] == {'verify-first':1}
    assert tools['skill_unresolved_invocations_by_count'] == {}
    occurrences = registry.show(skill_id).usage_occurrences
    assert len(occurrences) == 1
    assert occurrences[0].evidence['relationship'] == 'invoked'
    assert occurrences[0].skill_version_id is None


def test_wrapped_named_invocation_uses_compact_call_metadata(native_skills):
    _, tools = ingest(native_skills, 'codex', [
        ('exec', 'text(await tools.use_skill({skill:"verify-first"}));', 'Launched', False),
    ])
    assert tools['skills_by_count'] == {'verify-first':1}
    assert tools['skill_unresolved_invocations_by_count'] == {'verify-first':1}
    assert tools['skill_mentions_by_count'] == {}


def test_compact_invocation_name_uses_retained_input_and_retracts_corrections(native_skills):
    from reflect.store.invocations import refresh_skill_invocation_names

    conn, _, _ = native_skills
    sid, _ = ingest(native_skills, 'claude', [('Skill', {'skill':'verify-first'}, 'Launched', False)])
    conn.execute("UPDATE tool_calls SET raw_attrs_json='{}' WHERE session_id=?", (sid,))
    refresh_skill_invocation_names(conn, session_ids={sid})
    assert build_report_tab(conn,'tools',session_ids={sid})['skill_unresolved_invocations_by_count'] == {'verify-first':1}
    conn.execute('UPDATE tool_calls SET input_preview_redacted=NULL WHERE session_id=?', (sid,))
    refresh_skill_invocation_names(conn, session_ids={sid})
    assert build_report_tab(conn,'tools',session_ids={sid})['skill_unresolved_invocations_by_count'] == {}


def test_session_named_invocation_keeps_identity_unknown(native_skills):
    from pathlib import Path

    from reflect.dashboard_sessions import load_session_detail

    conn, _, path = native_skills
    sid, _ = ingest(native_skills, 'claude', [
        ('Skill', {'skill': 'verify-first'}, 'Launching skill: verify-first', False),
    ])
    db = Path(conn.execute('PRAGMA database_list').fetchone()[2])
    inventory = load_session_detail(db, sid)['tool_inventory']
    assert inventory['total_skill_calls'] == 1
    assert len(inventory['skills']) == 1
    assert inventory['skills'][0]['unresolved_invocation_count'] == 1


@pytest.mark.parametrize('native_skills', [66], indirect=True)
def test_upgrade_repairs_retained_skill_evidence_without_touching_reports_or_tokens(native_skills):
    from reflect.store.migrate import migrate

    conn, registry, path = native_skills
    sid, _ = ingest(native_skills, 'codex', [
        ('exec_command', {'cmd': f'cat {path}'}, path.read_text(), False),
        ('exec_command', {'cmd': f"sed -n '1,40p' {path}"}, path.read_text(), False),
    ], legacy=True)
    named_sid, _ = ingest(native_skills, 'claude', [('Skill', {'skill': 'verify-first'}, 'Launched', False)], legacy=True)
    owner = conn.execute('SELECT step_id FROM tool_calls WHERE session_id=? ORDER BY logical_call_id', (sid,)).fetchall()
    invocation = conn.execute('SELECT step_id,id FROM tool_calls WHERE session_id=?', (named_sid,)).fetchone()
    orphan = conn.execute("SELECT id FROM steps WHERE session_id=? AND id NOT IN (SELECT step_id FROM tool_calls WHERE session_id=?) AND type='tool_call' LIMIT 1", (sid,sid)).fetchone()
    conn.execute("DELETE FROM skill_usage WHERE json_extract(evidence_json,'$.step_id')=?", (owner[1][0],))
    skill_id = registry.resolve_id('verify-first')
    for ident, session_id, source_kind, state, evidence in [
        ('stale-attempt', sid, 'canonical_step', 'observed', {'step_id':orphan[0],'relationship':'load_attempted'}),
        ('stale-identity', named_sid, 'canonical_step', 'inferred', {'step_id':invocation[0],'tool_call_id':invocation[1],'relationship':'mentioned'}),
        ('reported', sid, 'mcp_task_run', 'reported', {'relationship':'invoked'}),
        ('legacy', sid, 'legacy', 'inferred', {'relationship':'mentioned'}),
    ]:
        conn.execute("INSERT INTO skill_usage(id,skill_id,session_id,source_kind,source_id,state,evidence_json,observed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'2026-12-08','2026-12-08','2026-12-08')",
                     (ident,skill_id,session_id,source_kind,ident,state,json.dumps(evidence)))
    conn.execute("INSERT INTO llm_calls(id,step_id,session_id,input_tokens,output_tokens,created_at,updated_at) VALUES('usage',?,?,37,11,'2026-12-08','2026-12-08')", (owner[0][0],sid))
    conn.commit()

    assert migrate(conn) == list(range(67, LATEST_SCHEMA_VERSION + 1))
    assert conn.execute("SELECT COUNT(*) FROM skill_usage WHERE id LIKE 'stale-%'").fetchone()[0] == 0
    assert conn.execute("SELECT id,state FROM skill_usage WHERE id IN ('reported','legacy') ORDER BY id").fetchall() == [('legacy','inferred'),('reported','reported')]
    assert conn.execute("SELECT input_tokens,output_tokens FROM llm_calls WHERE id='usage'").fetchone() == (37,11)
    tools = build_report_tab(conn, 'tools', session_ids={sid})
    assert tools['skills_by_count'] == {'verify-first':2}
    assert tools['skill_attempts_by_count'] == {}
    assert build_report_tab(conn, 'tools', session_ids={named_sid})['skill_unresolved_invocations_by_count'] == {'verify-first':1}
    assert migrate(conn) == []


def test_session_replay_uses_merged_call_without_reloading_dispatch(native_skills):
    conn, registry, path = native_skills
    _, _tools = ingest(native_skills, 'codex', [
        ('exec_command', {'cmd': f'cat {path}'}, path.read_text(), False),
        ('exec_command', {'cmd': 'git status'}, 'clean', False),
    ])
    before = conn.execute('SELECT * FROM skill_usage ORDER BY id').fetchall()
    queries = []
    conn.set_trace_callback(queries.append)
    try:
        assert registry.sync_usage() == 1
    finally:
        conn.set_trace_callback(None)
    assert not any('JOIN steps owner' in query for query in queries)
    assert conn.execute('SELECT * FROM skill_usage ORDER BY id').fetchall() == before
