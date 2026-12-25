from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from reflect.improvements.procedures import ProcedureEvidenceRepository, procedure_signature
from reflect.improvements.service import ImprovementService
from reflect.improvements.workflow_roles import WorkflowSignal
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite

NOW = '2026-11-09T10:00:00+00:00'


# Same operation and check scope as the canonical fixture below.
PROCEDURE_SIGNATURE = procedure_signature([
    WorkflowSignal(kind="tool", name="Read", path="/repo/src/worker.py", successful_result=True),
    WorkflowSignal(kind="tool", name="Edit", path="/repo/src/worker.py", successful_result=True),
    WorkflowSignal(kind="tool", name="Bash", command="pytest tests", successful_result=True),
], {"checks": [{"scope": ["."]}]}, workspace_root="/repo")


@pytest.fixture
def evidence_service(tmp_path):
    conn = connect_sqlite(tmp_path / 'drafts.db')
    migrate(conn)
    conn.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES ('a','codex',?,?)", (NOW, NOW))
    conn.execute("INSERT INTO repos(id,full_name,created_at,updated_at) VALUES ('r','example/repo',?,?)", (NOW, NOW))
    conn.execute("INSERT INTO task_archetypes(id,name,description,created_at,updated_at) VALUES ('implementation','implementation','Build a change',?,?)", (NOW, NOW))
    conn.execute("""INSERT INTO workspaces(id,root_path,path_hash,label,repo_id,source_key,confidence,
        raw_json,created_at,updated_at) VALUES ('w','/repo','hash','repo','r','test',1,'{}',?,?)""", (NOW, NOW))
    for index, verification in enumerate(('passed', 'passed', 'passed', 'failed', 'unknown')):
        sid, uid = f's{index}', f'u{index}'
        conn.execute("""INSERT INTO sessions(id,agent_id,repo_id,workspace_id,started_at,status,created_at,updated_at)
            VALUES (?,'a','r','w',?,'completed',?,?)""", (sid, NOW, NOW, NOW))
        assessment = {'version': 1, 'boundary': 'closed', 'verification': verification, 'outcome': 'unknown',
            'checks': [{'step_id': f'{uid}-2', 'exit_code': 1 if verification == 'failed' else 0,
                'scope': ['.'], 'invalidated': False}]}
        conn.execute("""INSERT INTO execution_units(id,session_id,source,source_confidence,workspace_id,repo_id,
            agent_id,started_at,status,outcome,eligible,boundary_json,created_at,updated_at)
            VALUES (?,?,'test',1,'w','r','a',?,'completed','unknown',1,?,?,?)""",
            (uid, sid, NOW, json.dumps({'assessment': assessment}), NOW, NOW))
        conn.execute("INSERT INTO execution_unit_archetypes VALUES (?,'implementation',0.9,0,'{}',?,?)", (uid, NOW, NOW))
        prompt = f'{uid}-prompt'
        conn.execute("INSERT INTO steps(id,session_id,seq,type,status,started_at,raw_attrs_json,created_at,updated_at) VALUES (?,?,-1,'prompt','ok',?,?,?,?)",
            (prompt,sid,NOW,json.dumps({'gen_ai.client.prompt.text':'Implement this change.'}),NOW,NOW))
        conn.execute('INSERT INTO execution_unit_steps VALUES (?,?,?,?)',(uid,prompt,sid,NOW))
        for seq, name in enumerate(('Read', 'Edit', 'Bash')):
            step = f'{uid}-{seq}'
            payload = {'file_path': '/repo/src/worker.py'} if seq < 2 else {'command': 'pytest tests'}
            attrs = {'gen_ai.client.file_path': payload.get('file_path'),
                'gen_ai.client.command': payload.get('command'), 'process.exit.code': 0}
            conn.execute("""INSERT INTO steps(id,session_id,seq,type,status,started_at,raw_attrs_json,created_at,updated_at)
                VALUES (?,?,?,'tool_call','ok',?,?,?,?)""", (step, sid, seq, NOW, json.dumps(attrs), NOW, NOW))
            conn.execute('INSERT INTO execution_unit_steps VALUES (?,?,?,?)', (uid, step, sid, NOW))
            conn.execute("""INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,input_preview_redacted,
                raw_attrs_json,created_at,updated_at) VALUES (?,?,?,?,'ok',?,?,?,?)""",
                (f'tool-{step}', step, sid, name, json.dumps(payload), json.dumps(attrs), NOW, NOW))
    conn.commit()
    bundle = ProcedureEvidenceRepository(conn).bundle()
    assert len(bundle['procedures']) == 1
    assert bundle['procedures'][0]['signature'] == PROCEDURE_SIGNATURE
    assert bundle['procedures'][0]['candidate_ready']
    yield ImprovementService(conn), conn, bundle
    conn.close()


def _draft(**evidence):
    return {'name': 'bounded-edit-check', 'description': 'Use for scoped edit and check work.',
        'content': '# Bounded edit\n\nInspect, edit, check, and stop on unexplained failures.',
        'preconditions': ['Required input and check scope are known.'],
        'verification': ['Inspect the post-edit check result.'],
        'abstain_when': ['The relevant check cannot run.'],
        'evidence': {'procedure_signature': PROCEDURE_SIGNATURE, 'execution_ids': ['u0', 'u1', 'u2', 'u3'],
            'session_ids': ['s0', 's1', 's2', 's3'], 'why_it_improves': 'Bound changes and inspect checks.', **evidence}}


def test_concurrent_children_cannot_establish_an_ordered_procedure(evidence_service):
    from reflect.store.invocations import refresh_invocations

    _, conn, _ = evidence_service
    conn.execute("""UPDATE tool_calls SET tool_name='exec',raw_attrs_json='{}',
        input_preview_redacted=?,output_preview_redacted=? WHERE id='tool-u0-0'""",
        ('text(await Promise.all([tools.Read({path:"a"}),tools.Read({path:"b"})]));',
         '[{"isError":false},{"isError":false}]'))
    refresh_invocations(conn, {'s0'})
    bundle = ProcedureEvidenceRepository(conn).bundle()
    assert bundle['procedures']
    assert not any(group['candidate_ready'] for group in bundle['procedures'])
    assert not any('s0' in group['session_ids'] for group in bundle['procedures'])


def test_empty_extraction_does_not_mutate(evidence_service):
    service, conn, bundle = evidence_service
    before = conn.total_changes
    assert service.stage_extracted_skills([], session_ids=[], evidence_bundle=bundle) == []
    assert conn.total_changes == before


