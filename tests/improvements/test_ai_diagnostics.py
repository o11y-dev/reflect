"""Scripted transport checks, not model-quality or native engineering trials."""
import json
from pathlib import Path

import httpx
import pytest

from reflect.diagnostics.client import TextDiagnosticClient
from reflect.diagnostics.evidence import DiagnosticEvidence
from reflect.diagnostics.models import DiagnosticConfig
from reflect.diagnostics.service import DiagnosticService
from tests.improvements.test_skill_drafting_evidence import _draft
from tests.improvements.test_skill_drafting_evidence import evidence_service as evidence_service


def answer(*, action='create', base=None, units=None):
    ids = units if units is not None else ['u0', 'u1', 'u2']
    return {'summary': 'A hypothesis requiring code verification.', 'hypotheses': [{
        'observed_behavior': 'The recorded operations include a scoped check.',
        'suspected_mechanism': 'A proposed mechanism, not a verified causal finding.',
        'prerequisites': ['The target and check scope must match.'],
        'supporting_execution_ids': ['u0'], 'counterexample_execution_ids': ['u3'],
        'proposed_verification': 'Independently inspect code and run a relevant acceptance check.',
    }], 'skill_proposals': [{
        'proposed_action': action, 'base_version_id': base, 'mechanism': 'Bounded edit and check.',
        'prerequisites': ['Same repository and mechanism.'], 'source_execution_ids': ids,
        'rationale': 'A proposal supported only by the cited recorded evidence.',
    }]}


def response(value=None, *, status='completed', model='diagnostic-test'):
    return {'id': 'scripted-response', 'status': status, 'model': model,
            'output': [{'type': 'message', 'role': 'assistant', 'content': [
                {'type': 'output_text', 'text': json.dumps(answer() if value is None else value)}]}],
            'usage': {'input_tokens': 100, 'input_tokens_details': {'cached_tokens': 10}, 'output_tokens': 20}}


@pytest.fixture
def engine(evidence_service, monkeypatch):
    _, conn, _ = evidence_service
    db = Path(conn.execute('PRAGMA database_list').fetchone()[2])
    service = DiagnosticService(db)
    # This adapter supplies seeded canonical fixtures without publishing a live
    # application snapshot. Product transports exercise the real reader separately.
    monkeypatch.setattr(service, '_capture', lambda root, question: DiagnosticEvidence(conn).capture(root, question))
    monkeypatch.setenv('OPENAI_API_KEY', 'secret-scripted-test-key')
    config = DiagnosticConfig(model='diagnostic-test', base_url='https://diagnostic.invalid/v1')
    return service, conn, config


def prepared(engine):
    service, _, config = engine
    return service.prepare(project_root=Path('/repo'), question='What mechanism should be investigated?', config=config)


def provider(config, handle):
    return TextDiagnosticClient(config, transport=httpx.MockTransport(handle))


def test_frozen_text_only_ai_request_yields_review_only_proposals(engine):
    service, conn, config = engine
    before = conn.total_changes
    plan = prepared(engine)
    assert conn.total_changes == before
    assert plan['budget'] == {'used': 0, 'max_invocations': 1}
    calls = []

    def model(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body['tools'] == [] and body['store'] is False
        assert body['model'] == config.model and body['max_output_tokens'] == 2048
        assert body['text']['format']['type'] == 'json_schema'
        assert 'secret-scripted-test-key' not in request.content.decode()
        assert request.headers['Authorization'] == 'Bearer secret-scripted-test-key'
        return httpx.Response(200, json=response())

    result = service.run(plan['id'], client=provider(config, model))
    assert len(calls) == 1 and conn.total_changes == before
    assert result['status'] == 'completed' and result['budget']['used'] == 1
    report = result['result']
    assert report['skill_decisions'][0]['disposition'] == 'requires_verification_and_review'
    assert report['instruction_authority'] == 'none' and report['tools_enabled'] is False
    assert report['executable_guidance_selected'] is False and report['native_coding_trial'] is False
    assert result['model_usage']['input_tokens'] == 100 and result['model_usage']['output_tokens'] == 20
    with pytest.raises(ValueError, match='consumed'):
        service.run(plan['id'], client=provider(config, model))
    assert len(calls) == 1


@pytest.mark.parametrize('change', ['model', 'tool', 'missing_citation', 'overlap', 'extra_command', 'incomplete'])
def test_invalid_model_output_cannot_escape_or_reopen_its_budget(engine, change):
    service, conn, config = engine
    plan = prepared(engine)
    payload = response()
    if change == 'model':
        payload['model'] = 'substituted-model'
    elif change == 'tool':
        payload['output'].append({'type': 'function_call', 'name': 'exec_command', 'arguments': 'bad'})
    elif change == 'incomplete':
        payload['status'] = 'incomplete'
    else:
        value = answer()
        if change == 'missing_citation':
            value['skill_proposals'][0]['source_execution_ids'] = ['invented']
        elif change == 'overlap':
            value['hypotheses'][0]['counterexample_execution_ids'] = ['u0']
        else:
            value['execute_command'] = 'do not execute this untrusted value'
        payload['output'][0]['content'][0]['text'] = json.dumps(value)
    before = conn.total_changes
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=payload)))
    assert result['status'] == 'failed' and result['result']['skill_decisions'] == []
    assert result['result']['model_answer'] is None and conn.total_changes == before
    assert result['budget']['used'] == 1
    directory, _, _, _ = service._load(plan['id'])
    assert json.loads((directory / 'response.json').read_text()) == payload
    if change == 'incomplete':
        assert result['model_usage']['input_tokens'] == 100
        assert not result['model_usage']['complete']
    with pytest.raises(ValueError, match='consumed'):
        service.can_run(plan['id'])


