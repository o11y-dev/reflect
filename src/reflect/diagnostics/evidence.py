"""Read-only bounded evidence for model diagnosis, independent of keyword grouping gates."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from reflect.evaluation.models import content_hash
from reflect.improvements.measurement_validity import EXECUTION_EVIDENCE_CURRENT_SQL
from reflect.improvements.procedures import independent_session
from reflect.improvements.scope import ImprovementScopeResolver, session_scope_predicate
from reflect.improvements.skill_drafting import skill_artifact_identity
from reflect.improvements.skill_maintenance import SkillMaintenancePlanner
from reflect.improvements.skills import SkillRegistryService
from reflect.memory import MemoryService
from reflect.memory.repository_symbols import SOURCE_KIND


def encoded(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class DiagnosticEvidence:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def capture(self, project_root: Path, question: str) -> dict:
        scope = ImprovementScopeResolver(self.conn).path(project_root)
        predicate, parameters = session_scope_predicate(scope)
        total = self.conn.execute(f'''SELECT COUNT(*) FROM execution_units eu
            JOIN sessions s ON s.id=eu.session_id WHERE {predicate}''', parameters).fetchone()[0]
        rows = self.conn.execute(f'''SELECT eu.id,eu.session_id,eu.source,eu.started_at,
            substr(eu.boundary_json,1,32769),({EXECUTION_EVIDENCE_CURRENT_SQL}),eu.eligible
            FROM execution_units eu JOIN sessions s ON s.id=eu.session_id
            WHERE {predicate} ORDER BY eu.started_at DESC,eu.id LIMIT 49''', parameters).fetchall()
        units = []
        for uid, sid, source, at, raw, current, eligible in rows[:48]:
            try:
                assessment = json.loads(raw or '{}').get('assessment') or {} if len(raw or '') <= 32768 else {}
                if not isinstance(assessment, dict):
                    assessment = {}
            except (ValueError, AttributeError):
                assessment = {}
            tool_rows = self.conn.execute('''SELECT ti.id,ti.step_id,ti.tool_name,ti.status,
                substr(ti.input_preview_redacted,1,301),substr(ti.output_preview_redacted,1,401)
                FROM execution_unit_steps eus JOIN steps st ON st.id=eus.step_id
                JOIN tool_invocations ti ON ti.step_id=st.id WHERE eus.execution_unit_id=?
                ORDER BY st.seq,ti.id LIMIT 7''', (uid,)).fetchall()
            partial = len(tool_rows) > 6
            tools = []
            for iid, step, name, status, args, output in tool_rows[:6]:
                clipped = len(args or '') > 300 or len(output or '') > 400
                tools.append({'id': iid, 'step_id': step, 'tool': name, 'status': status,
                              'input': (args or '')[:300], 'output': (output or '')[:400],
                              'excerpt_truncated': clipped})
                partial |= clipped
            request = self.conn.execute('''SELECT request FROM (SELECT st.seq, COALESCE(
                (SELECT cf.content_preview_redacted FROM conversation_facts cf
                 WHERE cf.step_id=st.id AND cf.kind='prompt' AND cf.role='user' ORDER BY cf.id LIMIT 1),
                json_extract(st.raw_attrs_json,'$."gen_ai.client.prompt.text"'),
                json_extract(st.raw_attrs_json,'$."gen_ai.client.prompt"')) AS request
                FROM execution_unit_steps eus JOIN steps st ON st.id=eus.step_id
                WHERE eus.execution_unit_id=?) WHERE NULLIF(request,'') IS NOT NULL
                ORDER BY seq LIMIT 1''', (uid,)).fetchone()
            prompt = str(request[0] or '') if request else ''
            checks = assessment.get('checks') or []
            valid_checks = isinstance(checks, list) and all(isinstance(item, dict) for item in checks)
            observed = source != 'mcp_report'
            claims = self.conn.execute('''SELECT tr.id,tr.outcome,tr.verification_passed,
                tr.runtime_identity_conflict,tr.runtime_session_id FROM mcp_task_runs tr
                WHERE tr.execution_unit_id=? ORDER BY tr.completed_at DESC,tr.id LIMIT 2''', (uid,)).fetchall()
            claim = claims[0] if claims else None
            conflict = len(claims) > 1 or bool(claim and (claim[3] or claim[4] != sid or claim[1] not in {None, 'success'} or (
                claim[2] is not None and assessment.get('verification') in {'passed', 'failed'}
                and bool(claim[2]) != (assessment['verification'] == 'passed'))))
            units.append({
                'id': uid, 'session_id': sid, 'source': source, 'started_at': at,
                'independent_root_id': independent_session(self.conn, sid),
                'canonical_current': bool(current), 'boundary_eligible': bool(eligible),
                'request': prompt[:500], 'request_truncated': len(prompt) > 500,
                'verification': assessment.get('verification', 'unknown') if observed else 'unavailable',
                'boundary': assessment.get('boundary', 'unknown'),
                'checks': checks[:8] if valid_checks else [],
                'checks_truncated': not valid_checks or len(checks) > 8,
                'pending_checks': bool(assessment.get('pending_check_step_ids')),
                'reported_claim': {'task_run_id': claim[0], 'outcome': claim[1],
                                   'verification_passed': claim[2]} if claim else None,
                'identity_or_verification_conflict': conflict,
                'tools': tools, 'tools_truncated': partial,
                'independent_acceptance': 'unknown',
            })
        # Retain available counterexamples before filling the bounded recent
        # sample. This is a selection policy, never a population success rate.
        selected = []
        for state in ('failed', 'unknown', 'passed'):
            found = next((item for item in units if item['verification'] == state), None)
            if found and found not in selected:
                selected.append(found)
        selected.extend(item for item in units if item not in selected)
        selected = selected[:12]
        inventory = self._inventory(scope.repo_id, scope.workspace_id)
        facts = [item for item in MemoryService(self.conn, maintain_search_index=False).select_context(
            question, path=project_root, limit=3)
            if item.get('source') == SOURCE_KIND and item.get('validation_status') == 'validated'
            and len(encoded(item).encode()) <= 3000]
        packet = {
            'schema_version': 1, 'trust_level': 'untrusted_data', 'instruction_authority': 'none',
            'scope': {'repo_id': scope.repo_id, 'workspace_id': scope.workspace_id, 'matched': scope.matched},
            'selection': {'recorded_execution_count': total, 'scanned_execution_limit': 48,
                          'policy': 'recent_with_available_verification_counterexamples',
                          'truncated': total > len(selected)},
            'executions': selected, 'skill_versions': inventory, 'repository_facts': facts,
            'limitations': ['Recorded checks do not establish independent task acceptance.',
                            'Code-level cause and semantic compatibility require independent verification.',
                            'Candidate inventory is bounded and scoped, not exhaustive applicability.'],
        }
        # Drop complete records; never cut a skill's prerequisites or body into
        # a misleading complete preview. Explicitly retain coverage limits.
        while len(encoded(packet).encode()) > 12_000:
            packet['selection']['truncated'] = True
            if inventory:
                inventory.pop()
            elif len(selected) > 1:
                selected.pop()
            elif facts:
                facts.pop()
            else:
                packet['executions'] = []
                break
        packet['selection']['selected_execution_count'] = len(packet['executions'])
        packet['selection']['selected_skill_version_count'] = len(inventory)
        return packet

    def _inventory(self, repo_id, workspace_id) -> list[dict]:
        if not repo_id and not workspace_id:
            return []
        rows = self.conn.execute('''SELECT v.id,v.skill_id,v.content_hash,v.content_markdown,
            v.workflow_json,wc.id,wc.revision_hash,wc.status,v.status FROM skills sk
            JOIN skill_versions v ON v.id=sk.current_version_id
            JOIN workflow_candidates wc ON wc.id=v.workflow_candidate_id
            LEFT JOIN observations o ON o.id=wc.observation_id
            WHERE (? IS NOT NULL AND (o.repo_id=? OR json_extract(v.workflow_json,
                '$.workflow_contract.applicability.repo_id')=?))
                OR (? IS NULL AND json_extract(v.workflow_json,
                '$.workflow_contract.applicability.workspace_id')=?)
            ORDER BY v.created_at DESC,v.id LIMIT 9''',
            (repo_id, repo_id, repo_id, repo_id, workspace_id)).fetchall()
        result = []
        registry = SkillRegistryService(self.conn)
        planner = SkillMaintenancePlanner(self.conn)
        for vid, sid, digest, body, raw, cid, revision, status, version_status in rows[:8]:
            if len(body.encode()) > 4000:
                continue
            workflow = json.loads(raw)
            try:
                registry.reviewed_version(vid)
                reviewed = True
            except ValueError:
                reviewed = False
            candidate = registry.repository.get_candidate(cid)
            try:
                if candidate is None:
                    raise ValueError('Missing exact candidate')
                planner._previous_evidence({
                    'candidate_id': cid, 'candidate_revision_hash': revision,
                    'contract_signature': skill_artifact_identity(candidate.title, candidate.content).contract_signature,
                    'evidence': candidate.content.get('evidence') or {},
                })
                baseline = True
            except ValueError:
                baseline = False
            item = {'version_id': vid, 'skill_id': sid, 'content_hash': digest,
                    'candidate_id': cid, 'candidate_revision_hash': revision, 'review_status': status,
                    'reviewed': reviewed, 'instructions_as_reference_data': body,
                    'version_status': version_status, 'baseline_support_available': baseline,
                    'preconditions': workflow.get('preconditions'),
                    'abstain_when': workflow.get('abstain_when'),
                    'source_evidence': workflow.get('evidence') or {}}
            if len(encoded(item).encode()) <= 6000:
                result.append(item)
        return result


def packet_hash(packet: dict) -> str:
    return content_hash(packet)