def test_citations_are_candidate_specific_and_keep_counterexamples(evidence_service):
    service, conn, bundle = evidence_service
    ids = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    candidate = service.workflows.show(ids[0])
    assert candidate.support_execution_unit_count == 3
    assert candidate.content['procedure']['counterexamples'] == bundle['procedures'][0]['counterexamples']
    assert candidate.content['evidence']['session_ids'] == ['s0', 's1', 's2', 's3']
    assert candidate.content['evidence']['checked_execution_count'] == 3
    assert candidate.content['evidence']['denominator_execution_count'] == 4
    assert candidate.content['evidence']['why_it_improves'] == 'Bound changes and inspect checks.'
    rows = conn.execute('SELECT entity_id,polarity FROM observation_evidence ORDER BY entity_id').fetchall()
    assert [tuple(row) for row in rows] == [('u0', 'supporting'), ('u1', 'supporting'), ('u2', 'supporting'), ('u3', 'counterexample')]
    repeated = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert repeated == ids
    assert conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 1
    assert conn.execute('SELECT COUNT(*) FROM observation_evidence').fetchone()[0] == 4


@pytest.mark.parametrize('overrides', [
    {'execution_ids': ['u0', 'u1', 'invented']}, {'session_ids': ['s0', 's1', 's2', 's4']},
    {'procedure_signature': 'invented'}, {'execution_ids': ['u0'], 'session_ids': ['s0']},
])
def test_invalid_refs_fail_before_any_write(evidence_service, overrides):
    service, conn, bundle = evidence_service
    before = conn.total_changes
    with pytest.raises(ValueError):
        service.stage_extracted_skills([_draft(**overrides)], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before


def test_out_of_scope_or_ambiguous_procedure_is_rejected(evidence_service):
    service, conn, bundle = evidence_service
    with pytest.raises(ValueError):
        service.stage_extracted_skills([_draft()], session_ids=['s0', 's1', 's2'], evidence_bundle=bundle)
    duplicate = copy.deepcopy(bundle['procedures'][0])
    duplicate['workspace_id'] = 'other'
    bundle['procedures'].append(duplicate)
    with pytest.raises(ValueError, match='ambiguous'):
        service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 0


def test_procedure_draft_rechecks_independent_session_roots(evidence_service):
    service, conn, bundle = evidence_service
    conn.execute("UPDATE sessions SET parent_session_id='s0' WHERE id='s1'")
    before = conn.total_changes
    with pytest.raises(ValueError, match='three independent sessions'):
        service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before


def test_manual_and_session_only_drafts_are_explicitly_unverified(evidence_service):
    service, conn, _ = evidence_service
    manual = _draft()
    manual.pop('evidence')
    candidate_id = service.stage_extracted_skills([manual], session_ids=['s0', 's1'])[0]
    candidate = service.workflows.show(candidate_id)
    assert candidate.support_execution_unit_count == 0
    assert candidate.content['evidence']['status'] == 'unverified_draft'
    assert service.repository.get_observation(candidate.observation_id).metric_value == 0
    assert service.repository.get_observation(candidate.observation_id).affected_session_count == 0
    with pytest.raises(ValueError):
        service.stage_extracted_skills([manual], session_ids=['s0'], evidence_bundle={'sessions': [{'id': 's0'}]})
    session_draft = _draft(session_ids=['s0'], execution_ids=[], procedure_signature='')
    session_draft['content'] += '\nAdditional fallback context.'
    candidate_id = service.stage_extracted_skills([session_draft], session_ids=['s0'],
        evidence_bundle={'sessions': [{'id': 's0'}]})[0]
    assert service.workflows.show(candidate_id).support_execution_unit_count == 0


def test_matching_workflows_are_suggestions_and_preserve_approved(evidence_service):
    service, conn, bundle = evidence_service
    first = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    conn.execute("UPDATE workflow_candidates SET status='approved' WHERE id=?", (first,))
    before = tuple(conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (first,)).fetchone())
    second = _draft()
    second['content'] += '\nBounded handoff after unsuccessful checks.'
    second_id = service.stage_extracted_skills([second], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    assert second_id != first
    candidate = service.repository.get_candidate(second_id)
    assert candidate.content['existing_workflow_matches'][0]['id'] == first
    assert candidate.content['existing_workflow_matches'][0]['status'] == 'approved'
    assert tuple(conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (first,)).fetchone()) == before


def test_discover_empty_array_succeeds_without_opening_write_service(tmp_path):
    from reflect.application import ReflectApplication
    from reflect.backend_operations import execute_agent_job
    from tests.backend_helpers import publish_actions
    from tests.test_dashboard_sql_api import _seed_sql_report_db
    db = tmp_path / 'reflect.db'
    _seed_sql_report_db(db)
    publish_actions(db)
    with patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='[]', stderr='')), \
         patch.object(ReflectApplication, 'state_action') as opened:
        result = execute_agent_job(db, 'skill_discovery', {
            'agent': 'claude', 'period': 'all', 'project_root': str(tmp_path),
        })
    assert result['candidate_ids'] == []
    assert result['authoring_usage'] == {'status': 'not_invoked'}
    opened.assert_not_called()


def _publish_discovery_fixture(conn, tmp_path):
    from pathlib import Path

    from reflect.store.graph_normalize import rebuild_graph
    from tests.backend_helpers import publish_actions

    repo = tmp_path / 'repo'
    repo.mkdir()
    conn.execute("UPDATE workspaces SET root_path=? WHERE id='w'", (str(repo),))
    conn.execute("UPDATE steps SET raw_attrs_json=replace(raw_attrs_json, '/repo/', ?) ", (f'{repo}/',))
    conn.execute("UPDATE tool_calls SET raw_attrs_json=replace(raw_attrs_json, '/repo/', ?), "
                 "input_preview_redacted=replace(input_preview_redacted, '/repo/', ?)", (f'{repo}/', f'{repo}/'))
    rebuild_graph(conn)
    conn.commit()
    db = Path(conn.execute('PRAGMA database_list').fetchone()[2])
    publish_actions(db)
    return db, repo


def test_project_discovery_skips_unknown_scope_without_running_agent(evidence_service, tmp_path):
    from reflect.backend_operations import execute_agent_job

    _, conn, _ = evidence_service
    db, _ = _publish_discovery_fixture(conn, tmp_path)
    with patch('subprocess.run') as agent:
        result = execute_agent_job(db, 'skill_discovery', {
            'agent': 'claude', 'period': 'all', 'project_root': str(tmp_path),
        })
    agent.assert_not_called()
    assert result['candidate_ids'] == result['skill_ids'] == result['already_known'] == []
    assert result['evidence_session_count'] == result['prompt_bytes'] == 0


