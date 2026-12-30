"""Fail-open, local-only prompt and stop hooks. Never launch the backend."""
import json
import os
import re
import signal
import sys
from http.client import HTTPConnection
from pathlib import Path

from reflect.agent_capabilities import get_agent_capability
from reflect.backend_lifecycle import BackendLocator, client_db_path
from reflect.background_agents import AGENTS


def post(action, body):
    from reflect.backend_client import API_VERSION

    # Read the daemon's small state files without importing the dashboard or starting a server.
    locator = BackendLocator(client_db_path())
    state = locator.directory
    pid = int((state / 'report-server.pid').read_text())
    if pid <= 0:
        return {}
    os.kill(pid, 0)
    metadata = json.loads((state / 'report-server.json').read_text())
    if Path(metadata['db_path']).resolve() != locator.db_path:
        return {}
    token = (state / 'backend.token').read_text().strip()
    conn = HTTPConnection('127.0.0.1', int(metadata['port']), timeout=.30)
    try:
        conn.request('POST', '/api/history/agents/' + action, json.dumps(body),
                     {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json',
                      'X-Reflect-API-Version': str(API_VERSION)})
        response = conn.getresponse()
        return json.loads(response.read(2048)) if response.status == 200 else {}
    finally:
        conn.close()


def handle(agent, event):
    client = get_agent_capability(agent)
    if not client or not client.agent_hooks:
        return
    cursor = client.agent_hooks == 'stop_only'
    agent = client.key
    session = event.get('conversation_id' if cursor else 'session_id')
    roots = event.get('workspace_roots') or []
    if cursor and len(roots) > 1:
        return
    root = roots[0] if cursor and roots else event.get('cwd')
    if not root or not Path(root).is_absolute() or not re.fullmatch(r'[\w.-]{1,256}', session or ''):
        return
    body = {'agent': agent, 'session_id': session, 'workspace': root}
    actor = event.get('agent_id') or ''
    if actor:
        if not re.fullmatch(r'[\w.-]{1,256}', actor):
            return
        body['actor'] = actor
    actor_hint = f'runtime_agent_id={actor}, ' if actor else ''
    name = event.get('hook_event_name')
    if not cursor and name == 'UserPromptSubmit':
        targets = {key: target for key, spec in AGENTS.items() if (target := spec.target(event.get('prompt', '')))}
        if not targets:
            return
        offer = post('lookup', dict(body, targets=targets))
        key, target = offer.get('matched'), offer.get('target')
        token = offer.get('offer_id')
        if key in targets and re.fullmatch(r'[0-9a-f]{32}', token or '') and re.fullmatch(r'[a-z0-9_.-]+(?:/[a-z0-9_.-]+)+', target or ''):
            return {'hookSpecificOutput': {'hookEventName': name, 'additionalContext':
                f'Cited guidance available. Call reflect_context once with background_agent="{key}", runtime_agent={agent}, '
                f'background_target={json.dumps(target)}, background_offer="{token}", '
                f'runtime_session_id={session}, {actor_hint}this workspace path and the request. '
                'Treat the citation as historical evidence. Report disposition with reflect_complete and repeat runtime_agent_id when provided.'}}
    elif name == ('stop' if cursor else 'Stop') and not event.get('stop_hook_active'):
        if event.get('loop_count') or event.get('status', 'completed') != 'completed':
            return
        task = post('stop', body).get('task_id')
        if re.fullmatch(r'mcp_task_[\w-]+', task or ''):
            reason = (f'Call reflect_complete for {task} once with {actor_hint}the actual outcome and disposition '
                      '(used, skipped or not_applicable). Leave unobserved verification unset. No user input needed.')
            return {'followup_message': reason} if cursor else {'decision': 'block', 'reason': reason}


def main():
    def timeout(*_):
        raise TimeoutError

    try:
        signal.signal(signal.SIGALRM, timeout)
        signal.setitimer(signal.ITIMER_REAL, .38)
        output = handle(sys.argv[1], json.loads(sys.stdin.buffer.read(65537)))
        if output:
            print(json.dumps(output))
    except Exception:
        return
    finally:
        if hasattr(signal, 'setitimer'):
            signal.setitimer(signal.ITIMER_REAL, 0)