def test_evidence_changed_during_inference_abstains_and_preserves_raw_response(engine):
    service, conn, config = engine
    plan = prepared(engine)
    def changed(request):
        conn.execute("UPDATE execution_units SET eligible=0 WHERE id='u0'")
        return httpx.Response(200, json=response())
    result = service.run(plan['id'], client=provider(config, changed))
    assert result['status'] == result['evidence_state'] == 'stale'
    assert result['result']['skill_decisions'][0]['disposition'] == 'abstain'
    assert result['result']['skill_decisions'][0]['guard_reason'] == 'evidence_changed'
    assert result['budget']['used'] == 1


@pytest.mark.parametrize('ids', [['u0'], ['u0', 'u0', 'u0'], ['u0', 'u1', 'u3'], ['u0', 'u1', 'u4']])
def test_weak_or_conflicting_support_stays_abstention(engine, ids):
    service, _, config = engine
    plan = prepared(engine)
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=response(answer(units=ids)))))
    assert result['status'] == 'completed'
    decision = result['result']['skill_decisions'][0]
    assert decision['disposition'] == 'abstain'
    assert decision['guard_reason'] == 'insufficient_current_independent_checks'


def test_no_matching_scope_blocks_without_budget_or_model_credentials(engine, monkeypatch):
    service, _, config = engine
    monkeypatch.delenv('OPENAI_API_KEY')
    before = service.index.diagnostics()
    result = service.prepare(project_root=Path('/different-repository'), question='Investigate this repository.', config=config)
    assert result['status'] == 'blocked' and result['model_invocations'] == 0
    assert service.index.diagnostics() == before


def test_edited_frozen_prompt_fails_before_any_invocation(engine):
    service, _, _ = engine
    plan = prepared(engine)
    directory, _, _, _ = service._load(plan['id'])
    (directory / 'prompt.json').write_text(json.dumps({'text': 'changed'}))
    with pytest.raises(ValueError, match='frozen'):
        service.can_run(plan['id'])
    from reflect.evaluation.pilot import CycleBudget
    assert CycleBudget(directory / 'budget.sqlite3').used == 0


def test_missing_credentials_preserve_unconsumed_scope(engine, monkeypatch):
    service, _, _ = engine
    plan = prepared(engine)
    monkeypatch.delenv('OPENAI_API_KEY')
    with pytest.raises(ValueError, match='OPENAI_API_KEY'):
        service.run(plan['id'])
    assert service.show(plan['id'])['budget']['used'] == 0


def test_literal_question_and_archived_client_revision_remain_inspectable(engine, monkeypatch):
    service, _, config = engine
    question = '  Diagnose literal context.\r\n'
    plan = service.prepare(project_root=Path('/repo'), question=question, config=config)
    assert plan['plan']['question'] == question
    original = TextDiagnosticClient.request_body
    def changed(self, prompt):
        body = original(self, prompt)
        body['store'] = True
        return body
    monkeypatch.setattr(TextDiagnosticClient, 'request_body', changed)
    assert service.show(plan['id'])['plan']['question'] == question
    with pytest.raises(ValueError, match='client changed'):
        service.can_run(plan['id'])
    assert service.show(plan['id'])['budget']['used'] == 0


def test_tampered_result_fails_integrity_check(engine):
    service, _, config = engine
    plan = prepared(engine)
    service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=response())))
    directory, _, _, _ = service._load(plan['id'])
    path = directory / 'result.json'
    raw = json.loads(path.read_text())
    raw['executable_guidance_selected'] = True
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='retained hash'):
        service.show(plan['id'])


def test_failed_http_request_is_recorded_once_without_retry(engine):
    service, _, config = engine
    plan = prepared(engine)
    calls = []
    def unavailable(request):
        calls.append(request.url)
        return httpx.Response(503)
    result = service.run(plan['id'], client=provider(config, unavailable))
    assert result['status'] == 'failed' and result['budget']['used'] == 1
    assert len(calls) == 1 and not result['model_usage']['complete']