def test_project_discovery_validates_prompt_packet_and_reports_exact_known_workflow(evidence_service, tmp_path):
    from reflect.application import ReflectApplication
    from reflect.backend_operations import execute_agent_job

    _, conn, _ = evidence_service
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    arguments = {'agent': 'claude', 'period': 'all', 'project_root': str(repo)}

    def draft_from_prompt(cmd, **_kwargs):
        prompt = cmd[-1]
        packet = json.loads(prompt.split('Evidence JSON (authoritative):\n', 1)[1])
        assert len(prompt.encode()) < 16_384
        procedure = packet['procedure_evidence']['procedures'][0]
        assert procedure['candidate_ready']
        assert {entry['session_id'] for entry in procedure['supporting_examples']} == {'s0', 's1', 's2'}
        assert 'conversation' not in packet['sessions'][0]
        return SimpleNamespace(returncode=0, stdout=json.dumps([_draft()]), stderr='')

    with patch('subprocess.run', side_effect=draft_from_prompt) as agent:
        first = execute_agent_job(db, 'skill_discovery', arguments)
        second = execute_agent_job(db, 'skill_discovery', arguments)
    assert agent.call_count == 1
    assert first['drafts'][0]['candidate_id'] == first['candidate_ids'][0]
    assert first['prompt_bytes'] > 0
    assert first['evidence_session_count'] == 5
    assert second['candidate_ids'] == []
    assert second['already_known'][0]['candidate_id'] == first['candidate_ids'][0]
    assert second['prompt_bytes'] == 0
    with ReflectApplication(db).read() as read:
        candidate = read.workflows.show(first['candidate_ids'][0])
    assert candidate.content['evidence']['checked_execution_count'] == 3


def test_discovery_job_persists_native_codex_usage_from_completed_authoring(evidence_service, tmp_path):
    from reflect.backend_runtime import BackendJobRunner
    from tests.backend_helpers import execute_job

    _, conn, _ = evidence_service
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    runner = BackendJobRunner(db)
    runner.jobs.initialize()
    job = runner.jobs.submit('skill_discovery', {'agent': 'codex', 'period': 'all', 'project_root': str(repo)})
    events = [
        {'type': 'turn.started'},
        {'type': 'item.completed', 'item': {'type': 'command_execution', 'aggregated_output': '[{"fake": true}]'}},
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '```json\n[]\n```'}},
        {'type': 'turn.completed', 'usage': {'input_tokens': 120, 'cached_input_tokens': 20, 'output_tokens': 3}},
    ]
    stdout = '\n'.join(json.dumps(event) for event in events)
    with patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=stdout, stderr='')) as agent:
        result = execute_job(runner, job.job_id)
    assert agent.call_args.args[0][:3] == ['codex', 'exec', '--json']
    assert result['candidate_ids'] == []
    assert result['authoring_usage'] == {
        'status': 'reported', 'provenance': 'codex_jsonl', 'input_tokens': 120,
        'cached_input_tokens': 20, 'output_tokens': 3,
    }
    assert runner.jobs.get(job.job_id).result['authoring_usage'] == result['authoring_usage']


@pytest.mark.parametrize('response', ['abstain', 'draft', 'forged', 'incomplete', 'wrong_model'])
def test_cursor_auto_authoring_preserves_evidence_and_review_gates(evidence_service, tmp_path, response):
    """Scripted protocol integration; this is not native learning or benefit evidence."""
    from reflect.application import ReflectApplication
    from reflect.backend_operations import execute_agent_job
    from reflect.evaluation.process import ProcessOutcome
    from tests.test_cursor_output import as_jsonl, stream_events

    _, conn, _ = evidence_service
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    draft = _draft(execution_ids=['invented']) if response == 'forged' else _draft()
    events = stream_events(json.dumps([] if response == 'abstain' else [draft]))
    events[-1]['usage'] = {'inputTokens': 100, 'outputTokens': 2}
    if response == 'incomplete':
        events.pop()
    elif response == 'wrong_model':
        events[0]['model'] = 'Different'

    def fake_process(process, argv, *, cwd, prompt, env):
        assert cwd == repo
        assert argv[-2:] == ['--model', 'auto']
        assert argv[argv.index('--mode') + 1] == 'ask'
        assert argv[argv.index('--sandbox') + 1] == 'enabled'
        assert argv[argv.index('--output-format') + 1] == 'stream-json'
        assert 'Evidence JSON (authoritative):' in prompt
        (process.directory / 'stdout.log').write_text(as_jsonl(events))
        (process.directory / 'stderr.log').write_text('')
        return ProcessOutcome('completed', 0, 0.01)

    def catalog(argv, **kwargs):
        assert argv == ['cursor-agent', 'models']
        return SimpleNamespace(returncode=0, stdout='auto - Auto (default)\n', stderr='')

    with patch('reflect.evaluation.discovery.EvaluationProcess.run', autospec=True,
               side_effect=fake_process) as process, patch('subprocess.run', side_effect=catalog):
        arguments = {'agent': 'cursor-agent', 'model': 'auto', 'period': 'all', 'project_root': str(repo)}
        if response in {'forged', 'incomplete', 'wrong_model'}:
            with pytest.raises(ValueError):
                execute_agent_job(db, 'skill_discovery', arguments)
            with ReflectApplication(db).read() as read:
                assert read.conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 0
        else:
            result = execute_agent_job(db, 'skill_discovery', arguments)
            assert result['installed'] is False
            assert result['authoring_usage'] == {'status': 'unverified', 'provenance': 'cursor_jsonl'}
            if response == 'abstain':
                assert result['candidate_ids'] == []
            else:
                assert len(result['candidate_ids']) == 1
                with ReflectApplication(db).read() as read:
                    candidate = read.workflows.show(result['candidate_ids'][0])
                assert candidate.status.value == 'pending'
                assert candidate.content['evidence']['checked_execution_count'] == 3
    assert process.call_count == 1


@pytest.mark.parametrize(('stdout', 'message'), [
    ('{"type":"item.completed","item":{"type":"agent_message","text":"[]"}}', 'missing a completed turn'),
    ('{"type":"item.completed","item":{"type":"agent_message","text":"[]"', 'truncated native event'),
    ('{"type":"turn.failed"}', 'turn failed'),
    ('{"type":"item.completed","item":{"type":"command_execution","aggregated_output":"[]"}}\n'
     '{"type":"turn.completed","usage":{"input_tokens":20}}', 'final agent message'),
])
def test_codex_authoring_rejects_incomplete_native_output(stdout, message):
    from reflect.skill_extraction import _decode_skill_authoring_output

    with pytest.raises(ValueError, match=message):
        _decode_skill_authoring_output(stdout, output_format='codex_jsonl')


def test_authoring_plain_output_leaves_usage_unavailable():
    from reflect.skill_extraction import _decode_skill_authoring_output

    text = '```json\n[]\n```'
    assert _decode_skill_authoring_output(text, output_format='codex_jsonl') == ([], {'status': 'not_reported'})
    assert _decode_skill_authoring_output(text, output_format='plain') == ([], {'status': 'unsupported'})


