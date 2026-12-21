"""Source-owned context events and honest coverage of the captured streams."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

from pydantic import Field

from reflect.execution_assessment import attrs_dict, explicit_exit
from reflect.schema.base import ReflectModel
from reflect.store.sqlite import id_scope
from reflect.telemetry_facts import event_time
from reflect.tool_inputs import resolve_skill_path, skill_read_paths
from reflect.tool_outcomes import observed_tool_result


class ContextProfile(ReflectModel):
    session_id: str
    profile_id: str
    observed_counts: dict[str, int] = Field(default_factory=dict)
    other_counts: dict[str, int] = Field(default_factory=dict)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    artifact_count: int = 0
    artifact_counts: dict[str,int] = Field(default_factory=dict)
    coverage_receipt_count: int = 0
    coverage_offset: int = 0
    coverage: list[dict[str, Any]] = Field(default_factory=list)
    coverage_state: str = 'unknown'
    exposure: str = 'unknown'
    warnings: list[str] = Field(default_factory=list)


def _identity(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def context_event_state(attrs: dict, event: str) -> str:
    """Artifact creation/discovery is distinct from a declared delivery event."""
    name = str(attrs.get('gen_ai.client.hook.event') or attrs.get('event.name') or event).lower().rsplit('.',1)[-1]
    if name in {'contextexposure','memoryexposure'} or attrs.get('gen_ai.memory.exposed') is True:
        return 'observed'
    if name in {'memoryread','memoryload','loadmemory'}:
        return 'attempted'
    return 'mentioned'


class ContextEvidenceStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def record(self, *, source_event_id: str, session_id: str, source: str,
               artifact_id: str, kind: str, observed_at: str, state: str = 'observed',
               source_key: str = '', step_id: str | None = None, task_run_id: str | None = None,
               memory_id: str | None = None, content_hash: str | None = None,
               scope: str = 'step', time_provenance: str = 'observed',
               version_hash: str | None = None, capture_state: str = 'complete') -> str:
        if state not in {'observed', 'offered', 'attempted', 'mentioned'}:
            raise ValueError('Unknown context evidence state')
        if kind not in {'instruction', 'memory', 'skill', 'workflow', 'context'}:
            raise ValueError('Unknown context artifact kind')
        at = event_time(observed_at)
        if not at or at.year<2000:
            time_provenance = 'unavailable'
        source_key = source_key or source
        key = _identity(source_key, session_id, source_event_id)
        self.conn.execute("""INSERT INTO context_exposures(id,memory_id,artifact_id,kind,state,scope,
            session_id,step_id,task_run_id,content_hash,source,source_key,source_event_id,
            observed_at,created_at,updated_at,time_provenance,version_hash,capture_state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            state=excluded.state,step_id=excluded.step_id,task_run_id=excluded.task_run_id,
            content_hash=excluded.content_hash,scope=excluded.scope,kind=excluded.kind,
            observed_at=excluded.observed_at,time_provenance=excluded.time_provenance,version_hash=excluded.version_hash,capture_state=excluded.capture_state
            WHERE version_hash IS NOT excluded.version_hash OR capture_state IS NOT excluded.capture_state
               OR time_provenance IS NOT excluded.time_provenance OR state IS NOT excluded.state OR step_id IS NOT excluded.step_id
               OR task_run_id IS NOT excluded.task_run_id OR content_hash IS NOT excluded.content_hash
               OR scope IS NOT excluded.scope OR kind IS NOT excluded.kind OR observed_at IS NOT excluded.observed_at""",
            (key,memory_id,artifact_id,kind,state,scope,session_id,step_id,task_run_id,content_hash,
             source,source_key,source_event_id,observed_at,observed_at,observed_at,time_provenance,version_hash,capture_state))
        return key

    def record_coverage(self, *, source_key: str, session_id: str, declared_scope: str,
                        decoder_version: int, checkpoint: str, state: str,
                        started_at: str | None, ended_at: str | None, reason: str = '') -> str:
        if state not in {'complete_for_source', 'partial', 'unknown'}:
            raise ValueError('Unknown context coverage state')
        self.conn.execute("""INSERT INTO context_capture_receipts VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(session_id,source_key,declared_scope) DO UPDATE SET
              decoder_version=excluded.decoder_version,checkpoint=excluded.checkpoint,state=excluded.state,
              started_at=excluded.started_at,ended_at=excluded.ended_at,reason=excluded.reason
            WHERE decoder_version IS NOT excluded.decoder_version OR checkpoint IS NOT excluded.checkpoint
              OR state IS NOT excluded.state OR started_at IS NOT excluded.started_at
              OR ended_at IS NOT excluded.ended_at OR reason IS NOT excluded.reason""",
            (_identity(session_id,source_key,declared_scope),session_id,source_key,declared_scope,
             decoder_version,checkpoint,state,started_at,ended_at,reason))

        return _identity(session_id,source_key,declared_scope)

    def record_offers(self, *, session_id: str, task_run_id: str, observed_at: str,
                      memories: list[dict], skills: list[dict], workflow_id: str | None = None) -> int:
        count = 0
        for kind, items, id_key in (('memory', memories, 'memory_id'), ('skill', skills, 'skill_id')):
            seen = set()
            for item in items:
                artifact = item.get(id_key)
                if not artifact or artifact in seen:
                    continue
                seen.add(artifact)
                memory = self.conn.execute('SELECT id FROM memories WHERE id=?',(artifact,)).fetchone() if kind == 'memory' else None
                self.record(session_id=session_id,task_run_id=task_run_id,
                    source_event_id=f'{task_run_id}:{kind}:{artifact}',source_key='task-context-offer',
                    source='reflect_context',artifact_id=artifact,memory_id=memory[0] if memory else None,
                    kind=kind,state='offered',scope='task',observed_at=observed_at,content_hash=item.get('content_hash') or None)
            if kind == 'memory':
                count = len(seen)
        if workflow_id:
            self.record(session_id=session_id,task_run_id=task_run_id,source_event_id=f'{task_run_id}:workflow',
                source_key='task-context-offer',source='reflect_context',artifact_id=workflow_id,
                kind='workflow',state='offered',scope='task',observed_at=observed_at)
        self.record_coverage(session_id=session_id,source_key=f'task-offer:{task_run_id}',
            declared_scope='reflect_prepared_context',decoder_version=1,checkpoint=task_run_id,
            state='partial',started_at=observed_at,ended_at=observed_at,
            reason='Server prepared context; client receipt and hidden provider context are not established.')
        return count

    def profiles(self, session_ids: set[str], *, coverage_offset: int = 0) -> dict[str, ContextProfile]:
        if not session_ids:
            return {}
        scope,params = id_scope('session_id',session_ids)
        counts = defaultdict(Counter)
        flags = defaultdict(Counter)
        for sid,kind,state,n,legacy,partial,unknown_time,unknown_hash in self.conn.execute(f"""
            SELECT session_id,kind,state,COUNT(*),MAX(legacy_coalesced),
              MAX(capture_state!='complete'),MAX(time_provenance!='observed'),MAX(content_hash IS NULL OR content_hash='')
            FROM context_exposures WHERE {scope} GROUP BY session_id,kind,state""",params):
            counts[sid][kind if state=='observed' else 'state:'+state] += n
            flags[sid]['legacy'] |= legacy
            if state=='observed':
                flags[sid]['partial'] |= partial
                flags[sid]['unknown_time'] |= unknown_time
                flags[sid]['unknown_hash'] |= unknown_hash
        artifacts = defaultdict(list)
        artifact_counts = defaultdict(Counter)
        fingerprints = {sid:hashlib.sha256() for sid in sorted(session_ids)}
        fields = ('artifact_id','kind','content_hash','version_hash','capture_state','source','scope')
        cursor = self.conn.execute(f"""SELECT session_id,{','.join(fields)},MIN(memory_id) memory_id
            FROM context_exposures WHERE {scope} AND state='observed'
            GROUP BY session_id,{','.join(fields)} ORDER BY session_id,{','.join(fields)}""",params)
        for sid,*values in cursor:
            artifact = dict(zip((*fields,'memory_id'),values,strict=True))
            fingerprints[sid].update(json.dumps({key:artifact[key] for key in fields},sort_keys=True).encode()+b'\n')
            artifact_counts[sid][artifact['kind']] += 1
            if len(artifacts[sid])<50:
                artifacts[sid].append(artifact)
        coverage = defaultdict(list)
        receipt_counts = {}
        cursor = self.conn.execute(f"""WITH ranked AS (
            SELECT *,ROW_NUMBER() OVER(PARTITION BY session_id ORDER BY id) ordinal,
              COUNT(*) OVER(PARTITION BY session_id) receipt_count,
              MAX(declared_scope='legacy_context_history') OVER(PARTITION BY session_id) has_legacy
            FROM context_capture_receipts WHERE {scope})
            SELECT * FROM ranked WHERE ordinal>? AND ordinal<=? ORDER BY session_id,id""",[*params,coverage_offset,coverage_offset+50])
        names = [column[0] for column in cursor.description]
        for values in cursor:
            receipt = dict(zip(names,values,strict=True))
            sid = receipt['session_id']
            flags[sid]['legacy'] |= receipt.pop('has_legacy')
            receipt_counts[sid] = receipt.pop('receipt_count')
            receipt.pop('ordinal')
            coverage[sid].append(receipt)
        for sid,n,legacy in self.conn.execute(f"SELECT session_id,COUNT(*),MAX(declared_scope='legacy_context_history') FROM context_capture_receipts WHERE {scope} GROUP BY session_id",params):
            receipt_counts[sid] = n
            flags[sid]['legacy'] |= legacy
        result = {}
        for sid in sorted(session_ids):
            warnings = []
            if flags[sid]['legacy']:
                warnings.append('Historical exposures were coalesced or superseded; earlier delivery times may be unavailable.')
            if flags[sid]['partial']:
                warnings.append('Some captured artifact payloads are partial or unavailable; complete version content was not observed.')
            if flags[sid]['unknown_time']:
                warnings.append('Some context event times are unavailable; they cannot establish chronological inheritance.')
            if flags[sid]['unknown_hash']:
                warnings.append('Some captured artifacts have no observed content hash; their historical version is unknown.')
            warnings.append('Coverage describes declared captured sources, not hidden provider instructions or unobserved context.')
            observed = {kind:n for kind,n in counts[sid].items() if not kind.startswith('state:')}
            result[sid] = ContextProfile(session_id=sid,profile_id='ctx_'+fingerprints[sid].hexdigest()[:24],
                observed_counts=observed,other_counts={key.removeprefix('state:'):n for key,n in counts[sid].items() if key.startswith('state:')},
                artifacts=artifacts[sid],artifact_count=sum(artifact_counts[sid].values()),artifact_counts=dict(artifact_counts[sid]),
                coverage=coverage[sid],coverage_receipt_count=receipt_counts.get(sid,0),coverage_offset=coverage_offset,coverage_state='partial' if receipt_counts.get(sid) else 'unknown',
                exposure='observed' if observed else 'unknown',warnings=warnings)
        return result

    def observed_for_execution(self, execution_id: str) -> bool:
        row = self.conn.execute("""SELECT 1 FROM context_exposures ce JOIN execution_units eu
            ON eu.id=? AND eu.session_id=ce.session_id WHERE ce.state='observed' AND ce.time_provenance='observed'
            AND julianday(ce.observed_at)<=julianday(COALESCE(eu.ended_at,eu.started_at)) AND (
              EXISTS(SELECT 1 FROM execution_unit_steps eus WHERE eus.execution_unit_id=eu.id AND eus.step_id=ce.step_id)
              OR EXISTS(SELECT 1 FROM mcp_task_runs tr WHERE tr.id=ce.task_run_id AND tr.execution_unit_id=eu.id)
              OR (ce.scope='session' AND ce.time_provenance='observed' AND julianday(ce.observed_at)<=julianday(COALESCE(eu.ended_at,eu.started_at))
                  AND (ce.valid_until IS NULL OR julianday(ce.valid_until)>julianday(eu.started_at)))) LIMIT 1""",
            (execution_id,)).fetchone()
        return row is not None


def _context_reply(value: object) -> dict:
    parsed = attrs_dict(value)
    if parsed.get('isError') is True or parsed.get('is_error') is True:
        return {}
    if isinstance(parsed.get('structuredContent'), dict):
        parsed = parsed['structuredContent']
    blocks = parsed.get('content')
    if isinstance(blocks,list) and len(blocks) == 1 and isinstance(blocks[0],dict):
        parsed = attrs_dict(blocks[0].get('text'))
    return parsed


class ContextEvidenceProjector:
    """Project source-backed tool results, never package installation or prose mentions."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.store = ContextEvidenceStore(conn)

    def refresh(self, session_ids: set[str]) -> None:
        if not session_ids:
            return
        params = sorted(session_ids)
        cursor = self.conn.execute(f"""SELECT ti.id, ti.session_id, ti.step_id, ti.tool_name, ti.status,
                ti.raw_attrs_json, ti.input_preview_redacted, ti.output_preview_redacted,
                ti.output_hash, ti.created_at, w.root_path
            FROM tool_invocations ti
            JOIN sessions s ON s.id=ti.session_id LEFT JOIN workspaces w ON w.id=s.workspace_id
            WHERE ti.session_id IN ({','.join('?' for _ in params)})""",params)
        names = [column[0] for column in cursor.description]
        seen = []
        for values in cursor:
            row = dict(zip(names,values,strict=True))
            tool = str(row['tool_name'] or '').lower()
            name = tool.rsplit('__', 1)[-1].rsplit('.', 1)[-1]
            is_context = name in {'reflect_context', 'reflect_ask'}
            is_read = name in {'read', 'read_file', 'readfile'}
            is_shell = name in {'exec', 'exec_command', 'bash', 'shell'}
            resource_read = re.search(r'(?:^|[._])skills(?:__|\.)read$', tool)
            if not (is_context or is_read or is_shell or resource_read):
                continue

            attrs = attrs_dict(row['raw_attrs_json'])
            success = observed_tool_result(attrs) and row['status'] in {'ok', 'success', 'completed'}
            reads = skill_read_paths(attrs, name) if is_shell else []
            if is_shell and not reads:
                continue
            payload = attrs_dict(attrs.get('gen_ai.client.tool.input') or row['input_preview_redacted'])
            paths = []
            if is_read:
                path = payload.get('file_path') or payload.get('path') or attrs.get('gen_ai.client.file_path')
                if isinstance(path, str) and PurePosixPath(path).name == 'SKILL.md':
                    paths.append((path, success))
            elif reads:
                loaded = success and explicit_exit({**row, 'raw_attrs_json': attrs}) == 0
                paths = [(path, loaded and single) for path, single in reads]

            reply = {}
            if success and (is_context or resource_read):
                reply = _context_reply(attrs.get('gen_ai.client.tool.output') or row['output_preview_redacted'])
            if not paths and not reply:
                continue

            # Only candidate deliveries need step timing or the terminal-event fallback.
            step = self.conn.execute(
                "SELECT started_at, ended_at, raw_attrs_json FROM steps WHERE id=?", (row['step_id'],)
            ).fetchone()
            if step is None:
                continue
            started_at, ended_at, step_attrs = step
            result_at = attrs.get('reflect.tool.result_at')
            if not result_at and observed_tool_result(attrs_dict(step_attrs)):
                result_at = ended_at
            parsed_time = event_time(result_at)
            known_time = bool(parsed_time and parsed_time.year>=2000 and attrs.get('reflect.tool.result_time_provenance',attrs.get('reflect.time.provenance')) in {None,'observed'})
            at = str(result_at if known_time else started_at or row['created_at'])
            common = {'session_id':row['session_id'],'source_key':'tool-context','step_id':row['step_id'],
                      'observed_at':at,'time_provenance':'observed' if known_time else 'unavailable'}
            truncated = any(attrs.get(key) is True for key in ('reflect.payload.truncated','gen_ai.client.tool.output.truncated','tool.output.truncated'))
            if is_context and success:
                structured = any(isinstance(reply.get(key),list) for key in ('memories','selected_skills','guidance'))
                if structured and all(isinstance(reply.get(key,[]),list) for key in ('memories','selected_skills','guidance')):
                    truncated = truncated or any(item.get('content_truncated') or item.get('instructions_truncated')
                        for key in ('memories','selected_skills') for item in reply.get(key,[]) if isinstance(item,dict))
                    seen.append(self.store.record_coverage(session_id=row['session_id'],source_key=f"tool-context:{row['id']}",
                        declared_scope='reflect_context_reply',decoder_version=2,checkpoint=str(row['output_hash'] or _identity(reply)),
                        state='partial' if truncated or not known_time else 'complete_for_source',
                        started_at=str(result_at) if known_time else None,ended_at=str(result_at) if known_time else None,
                        reason='Captured structured terminal reply; excerpts and unknown result timing remain partial. Hidden provider context is outside this scope.'))
                    for field,kind in (('memories','memory'),('selected_skills','skill')):
                        for item in reply.get(field,[]):
                            if not isinstance(item,dict):
                                continue
                            artifact = str(item.get('id') or item.get('skill_id') or '')
                            content = item.get('content') if kind=='memory' else item.get('instructions')
                            if not artifact or not isinstance(content,str) or not content.strip():
                                continue
                            partial = truncated or bool(item.get('content_truncated') or item.get('instructions_truncated'))
                            seen.append(self.store.record(**common,source='reflect_context',source_event_id=f"{row['id']}:{field}:{artifact}",
                                artifact_id=artifact,kind=kind,content_hash=hashlib.sha256(content.encode()).hexdigest(),
                                version_hash=item.get('content_hash'),capture_state='partial' if partial else 'complete',task_run_id=reply.get('task_run_id')))
                    guidance = reply.get('guidance')
                    if reply.get('workflow_id') and isinstance(guidance,list) and any(isinstance(g,str) and g.strip() for g in guidance):
                        seen.append(self.store.record(**common,source='reflect_context',source_event_id=f"{row['id']}:workflow",
                            artifact_id=str(reply['workflow_id']),kind='workflow',content_hash=_identity(guidance),
                            capture_state='partial' if truncated else 'complete',task_run_id=reply.get('task_run_id')))
            if resource_read:
                resource,content = reply.get('resource'),reply.get('contents')
                if success and isinstance(resource,str) and resource.endswith('/SKILL.md') and isinstance(content,str) and content.strip():
                    seen.append(self.store.record(**common,source='skill_resource',source_event_id=f"{row['id']}:{resource}",
                        artifact_id=resource,kind='skill',content_hash=hashlib.sha256(content.encode()).hexdigest(),
                        capture_state='partial' if truncated else 'complete'))
                    seen.append(self.store.record_coverage(session_id=row['session_id'],source_key=f"tool-context:{row['id']}",
                        declared_scope='skill_resource_reply',decoder_version=2,checkpoint=hashlib.sha256(content.encode()).hexdigest(),
                        state='partial' if truncated or not known_time else 'complete_for_source',
                        started_at=str(result_at) if known_time else None,ended_at=str(result_at) if known_time else None,
                        reason='Captured terminal skill resource reply; installation alone is not delivery.'))
            for path, loaded in paths:
                resolved = resolve_skill_path(path,attrs,row['root_path'] or '')
                seen.append(self.store.record(**common,source='tool_result',source_event_id=f"{row['id']}:{resolved}",
                    artifact_id=str(resolved or path),kind='skill',state='observed' if loaded else 'attempted',
                    content_hash=attrs.get('file.content_hash') or attrs.get('reflect.skill.content_hash'),
                    capture_state='partial' if truncated or any(key in payload for key in ('offset','limit','start_line','end_line')) else 'unknown'))
        self.conn.execute('CREATE TEMP TABLE IF NOT EXISTS context_seen(id TEXT PRIMARY KEY)')
        self.conn.execute('DELETE FROM context_seen')
        self.conn.executemany('INSERT OR IGNORE INTO context_seen VALUES(?)',((key,) for key in seen))
        self.conn.execute(f"DELETE FROM context_exposures WHERE source_key='tool-context' AND session_id IN ({','.join('?' for _ in params)}) AND id NOT IN (SELECT id FROM context_seen)",params)
        self.conn.execute(f"DELETE FROM context_capture_receipts WHERE source_key GLOB 'tool-context:*' AND session_id IN ({','.join('?' for _ in params)}) AND id NOT IN (SELECT id FROM context_seen)",params)
        self.conn.execute('DROP TABLE context_seen')