def test_report_survives_temporarily_unavailable_evidence(engine, monkeypatch):
    from reflect.store.sqlite import SnapshotNotReadyError
    service, _, config = engine
    plan = prepared(engine)
    service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=response())))
    def unavailable(*args):
        raise SnapshotNotReadyError('preparing')
    monkeypatch.setattr(service, '_capture', unavailable)
    result = service.show(plan['id'])
    assert result['evidence_state'] == 'unavailable'
    assert result['result']['model_answer'] and result['budget']['used'] == 1
    assert service.list()['diagnostics'][0]['evidence_state'] == 'not_rechecked'


@pytest.mark.parametrize('action,expected', [('reuse', 'requires_verification_and_review'), ('update', 'abstain')])
def test_exact_pending_base_is_not_rewritten_or_promoted(evidence_service, engine, action, expected):
    workflows, conn, bundle = evidence_service
    service, _, config = engine
    cid = workflows.stage_extracted_skills([_draft()], session_ids=[f's{i}' for i in range(5)], evidence_bundle=bundle)[0]
    skill = workflows.skills.skill_for_candidate(cid)
    version = workflows.skills.show(skill.id).versions[0]
    before = conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (cid,)).fetchone()
    plan = prepared(engine)
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(
        200, json=response(answer(action=action, base=version.id)))))
    assert result['status'] == 'completed'
    decision = result['result']['skill_decisions'][0]
    assert decision['disposition'] == expected
    assert decision['base']['version_id'] == version.id
    assert decision['base']['content_hash'] == version.content_hash
    assert conn.execute('SELECT content_json,revision_hash,status FROM workflow_candidates WHERE id=?', (cid,)).fetchone() == before
    assert workflows.skills.show(skill.id).skill.current_version_id == version.id


def test_child_sessions_do_not_inflate_ai_proposal_support(engine):
    service, conn, config = engine
    conn.execute("UPDATE sessions SET parent_session_id='s0' WHERE id IN ('s1','s2')")
    plan = prepared(engine)
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=response())))
    assert result['result']['skill_decisions'][0]['disposition'] == 'abstain'



def test_reported_and_captured_check_conflict_abstains(engine):
    from tests.improvements.test_skill_learning import _task
    service, conn, config = engine
    task = _task(conn)
    conn.execute("UPDATE mcp_task_runs SET execution_unit_id='u0',verification_passed=0 WHERE id=?", (task,))
    plan = prepared(engine)
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, json=response())))
    decision = result['result']['skill_decisions'][0]
    assert decision['disposition'] == 'abstain'
    assert decision['guard_reason'] == 'reported_or_identity_conflict'


def test_whole_request_deadline_is_consumed_once(engine):
    import asyncio
    service, _, config = engine
    config = config.model_copy(update={'timeout_seconds': .01})
    plan = service.prepare(project_root=Path('/repo'), question='Inspect recorded behavior.', config=config)
    async def delayed(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json=response())
    result = service.run(plan['id'], client=provider(config, delayed))
    assert result['status'] == 'failed' and result['result']['reason'] == 'TimeoutError'
    assert result['budget']['used'] == 1 and not result['model_usage']['complete']


def test_budget_manifest_cannot_change_the_frozen_allowance(engine):
    import sqlite3

    from reflect.evaluation.pilot import CycleBudget
    service, _, _ = engine
    plan = prepared(engine)
    directory, _, _, _ = service._load(plan['id'])
    budget = CycleBudget(directory / 'budget.sqlite3')
    manifest = {**budget.manifest, 'max_invocations': 2}
    with sqlite3.connect(budget.path) as conn:
        conn.execute("UPDATE metadata SET value=? WHERE key='manifest'", (json.dumps(manifest),))
    with pytest.raises(ValueError, match='budget differs'):
        service.can_run(plan['id'])
    assert budget.used == 0


def test_foreign_database_may_inspect_but_cannot_execute_a_scope(engine):
    service, _, _ = engine
    plan = prepared(engine)
    service.application.db_path = service.application.db_path.with_name('different.db')
    assert service.show(plan['id'])['evidence_state'] == 'different_database'
    with pytest.raises(ValueError, match='different evidence database'):
        service.can_run(plan['id'])


def test_malformed_provider_response_is_retained_without_public_source_fragments(engine):
    service, _, config = engine
    plan = prepared(engine)
    raw = b'not-json untrusted-private-response'
    result = service.run(plan['id'], client=provider(config, lambda request: httpx.Response(200, content=raw)))
    assert result['status'] == 'failed' and result['result']['reason'] == 'provider_invalid_json'
    assert result['budget']['used'] == 1 and not result['model_usage']['complete']
    assert 'untrusted-private-response' not in json.dumps(result)
    directory, _, _, _ = service._load(plan['id'])
    assert (directory / 'failed-response.bin').read_bytes() == raw