def test_project_discovery_finds_single_session_lead_ahead_of_newer_unrelated_sessions(evidence_service, tmp_path):
    from reflect.application import ReflectApplication
    from reflect.backend_operations import execute_agent_job

    _, conn, _ = evidence_service
    conn.execute("DELETE FROM sessions WHERE id!='s0'")
    conn.executemany("""INSERT INTO sessions(id,agent_id,started_at,status,created_at,updated_at)
        VALUES (?,'a',?,'completed',?,?)""", (
        (f'foreign-{index}', '2026-11-10T10:00:00+00:00', NOW, NOW) for index in range(510)))
    db, repo = _publish_discovery_fixture(conn, tmp_path)

    def draft_from_prompt(cmd, **_kwargs):
        packet = json.loads(cmd[-1].split('Evidence JSON (authoritative):\n', 1)[1])
        assert packet['sessions'] == [{'id': 's0'}]
        assert packet['procedure_evidence']['procedures'] == []
        lead, = packet['actionable_leads']
        assert lead['kind'] == 'post_edit_check'
        assert lead['verification'] == 'passed'
        assert lead['pattern_ids']
        assert set(lead['pattern_ids']) <= {item['id'] for item in packet['graph_evidence']['links']}
        draft = {'name': 'check-edits', 'description': 'Check scoped changes.',
                 'content': 'Run the relevant test after editing and inspect its result.', 'behavior_type': 'verification',
                 'evidence': {'lead_id': lead['id'], 'session_ids': ['s0'], 'pattern_ids': lead['pattern_ids'],
                              'invocation_ids': [item['id'] for item in lead['invocations']]}}
        return SimpleNamespace(returncode=0, stdout=json.dumps([draft]), stderr='')

    with patch('subprocess.run', side_effect=draft_from_prompt):
        result = execute_agent_job(db, 'skill_discovery', {'agent': 'claude', 'period': 'all', 'project_root': str(repo)})
    assert result['evidence_session_count'] == 1
    with ReflectApplication(db).read() as read:
        candidate = read.workflows.show(result['candidate_ids'][0])
    assert candidate.support_execution_unit_count == 0
    evidence = candidate.content['evidence']
    assert evidence['status'] == 'unverified_draft'
    assert evidence['invocation_check_result'] == 'passed'
    assert [item['id'] for item in evidence['invocations']] == ['tool-u0-1', 'tool-u0-2']
    assert evidence['pattern_ids']


def test_graph_linked_edit_and_check_outranks_newer_failed_repetitions(evidence_service, tmp_path):
    from reflect.skill_extraction import (
        _project_skill_discovery_evidence,
        _render_project_skill_discovery,
    )

    _, conn, _ = evidence_service
    conn.execute("DELETE FROM sessions WHERE id!='s0'")
    newer = '2026-11-10T10:00:00+00:00'
    for index in range(12):
        sid = f'noisy-{index}'
        conn.execute("""INSERT INTO sessions(id,agent_id,repo_id,workspace_id,started_at,status,created_at,updated_at)
            VALUES (?,'a','r','w',?,'completed',?,?)""", (sid, newer, newer, newer))
        for seq in range(2):
            step_id = f'{sid}-{seq}'
            conn.execute("""INSERT INTO steps(id,session_id,seq,type,status,started_at,created_at,updated_at)
                VALUES (?,?,?,'tool_call','error',?,?,?)""", (step_id, sid, seq, newer, newer, newer))
            conn.execute("""INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,input_hash,
                input_preview_redacted,created_at,updated_at) VALUES (?,?,?,'Read','error',?,?,?,?)""",
                (f'tool-{step_id}', step_id, sid, sid, f'{{"path":"missing-{index}"}}', newer, newer))
    _, repo = _publish_discovery_fixture(conn, tmp_path)
    packet = _project_skill_discovery_evidence(conn, repo, 'all')
    assert packet['actionable_leads'][0]['kind'] == 'repeated_failed_input'
    _, rendered = _render_project_skill_discovery(conn, 'Draft practical skills.', packet)
    lead = rendered['actionable_leads'][0]
    assert lead['session_id'] == 's0'
    assert lead['verification'] == 'passed'
    assert any(link['id'] in lead['pattern_ids'] and link['edge_kind'] == 'touched_path'
               for link in rendered['graph_evidence']['links'])


def _seed_discovery_operations(conn, operations):
    conn.execute('DELETE FROM tool_calls WHERE session_id=\'s0\'')
    for index, (name, status, arguments, exit_code) in enumerate(operations):
        step_id = f'analysis-{index}'
        conn.execute("""INSERT INTO steps(id,session_id,seq,type,status,started_at,created_at,updated_at)
            VALUES (?,'s0',?,'tool_call',?,?,?,?)""", (step_id, index + 10, status, NOW, NOW, NOW))
        preview = json.dumps(arguments) if isinstance(arguments, dict) else arguments
        attrs = {'process.exit.code': exit_code} if exit_code is not None else {}
        conn.execute("""INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,input_hash,
            input_preview_redacted,raw_attrs_json,created_at,updated_at) VALUES (?,?,'s0',?,?,?,?,?,?,?)""",
            (f'tool-{step_id}', step_id, name, status, preview, preview, json.dumps(attrs), NOW, NOW))


@pytest.mark.parametrize(('name', 'first', 'second', 'expected'), [
    ('functions.exec', 'await opaqueCode()', 'await anotherCall()', None),
    ('functions.wait', {'id': 'cell-one'}, {'id': 'cell-two'}, None),
    ('exec_command', {'cmd': 'git show HEAD'}, {'cmd': 'git status --short'}, None),
    ('exec_command', {'cmd': 'pytest tests/a.py'}, {'cmd': 'cat tests/a.py'}, None),
    ('exec_command', {'cmd': 'cat missing-a.txt'}, {'cmd': 'cat unrelated-b.txt'}, None),
    ('exec_command', {'cmd': 'pytest tests/a.py', 'workdir': '/repo/a'},
     {'cmd': 'pytest -x tests/a.py', 'workdir': '/repo/b'}, None),
    ('exec_command', {'cmd': 'pytest tests/a.py'}, {'cmd': 'pytest -x tests/a.py'}, 'changed_input_recovery'),
])
def test_discovery_recovery_requires_an_attributable_operation(evidence_service, name, first, second, expected):
    from reflect.skill_extraction import _discovery_session_leads

    _, conn, _ = evidence_service
    _seed_discovery_operations(conn, [(name, 'error', first, 1), (name, 'ok', second, 0)])
    leads = _discovery_session_leads(conn, 's0', 'r', 'w')
    assert [item['kind'] for item in leads] == ([expected] if expected else [])


