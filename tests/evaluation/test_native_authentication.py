"""Scripted processes verify environment handoff, not native API authentication."""
import json
import sys

import pytest

from reflect.evaluation.agents import CodexAgent
from reflect.evaluation.report import build_report
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog


def test_explicit_api_key_mode_reaches_only_the_child_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-openai-key')
    monkeypatch.setenv('CODEX_API_KEY', 'fixture-existing-key')
    agent = CodexAgent('scripted-no-model', authentication='openai_api_key')
    agent.spec.output_format = 'plain'
    script = 'import os; assert os.environ["CODEX_API_KEY"] == "fixture-openai-key"; print("key-handoff-ok")'
    monkeypatch.setattr(agent, 'command', lambda *_args, **_kwargs: [sys.executable, '-I', '-c', script])
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(['no-change'], agent, design='source')
    store = runner.run(plan, tmp_path / 'handoff', agent)
    assert store.read_attempts()[0].accepted
    assert 'key-handoff-ok' in next((store.root / 'trials').glob('*/stdout.log')).read_text()
    assert 'fixture-openai-key' not in (store.root / 'plan.json').read_text()
    assert plan.agent.configuration['authentication'] == 'openai_api_key'
    assert build_report(store).native_authentication == 'openai_api_key'
    import os

    assert os.environ['CODEX_API_KEY'] == 'fixture-existing-key'


def test_missing_api_key_does_not_reach_the_model_budget_callback(tmp_path, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    starts = []
    agent = CodexAgent('scripted-no-model', authentication='openai_api_key')
    monkeypatch.setattr(agent, 'command', lambda *_args, **_kwargs: pytest.fail('No process may start'))
    runner = EvaluationRunner(ScenarioCatalog(), before_invocation=lambda *_: starts.append(True))
    store = runner.run(runner.plan(['no-change'], agent, design='source'), tmp_path / 'missing', agent)
    assert starts == []
    attempt = store.read_attempts()[0]
    assert attempt.status == 'setup_error' and attempt.accepted is None
    assert 'OPENAI_API_KEY' in attempt.reason


def test_authentication_choice_is_bound_to_the_saved_plan(tmp_path):
    from reflect.evaluation.store import EvaluationStore

    runner = EvaluationRunner(ScenarioCatalog())
    agent = CodexAgent('selected', authentication='openai_api_key')
    store = EvaluationStore.create(tmp_path / 'frozen-auth', runner.plan(['no-change'], agent))
    agent.spec.configuration['authentication'] = 'current'
    with pytest.raises(ValueError, match='configuration changed'):
        runner.run_saved(store, agent)
    assert store.invocation_count() == 0 and store.read_preflights() == []
    assert json.loads((store.root / 'plan.json').read_text())['agent']['configuration']['authentication'] == 'openai_api_key'
