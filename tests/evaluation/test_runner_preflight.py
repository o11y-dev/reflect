"""Actual saved runners gate scripted processes and budgets, not model-quality trials."""
import json
import sqlite3
import sys

import pytest

from reflect.evaluation.agents import CycleCodexAgent, ExternalAgent, ReferenceAgent
from reflect.evaluation.models import RepositorySpec
from reflect.evaluation.pilot import CycleBudget
from reflect.evaluation.preflight import PreflightBlocked
from reflect.evaluation.report import build_report, render_report
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.service import EvaluationService
from reflect.evaluation.store import EvaluationStore
from reflect.evaluation.workspace import RepositoryWorkspace
from reflect.store.evidence_revision import install_evidence_revision_tracking
from reflect.store.snapshots import PublishedSnapshotStore
from tests.evaluation.test_cycle_runtime import repository
from tests.evaluation.test_evaluation_service import approved as approved


def empty_catalog(monkeypatch):
    catalog = ScenarioCatalog()
    original = catalog.get
    case = catalog.get('no-change').model_copy(update={'guidance': '\n'})
    monkeypatch.setattr(catalog, 'get', lambda identity: case if identity == 'no-change' else original(identity))
    return catalog, case


def test_empty_coverage_blocks_actual_runner_before_any_reservation_or_process(tmp_path, monkeypatch):
    catalog, _ = empty_catalog(monkeypatch)
    marker = tmp_path / 'must-not-start'
    agent = ExternalAgent([sys.executable, '-c', 'from pathlib import Path; Path(__import__("sys").argv[1]).touch()', str(marker)])
    budget = CycleBudget.create(tmp_path / 'budget.sqlite3', {'max_invocations': 4})
    runner = EvaluationRunner(catalog, before_invocation=lambda assignment, *_: budget.reserve(assignment.id, 'trial'))
    store = EvaluationStore.create(tmp_path / 'result', runner.plan(['retry-recovery', 'no-change'], agent))
    original_plan = (store.root / 'plan.json').read_bytes()
    with pytest.raises(PreflightBlocked, match='no_additional_intervention'):
        runner.run_saved(store, agent)
    assert not marker.exists() and budget.used == store.invocation_count() == 0
    assert store.read_attempts() == [] and not (store.root / 'trials').exists()
    receipt = store.read_preflights()[0]
    assert receipt.status == 'blocked' and receipt.checks[-1].availability.status == 'empty'
    assert receipt.checks[0].availability.status == 'available'
    report = build_report(store)
    assert report.recorded_attempts == 0 and report.preflight_setup_seconds >= 0
    assert 'blocked' in render_report(report, 'markdown')
    assert (store.root / 'plan.json').read_bytes() == original_plan
    original_receipt = receipt.model_dump()
    with pytest.raises(PreflightBlocked):
        runner.run_saved(store, agent)
    assert budget.used == 0 and len(store.read_preflights()) == 2
    assert store.read_preflights()[0].model_dump() == original_receipt