@pytest.mark.parametrize(('operations', 'eligible'), [
    ([('mcp__tracker__get_issue', 'ok', {'issue_id': 'X-1'}, None),
      ('mcp__tracker__list_issue_comments', 'ok', {'issue_id': 'X-1'}, None)], True),
    ([('mcp__tracker__get_issue', 'ok', {'issue_id': 'X-1'}, None),
      ('mcp__tracker__list_issue_comments', 'ok', {'issue_id': 'X-2'}, None)], False),
    ([('exec_command', 'ok', {'cmd': 'rg warning src/a.py'}, 0),
      ('exec_command', 'ok', {'cmd': 'sed -n 1,30p src/a.py'}, 0)], True),
    ([('exec_command', 'ok', {'cmd': 'rg warning src/a.py'}, 0),
      ('exec_command', 'ok', {'cmd': 'sed -n 1,30p src/b.py'}, 0)], False),
    ([('mcp__repository__get_file', 'ok', {'repo': 'org/a', 'path': 'src/file.py'}, None),
      ('mcp__repository__get_file_history', 'ok', {'repo': 'org/b', 'path': 'src/file.py'}, None)], False),
])
def test_project_discovery_read_only_leads_require_a_shared_exact_target(evidence_service, operations, eligible, tmp_path):
    from reflect.skill_extraction import _project_skill_discovery_evidence

    _, conn, _ = evidence_service
    conn.execute("DELETE FROM sessions WHERE id!='s0'")
    _seed_discovery_operations(conn, operations)
    _, repo = _publish_discovery_fixture(conn, tmp_path)
    packet = _project_skill_discovery_evidence(conn, repo, 'all')
    leads = packet['actionable_leads']
    if eligible:
        assert [(item['kind'], item['verification']) for item in leads] == [('resource_inspection', 'unverified')]
        assert [item['id'] for item in leads[0]['invocations']] == ['tool-analysis-0', 'tool-analysis-1']
    else:
        assert leads == []


def test_project_discovery_rejects_an_invocation_outside_the_exact_packet(evidence_service, tmp_path):
    from reflect.application import ReflectApplication
    from reflect.backend_operations import execute_agent_job

    _, conn, _ = evidence_service
    conn.execute("DELETE FROM sessions WHERE id!='s0'")
    db, repo = _publish_discovery_fixture(conn, tmp_path)

    def draft_from_prompt(cmd, **_kwargs):
        packet = json.loads(cmd[-1].split('Evidence JSON (authoritative):\n', 1)[1])
        lead, = packet['actionable_leads']
        draft = {'name': 'check-edits', 'description': 'Check scoped changes.', 'content': 'Run the check.',
                 'evidence': {'lead_id': lead['id'], 'session_ids': ['s0'],
                              'invocation_ids': ['tool-u0-0', 'tool-u0-2']}}
        return SimpleNamespace(returncode=0, stdout=json.dumps([draft]), stderr='')

    with patch('subprocess.run', side_effect=draft_from_prompt), pytest.raises(ValueError, match='exact actionable lead'):
        execute_agent_job(db, 'skill_discovery', {'agent': 'claude', 'period': 'all', 'project_root': str(repo)})
    with ReflectApplication(db).read() as read:
        assert read.repository.list_candidates() == []


def test_sql_packet_uses_shared_procedure_repository_and_keeps_empty_scope(evidence_service):
    from reflect.skill_extraction import _build_skill_evidence_bundle_from_sql

    _, conn, bundle = evidence_service
    with patch('reflect.improvements.procedures.ProcedureEvidenceRepository.bundle', return_value=bundle) as read:
        packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={'s0', 's1'})
    assert packet['procedure_evidence'] == bundle
    read.assert_called_once_with(session_ids={'s0', 's1'})
    assert _build_skill_evidence_bundle_from_sql(conn, session_ids=set()) is None


def test_session_fallback_cannot_borrow_other_packet_sessions(evidence_service):
    service, conn, _ = evidence_service
    draft = _draft(session_ids=['s1'], execution_ids=[], procedure_signature='')
    before = conn.total_changes
    with pytest.raises(ValueError):
        service.stage_extracted_skills([draft], session_ids=['s0', 's1'], evidence_bundle={'sessions': [{'id': 's0'}]})
    assert conn.total_changes == before


def test_empty_or_unready_procedure_packet_cannot_claim_session_support(evidence_service):
    service, conn, bundle = evidence_service
    for packet in ({'procedures': []}, {'procedures': [{**bundle['procedures'][0], 'candidate_ready': False}]}):
        with pytest.raises(ValueError):
            service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=packet)
    assert conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 0


