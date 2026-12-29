import pytest

from reflect import agent_hook


@pytest.mark.parametrize('agent', ['codex', 'claude', 'cursor'])
def test_agent_hook_avoids_repeat_or_cancel(monkeypatch, agent):
    calls = []

    def post(action, body):
        calls.append(action)
        return {'matched': 'review', 'task_id': 'mcp_task_test'}

    monkeypatch.setattr(agent_hook, 'post', post)
    event = {'session_id': 'one', 'conversation_id': 'one', 'cwd': '/example', 'prompt': 'Review MR org/service!42',
             'hook_event_name': 'UserPromptSubmit'}
    result = agent_hook.handle(agent, event)
    if agent == 'cursor':
        assert not result and not calls
    else:
        assert 'background_agent="review"' in result['hookSpecificOutput']['additionalContext']
        assert 'background_target="org/service"' in result['hookSpecificOutput']['additionalContext']
    event['hook_event_name'] = 'stop' if agent == 'cursor' else 'Stop'
    assert not agent_hook.handle(agent, {**event, 'status': 'aborted'})
    assert not agent_hook.handle(agent, {**event, 'stop_hook_active': True})
    assert not agent_hook.handle(agent, {**event, 'loop_count': 1})
    result = agent_hook.handle(agent, event)
    assert 'mcp_task_test' in result['followup_message' if agent == 'cursor' else 'reason']
    assert calls.count('stop') == 1


@pytest.mark.parametrize(('question', 'expected'), [
    ('Review https://git.example.org/team/sub/service/-/merge_requests/2', 'team/sub/service'),
    ('Check https://github.com/team/service/pull/3', 'team/service'),
    ('Review MR org/repo!3 and org/other!4', None),
    ('What was in org/service!4?', None),
    ('Review PCR for org/service.', 'org/service'),
    ('Review the last PCR', None),
])
def test_review_target_is_bounded_and_unambiguous(question, expected):
    assert agent_hook.AGENTS['review'].target(question) == expected


def test_review_procedure_preserves_explicit_prompt_repository():
    from reflect.background_agents import PROCEDURE

    prompt = 'Review PR org/service. Apply this review procedure:\n' + PROCEDURE
    assert agent_hook.AGENTS['review'].target(prompt) == 'org/service'


@pytest.mark.parametrize('fields', [
    {'background_agent': 'review'},
    {'background_target': 'org/service'},
    {'background_agent': 'review', 'background_target': 'org/service; other'},
    {'background_agent': 'review', 'background_target': 'https://example.org/service'},
    {'background_agent': 'review', 'background_target': 'org/' + 's' * 160},
])
def test_review_context_requires_an_exact_explicit_target(fields):
    from pydantic import ValidationError

    from reflect.backend_resources import ContextRequest

    with pytest.raises(ValidationError):
        ContextRequest(question='Inspect the current diff', path='/example', **fields)


def test_hook_wire_data_never_contains_the_prompt(monkeypatch):
    def post(action, body):
        assert action == 'lookup'
        assert body == {'agent': 'claude', 'workspace': '/example', 'session_id': 'one', 'targets': {'review': 'org/service'}}
        return {'matched': False}

    monkeypatch.setattr(agent_hook, 'post', post)
    assert agent_hook.handle('claude', {'session_id': 'one', 'cwd': '/example', 'hook_event_name': 'UserPromptSubmit',
                                         'prompt': 'Review MR org/service!3 using private context'}) is None


def test_replacement_staleness_and_revocation(tmp_path, monkeypatch):
    from reflect.background_agents import BackgroundAgents
    from reflect.history.models import HistoryMessage, HistorySource
    from reflect.history.store import HistoryStore

    store = HistoryStore(tmp_path / 'test.db')
    service = BackgroundAgents(store)
    root = str(tmp_path)
    with pytest.raises(ValueError):
        service.configure(root, True)
    policy = store.configure(root, include_content=True)
    source = HistorySource('claude', 'prior', tmp_path / 'prior.jsonl', root)
    store.publish(source, [HistoryMessage(0, 'assistant', 'review')], epoch=policy.epoch, checkpoint={})
    service.configure(root, True)
    revision = store.messages(root, source.id)['revision']
    service.review(root, source.id, revision, 0, 'org/repo', 'First')
    monkeypatch.setitem(agent_hook.AGENTS, 'second', agent_hook.AGENTS['review'])
    candidates = {'review': 'org/repo', 'second': 'org/repo'}
    assert service.match(root, 'codex', 'new', candidates) == 'review'
    service.configure(root, True, name='second')
    service.review(root, source.id, revision, 0, 'org/repo', 'Independent', name='second')
    assert service.match(root, 'codex', 'new', candidates) is None
    service.configure(root, False, name='second')
    assert service.match(root, 'codex', 'new', candidates) == 'review'
    assert not service.lookup(root, 'claude', 'prior', 'org/repo')
    assert not service.lookup(tmp_path / 'other', 'claude', 'new', 'org/repo')
    service.review(root, source.id, revision, 0, 'org/repo', 'Second')
    assert service.lookup(root, 'codex', 'new', 'org/repo')['decision']['summary'] == 'Second'
    store.publish(source, [HistoryMessage(1, 'user', 'correction')], epoch=policy.epoch, checkpoint={})
    assert not service.lookup(root, 'codex', 'new', 'org/repo')
    assert service.status(root)['agents']['review']['active_decisions'] == 0
    with pytest.raises(ValueError):
        service.review(root, source.id, revision, 0, 'org/repo', 'Stale')
    service.configure(root, False)
    assert not service.status(root)['agents']['review']['enabled']


def test_doctor_mcp_fresh_process_does_not_boot_backend(tmp_path):
    import json

    from click.testing import CliRunner

    from reflect.cli.agents import doctor_mcp

    db = tmp_path / 'offline.db'
    result = CliRunner().invoke(doctor_mcp, ['--db-path', str(db)])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload['backend'] == 'offline'
    assert {'reflect_health', 'reflect_agents', 'reflect_context'} <= set(payload['tools'])
    assert not db.exists()


def test_hook_uses_running_database_port_only(tmp_path, monkeypatch):
    import json
    import os
    from unittest.mock import Mock

    db = tmp_path / 'custom.db'
    monkeypatch.setenv('REFLECT_DB_PATH', str(db))
    state = tmp_path / 'custom.db.backend'
    state.mkdir()
    (state / 'report-server.pid').write_text(str(os.getpid()))
    (state / 'backend.token').write_text('test')
    config = state / 'report-server.json'
    http = Mock()
    monkeypatch.setattr(agent_hook, 'HTTPConnection', http)
    config.write_text(json.dumps({'db_path': str(tmp_path / 'other.db'), 'port': 8123}))
    assert agent_hook.post('lookup', {}) == {}
    http.assert_not_called()
    config.write_text(json.dumps({'db_path': str(db), 'port': 8123}))
    http.return_value.getresponse.return_value.status = 503
    assert agent_hook.post('lookup', {}) == {}
    http.assert_called_once_with('127.0.0.1', 8123, timeout=.30)


def test_mcp_session_report_requires_exact_workspace(tmp_path, monkeypatch):
    import asyncio

    from reflect import mcp

    async def request(method, route, params):
        assert method == 'GET' and route == '/api/history/agents/session'
        assert params == {'session_id': 'one', 'workspace': str(tmp_path.resolve())}
        return {}

    monkeypatch.setattr(mcp, '_request', request)
    monkeypatch.chdir(tmp_path)
    asyncio.run(mcp.reflect_agents('one'))