def test_blocked_cli_keeps_portable_reports_without_a_process(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from reflect.core import main

    catalog, _ = empty_catalog(monkeypatch)
    monkeypatch.setattr('reflect.cli.evaluate.ScenarioCatalog', lambda *_: catalog)
    output = tmp_path / 'blocked-cli'
    result = CliRunner().invoke(main, ['evaluate', 'demo', '--scenario', 'no-change', '--output', str(output)])
    assert result.exit_code != 0 and 'preflight blocked' in result.output
    report = json.loads((output / 'report.json').read_text())
    assert report['recorded_attempts'] == 0 and report['preflight'][0]['status'] == 'blocked'
    assert all((output / ('report.' + suffix)).is_file() for suffix in ('json', 'md', 'html'))
    assert not (output / 'trials').exists()


def test_preflight_receipt_tampering_fails_closed(tmp_path, monkeypatch):
    catalog, _ = empty_catalog(monkeypatch)
    runner, agent = EvaluationRunner(catalog), ReferenceAgent()
    store = EvaluationStore.create(tmp_path / 'tamper', runner.plan(['no-change'], agent))
    with pytest.raises(PreflightBlocked):
        runner.run_saved(store, agent)
    with sqlite3.connect(store.path) as conn:
        key, raw = conn.execute("SELECT key,value FROM metadata WHERE key LIKE 'comparison_preflight:%'").fetchone()
        envelope = json.loads(raw)
        envelope['record']['checks'][0]['availability']['status'] = 'available'
        conn.execute('UPDATE metadata SET value=? WHERE key=?', (json.dumps(envelope), key))
    with pytest.raises(ValueError, match='preflight changed'):
        build_report(store)


def test_explicit_empty_overhead_control_stays_empty_and_frozen(tmp_path, monkeypatch):
    catalog, _ = empty_catalog(monkeypatch)
    runner, agent = EvaluationRunner(catalog), ReferenceAgent()
    plan = runner.plan(['no-change'], agent, comparison_purpose='empty_context_overhead')
    store = runner.run(plan, tmp_path / 'overhead', agent)
    assert all(attempt.accepted for attempt in store.read_attempts())
    receipt = store.read_preflights()[0]
    assert receipt.purpose == plan.comparison_purpose == 'empty_context_overhead'
    assert receipt.status == 'ready' and receipt.checks[0].availability.status == 'empty'
    assert receipt.checks[0].availability.skills == receipt.checks[0].availability.memories == []
    assert 'empty_context_overhead' in (store.root / 'plan.json').read_text()
    with pytest.raises(ValueError, match='Declare'):
        runner.plan(['no-change'], ReferenceAgent(), comparison_purpose='silently_allow_empty')


@pytest.fixture
def saved_skill_comparison(approved, tmp_path, monkeypatch):
    db, app, candidate, _, version, project = approved
    with sqlite3.connect(db) as conn:
        install_evidence_revision_tracking(conn)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='scripted-preflight-source')
    project.rmdir()
    source, revision = repository(tmp_path)
    spec = RepositorySpec(source_root=str(source), revision=revision, project_root=str(project), owner_id='scripted-preflight')
    catalog = ScenarioCatalog()
    RepositoryWorkspace(spec).prepare(catalog.get('no-change'))
    with app.workflow_action(candidate, action_kind='apply') as read:
        read.workflows.apply(candidate, project_root=project)
    service = EvaluationService(db)
    treatment = service.freeze_treatment(version, project)
    cycle = tmp_path / 'cycle'
    budget = CycleBudget.create(cycle / 'budget.sqlite3', {'max_invocations': 2, 'db_path': str(db)})
    (cycle / 'state.json').write_text(json.dumps({'stage': 'comparison_ready'}))
    agent = ExternalAgent([sys.executable], model='scripted-no-model')
    agent.spec.configuration = {'db_path': str(db), 'cycle_root': str(cycle), 'reasoning_effort': 'low'}
    from reflect.evaluation.history import HistorySkillProfile

    agent.spec.configuration['history_skill_sha256'] = HistorySkillProfile().sha256
    plan = EvaluationRunner(catalog).plan(['no-change'], agent, treatment=treatment, repository=spec, seed=0)
    assert plan.assignment_order[0].variant == 'baseline'
    store = EvaluationStore.create(tmp_path / 'comparison', plan)
    service.index.migrate()
    service.index.register(evaluation_id='evaluation_preflight', root=store.root, plan_hash=plan.plan_hash,
                           skill_id=treatment.skill_id, version_id=version, candidate_id=candidate)
    observations = []
    late_changes = []

    def scripted_command(self, workspace, scenario, *, assignment, directory):
        target = workspace / '.agents/skills/check-boundaries/SKILL.md'
        observations.append({'variant': assignment.variant, 'skill_file_present': target.is_file()})
        for change in late_changes:
            change(assignment)
        # A local Python reference repair; it is not a Codex process or AI response.
        return [sys.executable, '-I', '-c',
            'import json,pathlib,sys; data=json.loads(sys.argv[1]); '
            '[(pathlib.Path(k).parent.mkdir(parents=True,exist_ok=True),pathlib.Path(k).write_text(v)) for k,v in data.items()]',
            json.dumps(scenario.reference_files)]

    monkeypatch.setattr(CycleCodexAgent, 'command', scripted_command)
    return service, store, budget, observations, late_changes, app, candidate, project