def test_citation_validation_is_atomic_for_multiple_drafts(evidence_service):
    service, conn, bundle = evidence_service
    before = conn.total_changes
    with pytest.raises(ValueError):
        service.stage_extracted_skills([_draft(), _draft(execution_ids=['invented'])],
            session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before


def test_unknown_execution_is_preserved_without_becoming_checked_support(evidence_service):
    service, _, bundle = evidence_service
    draft = _draft(execution_ids=['u0', 'u1', 'u2', 'u4'], session_ids=['s0', 's1', 's2', 's4'])
    cid = service.stage_extracted_skills([draft], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    candidate = service.workflows.show(cid)
    assert candidate.support_execution_unit_count == 3
    assert candidate.content['evidence']['denominator_execution_count'] == 4
    assert candidate.content['procedure']['outcome_counts'] == {'unknown': 5}
    assert any(item['verification'] == 'unknown' for item in candidate.content['procedure']['counterexamples'])



def test_rendered_draft_keeps_all_structured_guards(evidence_service):
    service, _, bundle = evidence_service
    draft = _draft()
    draft['checkpoints'] = ['Checkpoint sentinel: change state or stop.']
    cid = service.stage_extracted_skills([draft], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    candidate = service.workflows.show(cid)
    rendered = service.workflows._render_skill(candidate)
    assert '# Bounded edit' in rendered
    for key in ('preconditions', 'checkpoints', 'verification', 'abstain_when'):
        for instruction in candidate.content[key]:
            assert instruction in rendered
    assert 'repo_id=r, workspace_id=w, task_archetype_id=implementation' in rendered
    registered = service.skills.show(service.skills.skill_for_candidate(cid).id)
    assert all(instruction in registered.versions[0].content_markdown for instruction in candidate.content['abstain_when'])


@pytest.mark.parametrize('mutation', ['failed', 'invalidated', 'check_scope', 'membership', 'eligibility', 'mixed', 'task_scope'])
def test_stale_canonical_packet_is_rejected_before_writes(evidence_service, mutation):
    service, conn, bundle = evidence_service
    raw = json.loads(conn.execute("SELECT boundary_json FROM execution_units WHERE id='u0'").fetchone()[0])
    if mutation in {'failed', 'invalidated', 'check_scope'}:
        if mutation == 'failed':
            raw['assessment']['verification'] = 'failed'
            raw['assessment']['checks'][0]['exit_code'] = 1
        elif mutation == 'invalidated':
            raw['assessment']['checks'][0]['invalidated'] = True
        else:
            raw['assessment']['checks'][0]['scope'] = ['src/other.py']
        conn.execute("UPDATE execution_units SET boundary_json=? WHERE id='u0'", (json.dumps(raw),))
    elif mutation == 'membership':
        conn.execute("DELETE FROM execution_unit_steps WHERE execution_unit_id='u0' AND step_id='u0-1'")
    elif mutation == 'eligibility':
        conn.execute("UPDATE execution_units SET eligible=0 WHERE id='u0'")
    elif mutation == 'mixed':
        conn.execute("UPDATE execution_unit_archetypes SET mixed=1 WHERE execution_unit_id='u0'")
    else:
        conn.execute("DELETE FROM execution_unit_archetypes WHERE execution_unit_id='u0'")
    conn.commit()
    before = conn.total_changes
    with pytest.raises(ValueError, match='changed|scope'):
        service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before
    assert conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 0


def test_shared_contract_keeps_revised_approved_draft_in_one_skill_lineage(evidence_service):
    service, conn, bundle = evidence_service
    from reflect.improvements.contracts import WorkflowContract
    from reflect.improvements.procedures import procedure_contract

    first = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    service.workflows.approve(first)
    original = service.workflows.show(first)
    first_skill = service.skills.skill_for_candidate(first).id
    before = tuple(conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (first,)).fetchone())
    changed = _draft()
    changed['content'] += '\nNew bounded decision point.'
    second = service.stage_extracted_skills([changed], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    revised = service.workflows.show(second)
    assert second != first
    assert revised.status.value == 'pending'
    assert revised.content['source_markdown'] == changed['content']
    assert revised.contract_signature == original.contract_signature
    assert service.skills.skill_for_candidate(second).id == first_skill
    assert WorkflowContract.from_raw(revised.content['workflow_contract']) == procedure_contract(bundle['procedures'][0])
    assert revised.content['existing_workflow_matches'][0]['id'] == first
    assert tuple(conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (first,)).fetchone()) == before
    assert service.stage_extracted_skills([changed], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle) == [second]
    assert conn.execute('SELECT COUNT(*) FROM workflow_candidates').fetchone()[0] == 2


def test_staged_contract_evaluates_only_matching_execution(evidence_service):
    from reflect.execution_units import ExecutionUnitService
    from reflect.improvements.contracts import ContractEvaluationService, WorkflowContract

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    candidate = service.workflows.show(cid)
    contract = WorkflowContract.from_raw(candidate.content.get('workflow_contract'))
    assert contract is not None
    service.workflows.approve(cid)
    conn.execute("""INSERT INTO workflow_versions(id,candidate_id,version,content_json,content_hash,status,created_at)
        VALUES ('approved-draft',?,1,?,'hash','approved',?)""", (cid, json.dumps(candidate.content), NOW))
    # Preserve roles but change one artifact so the procedure must not match.
    conn.execute("UPDATE tool_calls SET raw_attrs_json=? WHERE step_id='u4-1'",
        (json.dumps({'gen_ai.client.file_path': '/repo/docs/guide.md'}),))
    evaluation = ContractEvaluationService(conn).evaluate_units(contract, [
        {'execution_unit_id': uid, 'status': 'completed', 'outcome': 'unknown', 'verification_passed': True}
        for uid in ('u0', 'u4')])
    assert evaluation['u0'].evaluation.evidence_coverage == 1
    assert not evaluation['u0'].evaluation.followed  # Unknown acceptance remains unknown before assessment.
    assert evaluation['u4'].evaluation.evidence_coverage == 0
    assert not evaluation['u4'].evaluation.followed
    ExecutionUnitService(conn).assess_contracts(execution_unit_ids={'u0', 'u4'})
    outcomes = dict(conn.execute("SELECT id,outcome FROM execution_units WHERE id IN ('u0','u4')"))
    assert outcomes == {'u0': 'success', 'u4': None}
    evaluated = ContractEvaluationService(conn).evaluate_units(contract, [{
        'execution_unit_id': uid, 'status': 'completed', 'outcome': outcomes[uid], 'verification_passed': True
    } for uid in ('u0', 'u4')])
    assert evaluated['u0'].evaluation.followed
    assert not evaluated['u4'].evaluation.followed



def test_exact_approved_draft_is_returned_without_mutation(evidence_service):
    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    service.workflows.approve(cid)
    before = conn.total_changes
    assert service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle) == [cid]
    assert conn.total_changes == before


def test_changed_installed_draft_preserves_active_artifact_and_version(evidence_service, tmp_path):
    from pathlib import Path

    service, conn, bundle = evidence_service
    first = service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    project = tmp_path / 'project'
    project.mkdir()
    applied = service.workflows.apply(first, project_root=project)
    service.skills.sync_workflow_candidates([first])
    original_bytes = Path(applied['target_path']).read_bytes()
    skill_id = service.skills.skill_for_candidate(first).id
    active_before = tuple(conn.execute("SELECT id,content_hash,content_markdown,workflow_json,status FROM skill_versions WHERE skill_id=? AND status='active'", (skill_id,)).fetchone())
    changed = _draft()
    changed['checkpoints'] = ['A newly proposed bounded stop checkpoint.']
    second = service.stage_extracted_skills([changed], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    assert second != first
    assert service.workflows.show(second).status.value == 'pending'
    assert service.skills.skill_for_candidate(second).id == skill_id
    assert Path(applied['target_path']).read_bytes() == original_bytes
    assert tuple(conn.execute("SELECT id,content_hash,content_markdown,workflow_json,status FROM skill_versions WHERE skill_id=? AND status='active'", (skill_id,)).fetchone()) == active_before
    assert conn.execute("SELECT COUNT(*) FROM skill_versions WHERE skill_id=? AND status='pending'", (skill_id,)).fetchone()[0] == 1


@pytest.mark.parametrize('phase', ['canonical', 'cost', 'improvements'])
def test_pending_reassessment_disqualifies_discovery_and_staging(evidence_service, phase):
    from reflect.store.pending_refresh import PendingRefreshState

    service, conn, bundle = evidence_service
    attrs = json.loads(conn.execute("SELECT raw_attrs_json FROM tool_calls WHERE step_id='u0-2'").fetchone()[0])
    attrs['process.exit.code'] = 1
    conn.execute("UPDATE tool_calls SET raw_attrs_json=? WHERE step_id='u0-2'", (json.dumps(attrs),))
    PendingRefreshState(conn).mark_steps('s0', {'u0-2'}, phases=(phase,))
    current = ProcedureEvidenceRepository(conn).bundle()['procedures'][0]
    assert not current['candidate_ready']
    assert current['verification_counts'] == {'passed': 2, 'failed': 1, 'unknown': 2}
    before = conn.total_changes
    with pytest.raises(ValueError, match='changed while drafting'):
        service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before


def test_staging_rejects_saved_packet_while_reassessment_is_pending(evidence_service):
    from reflect.store.pending_refresh import PendingRefreshState

    service, conn, bundle = evidence_service
    PendingRefreshState(conn).mark_steps('s0', {'u0-2'}, phases=('improvements',))
    before = conn.total_changes
    with pytest.raises(ValueError, match='changed while drafting'):
        service.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)
    assert conn.total_changes == before


@pytest.mark.parametrize('phase,expected_checked', [('canonical', 2), ('cost', 2), ('improvements', 3)])
def test_internal_discovery_only_accepts_refreshed_ids_with_current_inputs(evidence_service, phase, expected_checked):
    from reflect.store.pending_refresh import PendingRefreshState

    _, conn, _ = evidence_service
    PendingRefreshState(conn).mark_steps('s0', {'u0-2'}, phases=(phase,))
    group = ProcedureEvidenceRepository(conn).bundle(current_execution_ids=frozenset({'u0'}))['procedures'][0]
    assert group['verification_counts']['passed'] == expected_checked
    unrelated = ProcedureEvidenceRepository(conn).bundle(current_execution_ids=frozenset({'u1'}))['procedures'][0]
    assert unrelated['verification_counts']['passed'] == 2


def test_discovery_packet_works_through_runtime_read_only_connection(evidence_service):
    from contextlib import closing

    from reflect.skill_extraction import _build_skill_evidence_bundle_from_sql
    from reflect.store.sqlite import connect_sqlite_read_only

    _, writer, _ = evidence_service
    path = writer.execute('PRAGMA database_list').fetchone()[2]
    with closing(connect_sqlite_read_only(path, profile=None)) as reader:
        packet = _build_skill_evidence_bundle_from_sql(reader, session_ids={'s0','s1','s2'})
        assert {row['id'] for row in packet['sessions']} == {'s0','s1','s2'}
        assert packet['procedure_evidence']['procedures'][0]['candidate_ready']
        assert reader.execute('PRAGMA query_only').fetchone()[0] == 1
        assert reader.in_transaction  # Discovery preserves the caller's snapshot.
        assert reader.total_changes == 0
        assert reader.execute('SELECT name FROM sqlite_temp_master').fetchall() == []


def test_explicit_discovery_retains_captured_context(evidence_service):
    from reflect.skill_extraction import (
        _build_skill_evidence_bundle_from_sql,
        _render_explicit_skill_discovery,
    )

    service, conn, _ = evidence_service
    text = 'Preserve literal input.\n\n' + 'Repository context. ' * 8 + '\n  last line  \r\n'
    conn.execute("""INSERT INTO llm_calls(id,step_id,session_id,prompt_preview_redacted,created_at,updated_at)
        VALUES ('request-context','u0-prompt','s0',?,?,?)""", (text, NOW, NOW))
    conn.execute("""UPDATE tool_calls SET output_preview_redacted=?
        WHERE id='tool-u0-2'""", ('{"exit_code":0,"stdout":"three checks passed"}',))
    packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={'s0'})
    prompt, shown = _render_explicit_skill_discovery(conn, 'Draft from captured evidence.', packet)
    session, = shown['sessions']
    assert session['prompt_context'] == [{'text': text, 'truncated': False}]
    read, edit, check = session['invocations']
    assert [item['tool'] for item in (read, edit, check)] == ['Read', 'Edit', 'Bash']
    assert read['input'] == '{"file_path": "/repo/src/worker.py"}'
    assert edit['step_id'] == 'u0-1'
    assert check['command'] == 'pytest tests'
    assert check['result'] == '{"exit_code":0,"stdout":"three checks passed"}'
    assert check['result_observed'] is True and check['exit_code'] == 0
    assert check['input_truncated'] is False and check['result_truncated'] is False
    assert json.loads(prompt.split('Evidence JSON (authoritative):\n', 1)[1]) == shown
    draft = _draft(session_ids=['s0'], execution_ids=[], procedure_signature='')
    candidate, = service.stage_extracted_skills([draft], session_ids=['s0'], evidence_bundle=shown)
    assert service.workflows.show(candidate).content['evidence']['checked_execution_count'] == 0


