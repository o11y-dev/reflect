"""Thin CLI over the shared frozen AI diagnostic resource."""
from pathlib import Path
from urllib.parse import quote

import click

from reflect.cli import backend
from reflect.cli.common import REFLECT_HOME, echo_json
from reflect.diagnostics.models import DiagnosticConfig


def _settings(fn):
    fn = click.option('--db-path', type=click.Path(path_type=Path),
                      default=REFLECT_HOME / 'state' / 'reflect.db')(fn)
    return click.option('--json', 'as_json', is_flag=True)(fn)


def _display(payload, as_json):
    if as_json:
        echo_json(payload)
        return
    if 'diagnostics' in payload:
        for item in payload['diagnostics']:
            _display(item, False)
        return
    if payload['status'] == 'blocked':
        click.echo('Blocked: ' + payload['reason'])
        return
    click.echo(f"{payload['id']} · {payload['status']} · evidence {payload['evidence_state']}")
    click.echo(f"Model {payload['plan']['config']['model']} · requests {payload['budget']['used']}/1")
    for item in (payload.get('result') or {}).get('skill_decisions', []):
        click.echo(f"{item['proposed_action']} · {item['disposition']} · {item['guard_reason']}")
    click.echo('Hypotheses and proposals require independent verification and operator review.')


@click.group()
def diagnose():
    """Prepare and inspect AI hypotheses; run one explicitly budgeted text-only request."""


@diagnose.command('prepare')
@click.argument('question')
@click.option('--project-root', type=click.Path(path_type=Path), default=Path('.'))
@click.option('--model', required=True)
@click.option('--base-url', default='https://api.openai.com/v1', show_default=True)
@click.option('--timeout', 'timeout_seconds', type=click.FloatRange(min=0, max=120, min_open=True), default=60)
@click.option('--max-output-tokens', type=click.IntRange(256, 4096), default=2048)
@click.option('--reasoning-effort', type=click.Choice(['low', 'medium']), default='low')
@_settings
def prepare(question, project_root, model, base_url, timeout_seconds, max_output_tokens, reasoning_effort, db_path, as_json):
    """Freeze evidence and a one-request budget without contacting a model."""
    try:
        config = DiagnosticConfig(model=model, base_url=base_url, timeout_seconds=timeout_seconds,
                                  max_output_tokens=max_output_tokens, reasoning_effort=reasoning_effort)
    except ValueError as exc:
        raise click.ClickException('Use a valid model, HTTPS API base and bounded token/time settings.') from exc
    payload = backend.request(db_path, 'POST', '/api/diagnostics', body={
        'project_root': str(project_root.expanduser().resolve()), 'question': question,
        'config': config.model_dump(mode='json')})
    _display(payload, as_json)


@diagnose.command('run')
@click.argument('identity')
@click.option('--wait/--no-wait', default=True)
@_settings
def run(identity, wait, db_path, as_json):
    """Spend the prepared scope's single request; failures cannot be retried."""
    backend.submit(db_path, '/api/diagnostics/' + quote(identity, safe='') + '/run', {},
                   wait=wait, as_json=as_json)


@diagnose.command('show')
@click.argument('identity')
@_settings
def show(identity, db_path, as_json):
    """Inspect retained hypotheses, citations, versions, guards and usage."""
    _display(backend.request(db_path, 'GET', '/api/diagnostics/' + quote(identity, safe='')), as_json)


@diagnose.command('list')
@click.option('--limit', type=click.IntRange(1, 100), default=20)
@_settings
def diagnoses(limit, db_path, as_json):
    """List prepared and completed analyses without model invocations."""
    _display(backend.request(db_path, 'GET', '/api/diagnostics', params={'limit': limit}), as_json)