@pytest.mark.parametrize('invalid', ['uninstalled', 'changed_file', 'withdrawn', 'unpublished'])
def test_saved_service_blocks_unavailable_selection_before_real_budget_and_workspace_reset(saved_skill_comparison, invalid):
    service, store, budget, observations, _, app, candidate, project = saved_skill_comparison
    target = project / '.agents/skills/check-boundaries/SKILL.md'
    if invalid == 'uninstalled':
        target.unlink()
    elif invalid == 'changed_file':
        target.write_text('Changed instructions must never be silently replaced.')
    elif invalid == 'withdrawn':
        with app.workflow_action(candidate, action_kind='review') as read:
            read.conn.execute("UPDATE workflow_candidates SET status='rejected' WHERE id=?", (candidate,))
    else:
        with sqlite3.connect(service.db_path) as conn:
            conn.execute("UPDATE agents SET name=name||'-unpublished'")
    body = target.read_bytes() if target.exists() else None
    sentinel = project / 'README.md'
    sentinel.write_text('Unrelated local state must survive a blocked preflight.')
    with pytest.raises(PreflightBlocked):
        service.run('evaluation_preflight')
    assert budget.used == store.invocation_count() == 0 and observations == []
    assert store.read_attempts() == [] and sentinel.read_text().startswith('Unrelated local state')
    assert (target.read_bytes() if target.exists() else None) == body
    receipt = store.read_preflights()[0]
    assert receipt.status == 'blocked' and receipt.checks[0].availability.skills == []
    if invalid == 'unpublished':
        assert receipt.checks[0].availability.reason == 'source_publication_not_current'
    retained = json.loads((store.root / 'report.json').read_text())
    assert retained['recorded_attempts'] == 0 and retained['preflight'][0]['status'] == 'blocked'


def test_actual_saved_service_preserves_baseline_isolation_and_separate_selection_state(saved_skill_comparison):
    service, store, budget, observations, _, _, _, project = saved_skill_comparison
    original_plan = (store.root / 'plan.json').read_bytes()
    result = service.run('evaluation_preflight')
    assert observations == [{'variant': 'baseline', 'skill_file_present': False},
                            {'variant': 'guided', 'skill_file_present': True}]
    assert budget.used == 2 and all(attempt.accepted for attempt in store.read_attempts())
    checks = store.read_preflights()
    assert [record.phase for record in checks] == ['initial', 'guided_start']
    assert all(record.status == 'ready' for record in checks)
    for record in checks:
        report = record.checks[0].availability
        assert report.skills[0].version_id == store.read_plan().treatment.version_id
        assert report.applicability == 'unassessed' and report.instruction_authority == 'none'
    assert (store.root / 'plan.json').read_bytes() == original_plan
    assert (project / '.agents/skills/check-boundaries/SKILL.md').is_file()
    assert result['report']['preflight_setup_seconds'] >= 0
    assert all(not attempt.native_thread_id for attempt in store.read_attempts())


def test_change_between_baseline_and_guided_is_retained_without_second_paid_start(saved_skill_comparison):
    service, store, budget, observations, changes, _, _, _ = saved_skill_comparison
    def invalidate(assignment):
        if assignment.variant == 'baseline':
            with sqlite3.connect(service.db_path) as conn:
                conn.execute("UPDATE agents SET name=name||'-unpublished'")
    changes.append(invalidate)
    service.run('evaluation_preflight')
    attempts = store.read_attempts()
    assert budget.used == 1 and len(observations) == 1
    assert attempts[0].accepted and attempts[1].status == 'setup_error'
    assert attempts[1].elapsed_seconds is None and attempts[1].total_elapsed_seconds >= 0
    assert store.read_preflights()[-1].status == 'blocked'
    report = json.loads((store.root / 'report.json').read_text())
    assert report['pairs']['unknown'] == 1 and report['variants']['guided']['unknown'] == 1