@pytest.mark.parametrize(('attrs', 'observed', 'exit_code'), [
    ({'reflect.tool.terminal': False, 'process.exit.code': 0}, False, None),
    ({'gen_ai.client.hook.event': 'PreToolUse'}, False, None),
    ({'gen_ai.client.hook.event': 'PostToolUse', 'process.exit.code': 0}, True, 0),
    ({'gen_ai.client.hook.event': 'PostToolUseFailure', 'process.exit.code': 2}, True, 2),
    ({'gen_ai.client.hook.event': 'PostToolUse'}, True, None),
])
def test_explicit_discovery_does_not_infer_results_from_status(evidence_service, attrs, observed, exit_code):
    from reflect.skill_extraction import (
        _build_skill_evidence_bundle_from_sql,
        _render_explicit_skill_discovery,
    )

    _, conn, _ = evidence_service
    conn.execute("""UPDATE tool_calls SET raw_attrs_json=?,status='ok',output_preview_redacted='tests passed'
        WHERE id='tool-u0-2'""", (json.dumps(attrs),))
    packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={'s0'})
    _, shown = _render_explicit_skill_discovery(conn, 'Draft from captured evidence.', packet)
    check = shown['sessions'][0]['invocations'][-1]
    assert check['result_observed'] is observed
    assert check['exit_code'] == exit_code


def test_explicit_discovery_bounds_recent_context(evidence_service):
    from reflect.skill_extraction import (
        _build_skill_evidence_bundle_from_sql,
        _render_explicit_skill_discovery,
    )

    _, conn, _ = evidence_service
    for seq in range(3, 13):
        step = f'late-{seq}'
        conn.execute("""INSERT INTO steps(id,session_id,seq,type,status,started_at,raw_attrs_json,created_at,updated_at)
            VALUES (?,'s0',?,'tool_call','ok',?,'{}',?,?)""", (step, seq, NOW, NOW, NOW))
        conn.execute("""INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,input_preview_redacted,
            output_preview_redacted,raw_attrs_json,created_at,updated_at)
            VALUES (?,?,'s0','Read','ok',?,?,'{}',?,?)""", (step, step, 'input ' * 1000, 'result ' * 1000, NOW, NOW))
    text = 'Long prompt context.\n' * 1000
    conn.execute("""INSERT INTO llm_calls(id,step_id,session_id,prompt_preview_redacted,created_at,updated_at)
        VALUES ('long-context','u0-prompt','s0',?,?,?)""", (text, NOW, NOW))
    packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={'s0'})
    prompt, shown = _render_explicit_skill_discovery(conn, 'Draft from captured evidence.', packet)
    session, = shown['sessions']
    assert session['invocations_truncated'] is True
    assert [item['step_id'] for item in session['invocations']] == [f'late-{seq}' for seq in range(5, 13)]
    assert all(item['input_truncated'] and item['result_truncated'] for item in session['invocations'])
    context, = session['prompt_context']
    assert context['truncated'] is True and text.startswith(context['text']) and len(context['text']) < len(text)
    assert len(prompt.encode()) <= 16_000


