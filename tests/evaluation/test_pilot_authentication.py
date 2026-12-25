"""Scripted children check frozen pilot credentials; no provider calls are made."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from reflect.evaluation.pilot import PilotCycle


def test_pilot_key_choice_and_endpoint_reach_source_child_without_global_changes(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-pilot-key')
    monkeypatch.setenv('CODEX_API_KEY', 'fixture-parent-key')
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://api.openai.com/v1')
    binary = tmp_path / 'bin'
    binary.mkdir()
    script = binary / 'codex'
    script.write_text(
        f'#!{sys.executable}\n'
        'import json,os,sys\n'
        'assert os.environ["CODEX_API_KEY"]=="fixture-pilot-key"\n'
        'assert \'openai_base_url="https://api.openai.com/v1"\' in sys.argv\n'
        'print(json.dumps({"type":"fixture.auth","matched":True}))\n'
        'print(json.dumps({"type":"thread.started","thread_id":"scripted-source"}))\n'
        'print(json.dumps({"type":"turn.failed"}))\n'
        'raise SystemExit(3)\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv('PATH', str(binary) + os.pathsep + os.environ['PATH'])
    cycle = PilotCycle.create(
        tmp_path / 'pilot', source_root=Path(__file__).resolve().parents[2],
        model='scripted-no-model', authentication='openai_api_key',
    )
    assert cycle.budget.used == 0
    assert cycle.status()['native_authentication'] == 'openai_api_key'
    assert 'fixture-pilot-key' not in json.dumps(cycle.manifest)
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://changed.invalid/v1')
    result = cycle.collect()
    assert result['stage'] == 'blocked' and cycle.budget.used == 1
    stdout = list((cycle.root / 'sources').glob('trials/*/stdout.log'))
    assert len(stdout) == 1 and '"matched": true' in stdout[0].read_text()
    assert os.environ['CODEX_API_KEY'] == 'fixture-parent-key'


def test_pilot_missing_key_blocks_before_any_native_start_or_budget_reservation(tmp_path, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    binary = tmp_path / 'bin'
    binary.mkdir()
    marker = tmp_path / 'unexpected-start'
    script = binary / 'codex'
    script.write_text(f'#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\nraise SystemExit(3)\n')
    script.chmod(0o755)
    monkeypatch.setenv('PATH', str(binary) + os.pathsep + os.environ['PATH'])
    cycle = PilotCycle.create(
        tmp_path / 'pilot', source_root=Path(__file__).resolve().parents[2],
        model='scripted-no-model', authentication='openai_api_key',
    )
    result = cycle.collect()
    assert result['stage'] == 'blocked' and cycle.budget.used == 0
    assert cycle.budget.receipts() == []
    assert not marker.exists()


@pytest.mark.parametrize('authentication', ['invented-mode', ''])
def test_invalid_pilot_credential_choice_is_rejected_before_preparing_files(tmp_path, authentication):
    root = tmp_path / 'pilot'
    with pytest.raises(ValueError, match='authentication|current|openai_api_key'):
        PilotCycle.create(
            root, source_root=Path(__file__).resolve().parents[2],
            model='scripted-no-model', authentication=authentication,
        )
    assert not root.exists()


def test_discovery_key_handoff_precedes_budget_and_keeps_receipt_secret_free(tmp_path, monkeypatch):
    from reflect.evaluation.discovery import DiscoveryInvocation
    from reflect.store.evaluations import EvaluationIndex

    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-discovery-key')
    monkeypatch.setenv('CODEX_API_KEY', 'fixture-parent-key')
    starts = []
    invocation = DiscoveryInvocation(
        EvaluationIndex(tmp_path / 'actions.db'), root=tmp_path / 'receipts',
        requested_model='scripted-no-model', authentication='openai_api_key',
        api_endpoint='https://api.openai.com/v1',
        before_invocation=lambda receipt: starts.append(receipt.id),
    )
    script = (
        'import json,os; assert os.environ["CODEX_API_KEY"]=="fixture-discovery-key"; '
        'print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"[]"}})); '
        'print(json.dumps({"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}))'
    )
    result = invocation.run([sys.executable, '-I', '-c', script], prompt='Scripted fixture',
                            evidence={}, cwd=tmp_path, bounded=True, output_format='codex_jsonl')
    assert result.returncode == 0 and len(starts) == 1
    assert invocation.receipt.status == 'completed'
    assert 'fixture-discovery-key' not in invocation.receipt.model_dump_json()
    assert os.environ['CODEX_API_KEY'] == 'fixture-parent-key'


def test_discovery_missing_key_never_reserves_a_model_start(tmp_path, monkeypatch):
    from reflect.evaluation.discovery import DiscoveryInvocation
    from reflect.store.evaluations import EvaluationIndex

    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    starts = []
    invocation = DiscoveryInvocation(
        EvaluationIndex(tmp_path / 'actions.db'), root=tmp_path / 'receipts',
        requested_model='scripted-no-model', authentication='openai_api_key',
        before_invocation=lambda receipt: starts.append(receipt.id),
    )
    with pytest.raises(ValueError, match='OPENAI_API_KEY'):
        invocation.run([sys.executable, '-I', '-c', 'raise AssertionError("must not run")'],
                       prompt='Scripted fixture', evidence={}, cwd=tmp_path,
                       bounded=True, output_format='codex_jsonl')
    assert starts == []


def test_pilot_authoring_command_keeps_frozen_endpoint_and_shell_key_exclusion(monkeypatch):
    from reflect.authoring_harnesses import build_authoring_command

    monkeypatch.setenv('OPENAI_BASE_URL', 'https://changed.invalid/v1')
    capability = SimpleNamespace(skill_cli='codex', skill_cli_flags=(), skill_cli_output='codex_jsonl')
    command = build_authoring_command(
        capability, 'scripted-no-model', authentication='openai_api_key',
        api_endpoint='https://api.openai.com/v1',
    )
    assert 'read-only' in command.argv
    assert 'openai_base_url="https://api.openai.com/v1"' in command.argv
    assert 'shell_environment_policy.exclude=["OPENAI_API_KEY","CODEX_API_KEY"]' in command.argv


def test_other_authoring_harness_cannot_select_codex_key_credentials(monkeypatch):
    from reflect.authoring_harnesses import build_authoring_command

    monkeypatch.setattr('reflect.authoring_harnesses.subprocess.run',
                        lambda *_a, **_k: pytest.fail('Reject the mode before any CLI probe'))
    capability = SimpleNamespace(skill_cli='cursor-agent', skill_cli_flags=(), skill_cli_output='cursor_jsonl')
    with pytest.raises(ValueError, match='Codex|authentication'):
        build_authoring_command(capability, 'scripted-no-model', authentication='openai_api_key')


def test_authoring_cannot_ignore_invalid_credential_mode_when_no_model_is_selected():
    from reflect.authoring_harnesses import build_authoring_command

    capability = SimpleNamespace(skill_cli='codex', skill_cli_flags=(), skill_cli_output='codex_jsonl')
    with pytest.raises(ValueError, match='authentication|current|openai_api_key'):
        build_authoring_command(capability, None, authentication='invented-mode')


def test_pilot_request_accepts_explicit_credential_source():
    from reflect.evaluation.resources import PilotRequest

    request = PilotRequest(root='/fixture/output', source_root='/fixture/source',
                           model='scripted-no-model', authentication='openai_api_key')
    assert request.authentication == 'openai_api_key'


def test_prepare_cli_freezes_explicit_credentials_without_starting_an_agent(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from reflect.core import main
    from reflect.evaluation.resources import PilotRequest

    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-cli-key')
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://api.openai.com/v1')
    monkeypatch.setattr('reflect.cli.evaluate.backend.prepare_scoped_evaluation', lambda _database: None)

    def local_request(database, method, resource, *, body):
        assert method == 'POST' and resource == '/api/evaluation-pilots'
        values = PilotRequest.model_validate(body).model_dump()
        root, source = Path(values.pop('root')), Path(values.pop('source_root'))
        return PilotCycle.create(root, source_root=source, db_path=database, **values).status()

    monkeypatch.setattr('reflect.cli.evaluate.backend.request', local_request)
    root = tmp_path / 'pilot'
    result = CliRunner().invoke(main, ['evaluate', 'pilot', 'prepare', '--output', str(root),
        '--source-root', str(Path(__file__).resolve().parents[2]), '--model', 'scripted-no-model',
        '--authentication', 'openai_api_key'])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)['native_authentication'] == 'openai_api_key'
    cycle = PilotCycle(root)
    assert cycle.budget.used == 0 and cycle.manifest['authentication'] == 'openai_api_key'
    assert 'fixture-cli-key' not in json.dumps(cycle.manifest)
