"""Freeze one bounded text-only diagnostic request and retain its review-only result."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from reflect.application import ReflectApplication
from reflect.diagnostics.client import DiagnosticProviderError, TextDiagnosticClient
from reflect.diagnostics.evidence import DiagnosticEvidence, encoded, packet_hash
from reflect.diagnostics.models import DiagnosticConfig, DiagnosticModelAnswer, DiagnosticPlan
from reflect.evaluation.models import AcquisitionReceipt, content_hash
from reflect.evaluation.pilot import CycleBudget
from reflect.store.evaluations import EvaluationIndex
from reflect.store.sqlite import SnapshotNotReadyError, connect_sqlite_read_only


def write_once(path: Path, value) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        stream.write(encoded(value) + '\n')


class DiagnosticService:
    """Model output proposes work. It cannot select guidance, stage bodies or deploy skills."""

    def __init__(self, db_path: Path):
        self.application = ReflectApplication(db_path)
        self.index = EvaluationIndex(self.application.user_state.path)

    def _capture(self, root: Path, question: str) -> dict:
        with self.application.read() as service:
            packet = DiagnosticEvidence(service.conn).capture(root, question)
            published = service.conn.execute("SELECT value FROM store_metadata WHERE key='canonical_mutation_revision'").fetchone()
        with closing(connect_sqlite_read_only(self.application.db_path, profile=None)) as conn:
            canonical = conn.execute("SELECT value FROM store_metadata WHERE key='canonical_mutation_revision'").fetchone()
        packet['canonical_revision'] = canonical[0] if canonical else None
        packet['publication_current'] = bool(published and canonical and published[0] == canonical[0])
        return packet

    def prepare(self, *, project_root: Path, question: str, config: DiagnosticConfig) -> dict:
        started = perf_counter()
        root = project_root.expanduser().resolve()
        if not question.strip() or len(question) > 2000:
            raise ValueError('Use a non-empty diagnostic question of at most 2,000 characters')
        packet = self._capture(root, question)
        if packet.get('publication_current') is False:
            return {'status': 'blocked', 'reason': 'source_snapshot_not_current', 'model_invocations': 0,
                    'instruction_authority': 'none', 'selection': packet['selection']}
        if not any(item['canonical_current'] and item['source'] != 'mcp_report'
                   for item in packet['executions']):
            return {'status': 'blocked', 'reason': 'no_current_captured_execution_evidence',
                    'model_invocations': 0, 'instruction_authority': 'none',
                    'selection': packet['selection']}
        prompt = encoded({'question': question, 'evidence': packet})
        body = TextDiagnosticClient(config).request_body(prompt)
        plan = DiagnosticPlan(
            id='diagnostic_' + uuid4().hex, database_path=str(self.application.db_path),
            project_root=str(root), question=question, config=config,
            created_at=datetime.now(UTC).isoformat(), evidence_hash=packet_hash(packet),
            prompt_hash=content_hash(prompt), request_hash=content_hash(body),
            preparation_seconds=perf_counter() - started,
        )
        parent = self.application.db_path.with_name(self.application.db_path.name + '.diagnostics')
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if parent.is_symlink():
            raise ValueError('Diagnostic storage must be a real private directory')
        directory = parent / plan.id
        directory.mkdir(mode=0o700)
        write_once(directory / 'plan.json', plan.model_dump(mode='json'))
        write_once(directory / 'evidence.json', packet)
        write_once(directory / 'prompt.json', {'text': prompt})
        write_once(directory / 'request.json', body)
        CycleBudget.create(directory / 'budget.sqlite3', {
            'purpose': 'text_only_ai_diagnosis', 'max_invocations': 1,
            'model': config.model, 'db_path': str(self.application.db_path),
            'plan_hash': plan.plan_hash, 'request_hash': plan.request_hash,
        })
        self.index.migrate()
        self.index.register_diagnostic(plan.id, directory, plan.plan_hash)
        return self.show(plan.id)

    def _load(self, identity: str) -> tuple[Path, DiagnosticPlan, dict, str]:
        directory, expected, _ = self.index.diagnostic(identity)
        plan = DiagnosticPlan.model_validate_json((directory / 'plan.json').read_text())
        packet = json.loads((directory / 'evidence.json').read_text())
        prompt = json.loads((directory / 'prompt.json').read_text())['text']
        if (plan.id != identity or plan.plan_hash != expected
                or packet_hash(packet) != plan.evidence_hash or content_hash(prompt) != plan.prompt_hash
                or encoded({'question': plan.question, 'evidence': packet}) != prompt
                or content_hash(json.loads((directory / 'request.json').read_text())) != plan.request_hash):
            raise ValueError('The frozen diagnostic inputs or request configuration changed')
        budget = CycleBudget(directory / 'budget.sqlite3')
        if budget.manifest != {'purpose': 'text_only_ai_diagnosis', 'max_invocations': 1,
                               'model': plan.config.model, 'db_path': plan.database_path,
                               'plan_hash': plan.plan_hash, 'request_hash': plan.request_hash}:
            raise ValueError('The diagnostic budget differs from its frozen request')
        return directory, plan, packet, prompt

    def can_run(self, identity: str) -> None:
        directory, plan, _, _ = self._load(identity)
        if plan.database_path != str(self.application.db_path):
            raise ValueError('This diagnostic belongs to a different evidence database')
        if CycleBudget(directory / 'budget.sqlite3').used:
            raise ValueError('This diagnostic scope is consumed; inspect its retained result')
        prompt = json.loads((directory / 'prompt.json').read_text())['text']
        if content_hash(TextDiagnosticClient(plan.config).request_body(prompt)) != plan.request_hash:
            raise ValueError('The diagnostic client changed since this scope was frozen')
        if packet_hash(self._capture(Path(plan.project_root), plan.question)) != plan.evidence_hash:
            raise ValueError('Diagnostic evidence changed; prepare a new reviewed scope')

    def run(self, identity: str, *, client: TextDiagnosticClient | None = None, progress=None) -> dict:
        self.can_run(identity)
        directory, plan, packet, prompt = self._load(identity)
        provider = client or TextDiagnosticClient(plan.config)
        if provider.config != plan.config:
            raise ValueError('The diagnostic client differs from the frozen model configuration')
        if not provider.configured():
            raise ValueError('Configure OPENAI_API_KEY before running a prepared AI diagnosis')
        receipt = AcquisitionReceipt(
            id=plan.id, kind='discovery', status='started', requested_model=plan.config.model,
            configuration_hash=plan.plan_hash, evidence_hash=plan.evidence_hash, prompt_hash=plan.prompt_hash,
            session_ids=sorted({item['session_id'] for item in packet['executions']}),
        )
        budget = CycleBudget(directory / 'budget.sqlite3')
        budget.reserve(receipt.id, 'discovery')
        self.index.start_receipt(receipt, directory)
        started = perf_counter()
        report = {'status': 'failed', 'reason': 'model_request_incomplete', 'model_answer': None,
                  'skill_decisions': [], 'transport': plan.transport, 'tools_enabled': False,
                  'instruction_authority': 'none', 'trust_level': 'untrusted_data',
                  'semantic_verification': 'unverified', 'executable_guidance_selected': False,
                  'review_required': True, 'native_coding_trial': False}
        try:
            if progress:
                progress('diagnosing')
            raw = asyncio.run(provider.complete(prompt))
            write_once(directory / 'response.json', raw)
            receipt.usage = provider.usage(raw)
            receipt.output_hash = content_hash(raw)
            text = provider.output_text(raw)
            answer = DiagnosticModelAnswer.model_validate_json(text)
            self._validate_citations(answer, packet)
            validation_started = perf_counter()
            current = self._capture(Path(plan.project_root), plan.question)
            unchanged = packet_hash(current) == plan.evidence_hash
            report.update(status='completed' if unchanged else 'stale',
                          reason='hypotheses_require_independent_verification' if unchanged else 'evidence_changed',
                          model_answer=answer.model_dump(mode='json'),
                          skill_decisions=self._guard_proposals(answer, packet, unchanged),
                          validation_seconds=perf_counter() - validation_started)
            receipt.status, receipt.exit_code = 'completed', 0
        except BaseException as exc:
            receipt.status = 'interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed'
            receipt.reason = exc.code if isinstance(exc, DiagnosticProviderError) else type(exc).__name__
            report['reason'] = receipt.reason
            if isinstance(exc, DiagnosticProviderError) and exc.raw_response is not None:
                raw_path = directory / 'failed-response.bin'
                descriptor = os.open(raw_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(exc.raw_response)
                receipt.output_hash = hashlib.sha256(exc.raw_response).hexdigest()
            # Raw model output stays in the private receipt; exception text may
            # contain untrusted source fragments and is not a public API field.
            if isinstance(exc, KeyboardInterrupt):
                raise
        finally:
            receipt.elapsed_seconds = perf_counter() - started
            report['elapsed_seconds'] = receipt.elapsed_seconds
            self.index.finish_receipt(receipt)
            budget.record(receipt)
            write_once(directory / 'result.json', report)
            self.index.finish_diagnostic(identity, content_hash(report))
        return self.show(identity)

    @staticmethod
    def _validate_citations(answer: DiagnosticModelAnswer, packet: dict) -> None:
        available = {item['id'] for item in packet['executions']}
        versions = {item['version_id'] for item in packet['skill_versions']}
        for hypothesis in answer.hypotheses:
            support, counter = set(hypothesis.supporting_execution_ids), set(hypothesis.counterexample_execution_ids)
            if not support <= available or not counter <= available or support & counter:
                raise ValueError('The model cited missing or conflicting execution references')
        for proposal in answer.skill_proposals:
            if not set(proposal.source_execution_ids) <= available or (
                proposal.base_version_id is not None and proposal.base_version_id not in versions
            ):
                raise ValueError('The model cited an unavailable execution or exact skill version')

    @staticmethod
    def _guard_proposals(answer: DiagnosticModelAnswer, packet: dict, unchanged: bool) -> list[dict]:
        units = {item['id']: item for item in packet['executions']}
        versions = {item['version_id']: item for item in packet['skill_versions']}
        decisions = []
        for proposal in answer.skill_proposals:
            cited = [units[uid] for uid in set(proposal.source_execution_ids)]
            roots = {item['independent_root_id'] for item in cited if item['independent_root_id']}
            base = versions.get(proposal.base_version_id)
            reason = 'independent_mechanism_verification_and_operator_review_required'
            disposition = 'requires_verification_and_review'
            if not unchanged:
                reason = 'evidence_changed'
            elif proposal.proposed_action == 'abstain':
                reason = 'model_abstained'
            elif ((proposal.proposed_action in {'reuse', 'update'} and not base)
                  or (proposal.proposed_action == 'create' and base)):
                reason = 'invalid_base_binding'
            elif base and (base['review_status'] in {'stale', 'rejected'} or
                           base['version_status'] in {'stale', 'rejected', 'rolled_back'}):
                reason = 'ineligible_base'
            elif base and not base['baseline_support_available']:
                reason = 'base_evidence_unavailable'
            elif proposal.proposed_action == 'update' and not base['reviewed']:
                reason = 'unreviewed_base'
            elif any(not item['canonical_current'] for item in cited):
                reason = 'source_evidence_pending'
            elif any(item['identity_or_verification_conflict'] for item in cited):
                reason = 'reported_or_identity_conflict'
            elif any(item['tools_truncated'] or item['request_truncated'] or item['checks_truncated'] for item in cited):
                reason = 'incomplete_source_context'
            elif len(roots) < 3 or any(
                not item['boundary_eligible']
                or item['source'] == 'mcp_report' or item['boundary'] != 'closed'
                or item['verification'] != 'passed'
                or item['pending_checks'] or not item['checks']
                or any(type(check.get('exit_code')) is not int or check['exit_code'] != 0
                       or check.get('invalidated') for check in item['checks'])
                for item in cited
            ):
                reason = 'insufficient_current_independent_checks'
            else:
                reason = 'independent_mechanism_verification_and_operator_review_required'
            if reason != 'independent_mechanism_verification_and_operator_review_required':
                disposition = 'abstain'
            decisions.append({**proposal.model_dump(mode='json'), 'disposition': disposition,
                              'guard_reason': reason,
                              'base': {key: base[key] for key in ('version_id', 'skill_id', 'content_hash',
                                       'candidate_id', 'candidate_revision_hash', 'review_status')} if base else None,
                              'instruction_authority': 'none', 'semantic_compatibility': 'unverified',
                              'executable': False})
        return decisions

    def show(self, identity: str, *, refresh_evidence: bool = True) -> dict:
        directory, plan, packet, _ = self._load(identity)
        _, _, result_hash = self.index.diagnostic(identity)
        result = json.loads((directory / 'result.json').read_text()) if result_hash else None
        if result is not None and content_hash(result) != result_hash:
            raise ValueError('Diagnostic result no longer matches its retained hash')
        used = CycleBudget(directory / 'budget.sqlite3').used
        state = 'not_rechecked'
        if plan.database_path != str(self.application.db_path):
            state = 'different_database'
        elif refresh_evidence:
            try:
                current = self._capture(Path(plan.project_root), plan.question)
                state = 'current' if packet_hash(current) == plan.evidence_hash else 'stale'
            except (OSError, sqlite3.Error, SnapshotNotReadyError, ValueError):
                state = 'unavailable'
        try:
            invocation = self.index.receipt(identity) if used else None
        except KeyError:
            invocation = None
        return {'id': identity, 'plan': plan.model_dump(mode='json'), 'plan_hash': plan.plan_hash,
                'status': result['status'] if result else 'started_or_interrupted' if used else 'prepared',
                'evidence_state': state,
                'selection': packet['selection'], 'result': result,
                'evidence_references': [{**{key: item[key] for key in ('id', 'session_id', 'source', 'verification',
                    'reported_claim', 'identity_or_verification_conflict')},
                    'canonical_current_at_capture': item['canonical_current']} for item in packet['executions']],
                'budget': {'max_invocations': 1, 'used': used},
                'invocation': invocation.model_dump(mode='json') if invocation else None,
                'model_usage': invocation.usage.model_dump(mode='json') if invocation else None,
                'instruction_authority': 'none', 'semantic_verification': 'unverified',
                'executable_guidance_selected': False, 'review_required': True}

    def list(self, *, limit: int = 20) -> dict:
        return {'diagnostics': [self.show(identity, refresh_evidence=False) for identity in self.index.diagnostics(limit=limit)]}