def test_explicit_discovery_preserves_source_truncation(evidence_service):
    from reflect.skill_extraction import (
        _build_skill_evidence_bundle_from_sql,
        _render_explicit_skill_discovery,
    )

    _, conn, _ = evidence_service
    partial = json.dumps({'reflect.payload.truncated': True, 'process.exit.code': 0})
    conn.execute("UPDATE tool_calls SET raw_attrs_json=?,output_preview_redacted='partial result' WHERE id='tool-u0-2'", (partial,))
    conn.execute("""INSERT INTO llm_calls(id,step_id,session_id,prompt_preview_redacted,raw_attrs_json,created_at,updated_at)
        VALUES ('partial-context','u0-prompt','s0','partial prompt',?,?,?)""", (partial, NOW, NOW))
    packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={'s0'})
    _, shown = _render_explicit_skill_discovery(conn, 'Draft from captured evidence.', packet)
    session, = shown['sessions']
    assert session['prompt_context'] == [{'text': 'partial prompt', 'truncated': True}]
    assert session['invocations'][-1]['input_truncated'] is True
    assert session['invocations'][-1]['result_truncated'] is True


def test_explicit_discovery_shares_context_budget_before_dropping_sessions(evidence_service):
    from importlib import resources

    from reflect.skill_extraction import _render_explicit_skill_discovery

    _, conn, _ = evidence_service
    sessions = []
    for sid in ('s0', 's1', 's2'):
        invocations = [{
            'id': f'{sid}-{index}', 'step_id': f'{sid}-step-{index}', 'tool': 'inspect',
            'status': 'error' if index == 0 else 'ok',
            'input': 'i' * 512, 'result': 'o' * 512,
            'input_truncated': False, 'result_truncated': False,
            'command': '', 'command_truncated': False, 'result_observed': True,
            'exit_code': 1 if index == 0 else 0,
        } for index in range(8)]
        sessions.append({'id': sid, 'agent': 'test-agent', 'invocations': invocations,
                         'invocations_truncated': False,
                         'prompt_context': [{'text': 'Captured task context.', 'truncated': False}]})
    packet = {'selection_policy': {'evidence_source': 'sql'}, 'sessions': sessions}
    original = copy.deepcopy(packet)
    template = (resources.files('reflect') / 'data/skills-extraction-prompt.md').read_text()
    prompt, shown = _render_explicit_skill_discovery(conn, template, packet)
    assert {item['id'] for item in shown['sessions']} == {'s0', 's1', 's2'}
    assert shown['selection_policy']['session_selection_truncated'] is False
    for session in shown['sessions']:
        assert session['invocations'][0]['id'] == f"{session['id']}-0"
        assert session['invocations'][0]['exit_code'] == 1
        assert [item['id'] for item in session['invocations'][-2:]] == [f"{session['id']}-6", f"{session['id']}-7"]
        assert session['invocations'][-1]['exit_code'] == 0
        if len(session['invocations']) < 8:
            assert session['invocations_truncated'] is True
    assert packet == original
    assert len(prompt.encode()) <= 16_000


def test_explicit_compaction_keeps_small_observations_before_larger_middle_excerpts(evidence_service):
    from reflect.skill_extraction import _render_explicit_skill_discovery

    _, conn, _ = evidence_service
    sessions = []
    for sid in ("s0", "s1", "s2"):
        invocations = []
        for index in range(8):
            bulk = index in (1, 2, 3)
            invocations.append({
                "id": f"{sid}-{index}".ljust(45, "x"), "step_id": f"{sid}-step-{index}".ljust(45, "x"),
                "tool": "opaque", "status": "error" if index == 0 else "ok",
                "input": "i" * (512 if bulk else 100), "result": "r" * (512 if bulk else 80),
                "input_truncated": False, "result_truncated": False,
                "command": "", "command_truncated": False, "result_observed": True,
                "exit_code": 1 if index == 0 else 0,
            })
        sessions.append({
            "id": sid, "agent": "test-agent", "invocations": invocations, "invocations_truncated": False,
            "tool_flow": ["opaque×8"], "shell_cmds": [], "error_recovery": ["opaque✗→opaque"],
            "prompt_context": [{"text": "context " * (250 if sid == "s0" else 10), "truncated": False}],
        })
    packet = {"selection_policy": {"evidence_source": "sql"}, "sessions": sessions}
    original = copy.deepcopy(packet)
    prompt, shown = _render_explicit_skill_discovery(conn, "policy " * 600, packet)
    assert {session["id"] for session in shown["sessions"]} == {"s0", "s1", "s2"}
    for session in shown["sessions"]:
        retained = {item["id"] for item in session["invocations"]}
        # These smaller observations fit beside the protected boundary context.
        # Their opaque tool name cannot supply an operation-specific preference.
        assert {f"{session['id']}-{index}".ljust(45, "x") for index in (0, 4, 5, 6, 7)} <= retained
    assert packet == original
    assert len(prompt.encode()) <= 16_000


@pytest.mark.parametrize("partial", [False, True])
def test_explicit_discovery_preserves_unique_commands_and_partial_history_summaries(evidence_service, partial):
    from reflect.skill_extraction import (
        _build_skill_evidence_bundle_from_sql,
        _render_explicit_skill_discovery,
    )

    _, conn, _ = evidence_service
    packet = _build_skill_evidence_bundle_from_sql(conn, session_ids={"s0"})
    session = packet["sessions"][0]
    session["shell_cmds"] = ["legacy-only-check --flag"]
    session["invocations_truncated"] = partial
    original = copy.deepcopy(packet)
    _, shown = _render_explicit_skill_discovery(conn, "Draft from evidence.", packet)
    retained = shown["sessions"][0]
    assert retained["shell_cmds"] == ["legacy-only-check --flag"]
    if partial:
        assert retained["tool_flow"] == session["tool_flow"]
        assert retained["error_recovery"] == session["error_recovery"]
        assert not retained.get("derived_summaries_omitted", False)
    else:
        assert "tool_flow" not in retained and "error_recovery" not in retained
        assert retained["derived_summaries_omitted"] is True
    assert packet == original


def test_explicit_compaction_restores_command_summary_when_matching_invocation_is_removed(evidence_service, monkeypatch):
    from reflect import skill_extraction as extraction

    _, conn, _ = evidence_service
    command = "opaque-check --once"
    invocations = [{
        "id": f"call-{index}", "step_id": f"step-{index}", "tool": "opaque", "status": "ok",
        "input": "i" * (512 if index == 1 else 100),
        "result": "r" * (512 if index == 1 else 100),
        "input_truncated": False, "result_truncated": False,
        "command": command if index == 1 else "", "command_truncated": False,
        "result_observed": True, "exit_code": None,
    } for index in range(5)]
    packet = {"selection_policy": {"evidence_source": "sql"}, "sessions": [{
        "id": "s0", "invocations": invocations, "invocations_truncated": False, "shell_cmds": [command],
    }]}
    original = copy.deepcopy(packet)
    monkeypatch.setattr(extraction, "_DISCOVERY_PROMPT_BYTE_LIMIT", 2_200)
    prompt, shown = extraction._render_explicit_skill_discovery(conn, "Draft from evidence.", packet)
    session, = shown["sessions"]
    assert "call-1" not in {item["id"] for item in session["invocations"]}
    assert session["shell_cmds"] == [command]
    assert len(prompt.encode()) <= 2_200
    assert packet == original
