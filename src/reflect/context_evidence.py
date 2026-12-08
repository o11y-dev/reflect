"""Source-owned context events and honest coverage of the captured streams."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

from pydantic import Field

from reflect.execution_assessment import attrs_dict, explicit_exit
from reflect.schema.base import ReflectModel
from reflect.telemetry_facts import event_time
from reflect.tool_inputs import resolve_skill_path, skill_read_paths


class ContextProfile(ReflectModel):
    session_id: str
    profile_id: str
    observed_counts: dict[str, int] = Field(default_factory=dict)
    other_counts: dict[str, int] = Field(default_factory=dict)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    coverage: list[dict[str, Any]] = Field(default_factory=list)
    coverage_state: str = 'unknown'
    exposure: str = 'unknown'
    warnings: list[str] = Field(default_factory=list)


def _identity(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class ContextEvidenceStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def record(self, *, source_event_id: str, session_id: str, source: str,
               artifact_id: str, kind: str, observed_at: str, state: str = 'observed',
               source_key: str = '', step_id: str | None = None, task_run_id: str | None = None,
               memory_id: str | None = None, content_hash: str | None = None,
               scope: str = 'step') -> str:
        if state not in {'observed', 'offered', 'attempted', 'mentioned'}:
            raise ValueError('Unknown context evidence state')
        if kind not in {'instruction', 'memory', 'skill', 'workflow', 'context'}:
            raise ValueError('Unknown context artifact kind')
        source_key = source_key or source
        key = _identity(source_key, session_id, source_event_id)
        self.conn.execute("""INSERT INTO context_exposures(id,memory_id,artifact_id,kind,state,scope,
            session_id,step_id,task_run_id,content_hash,source,source_key,source_event_id,
            observed_at,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            state=excluded.state,step_id=excluded.step_id,task_run_id=excluded.task_run_id,
            content_hash=excluded.content_hash,scope=excluded.scope,kind=excluded.kind,
            observed_at=excluded.observed_at
            WHERE state IS NOT excluded.state OR step_id IS NOT excluded.step_id
               OR task_run_id IS NOT excluded.task_run_id OR content_hash IS NOT excluded.content_hash
               OR scope IS NOT excluded.scope OR kind IS NOT excluded.kind OR observed_at IS NOT excluded.observed_at""",
            (key,memory_id,artifact_id,kind,state,scope,session_id,step_id,task_run_id,content_hash,
             source,source_key,source_event_id,observed_at,observed_at,observed_at))
        return key

    def record_coverage(self, *, source_key: str, session_id: str, declared_scope: str,
                        decoder_version: int, checkpoint: str, state: str,
                        started_at: str | None, ended_at: str | None, reason: str = '') -> None:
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

    def profiles(self, session_ids: set[str]) -> dict[str, ContextProfile]:
        if not session_ids:
            return {}
        params = sorted(session_ids)
        marks = ','.join('?' for _ in params)
        records: dict[str, list[dict]] = defaultdict(list)
        for table in ('context_exposures', 'context_capture_receipts'):
            cursor = self.conn.execute(f'SELECT * FROM {table} WHERE session_id IN ({marks}) ORDER BY id', params)
            names = [column[0] for column in cursor.description]
            for row in cursor:
                records[table + ':' + str(row[names.index('session_id')])].append(dict(zip(names,row,strict=True)))
        result = {}
        for sid in params:
            rows = records['context_exposures:' + sid]
            observed = [row for row in rows if row['state'] == 'observed']
            artifacts = {json.dumps({key: row[key] for key in ('artifact_id','memory_id','kind','content_hash','source','scope')}, sort_keys=True)
                         for row in observed}
            artifacts = [json.loads(raw) for raw in sorted(artifacts)]
            coverage = records['context_capture_receipts:' + sid]
            warnings = []
            if any(row['legacy_coalesced'] for row in rows):
                warnings.append('Historical exposures were coalesced; earlier delivery times may be unavailable.')
            if any(not row['content_hash'] for row in observed):
                warnings.append('Some captured artifacts have no observed content hash; their historical version is unknown.')
            warnings.append('Coverage describes declared captured sources, not hidden provider instructions or unobserved context.')
            result[sid] = ContextProfile(session_id=sid,profile_id='ctx_' + _identity(artifacts)[:24],
                observed_counts=dict(Counter(row['kind'] for row in observed)),
                other_counts=dict(Counter(row['state'] for row in rows if row['state'] != 'observed')),
                artifacts=artifacts,coverage=coverage,coverage_state='partial' if coverage else 'unknown',
                exposure='observed' if observed else 'unknown',warnings=warnings)
        return result

    def observed_for_execution(self, execution_id: str) -> bool:
        row = self.conn.execute("""SELECT 1 FROM context_exposures ce JOIN execution_units eu
            ON eu.id=? AND eu.session_id=ce.session_id WHERE ce.state='observed' AND (
              EXISTS(SELECT 1 FROM execution_unit_steps eus WHERE eus.execution_unit_id=eu.id AND eus.step_id=ce.step_id)
              OR EXISTS(SELECT 1 FROM mcp_task_runs tr WHERE tr.id=ce.task_run_id AND tr.execution_unit_id=eu.id)
              OR (ce.scope='session' AND julianday(ce.observed_at)<=julianday(COALESCE(eu.ended_at,eu.started_at))
                  AND (ce.valid_until IS NULL OR julianday(ce.valid_until)>julianday(eu.started_at)))) LIMIT 1""",
            (execution_id,)).fetchone()
        return row is not None


def _context_reply(value: object) -> dict:
    parsed = attrs_dict(value)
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
        cursor = self.conn.execute(f"""SELECT ti.*,st.started_at,w.root_path
            FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
            JOIN sessions s ON s.id=ti.session_id LEFT JOIN workspaces w ON w.id=s.workspace_id
            WHERE ti.session_id IN ({','.join('?' for _ in params)})""", params)
        names = [column[0] for column in cursor.description]
        seen = []
        for values in cursor:
            row = dict(zip(names, values, strict=True))
            attrs = attrs_dict(row['raw_attrs_json'])
            name = str(row['tool_name'] or '').lower().rsplit('__',1)[-1].rsplit('.',1)[-1]
            at = row['started_at'] or row['created_at']
            if not event_time(at):
                continue
            common = {'session_id': row['session_id'], 'source_key': 'tool-context', 'step_id': row['step_id'], 'observed_at': at}
            success = row['status'] in {'ok','success','completed'} and attrs.get('reflect.tool.terminal') is not False
            if name in {'reflect_context', 'reflect_ask'} and success:
                reply = _context_reply(attrs.get('gen_ai.client.tool.output') or row['output_preview_redacted'])
                if not isinstance(reply.get('memories', []),list) or not isinstance(reply.get('selected_skills', []),list):
                    continue
                self.store.record_coverage(session_id=row['session_id'],source_key=f"tool-context:{row['id']}",
                    declared_scope='reflect_context_reply',decoder_version=1,checkpoint=str(row['output_hash'] or row['id']),
                    state='complete_for_source',started_at=at,ended_at=at,
                    reason='Captured successful structured tool reply; hidden provider context is outside this scope.')
                for field, kind in (('memories','memory'),('selected_skills','skill')):
                    for item in reply.get(field,[]):
                        if not isinstance(item,dict):
                            continue
                        artifact = str(item.get('id') or item.get('skill_id') or '')
                        content = item.get('content') if kind == 'memory' else item.get('instructions')
                        if not artifact or not isinstance(content,str) or not content.strip():
                            continue
                        seen.append(self.store.record(**common,source='reflect_context',source_event_id=f"{row['id']}:{field}:{artifact}",
                            artifact_id=artifact,kind=kind,content_hash=item.get('content_hash'),task_run_id=reply.get('task_run_id')))
                guidance = reply.get('guidance')
                if reply.get('workflow_id') and isinstance(guidance, list) and any(isinstance(g, str) and g.strip() for g in guidance):
                    seen.append(self.store.record(**common,source='reflect_context',source_event_id=f"{row['id']}:workflow",
                        artifact_id=str(reply['workflow_id']),kind='workflow',content_hash=_identity(guidance),
                        task_run_id=reply.get('task_run_id')))
            payload = attrs_dict(attrs.get('gen_ai.client.tool.input') or row['input_preview_redacted'])
            paths = []
            if name in {'read','read_file','readfile'}:
                path = payload.get('file_path') or payload.get('path') or attrs.get('gen_ai.client.file_path')
                if isinstance(path,str):
                    paths.append((path,success))
            elif name in {'exec_command','bash','shell'}:
                paths = [(path, single and explicit_exit(row) == 0) for path,single in skill_read_paths(attrs,name)]
            for path, loaded in paths:
                if PurePosixPath(path).name != 'SKILL.md':
                    continue
                resolved = resolve_skill_path(path,attrs,row['root_path'] or '')
                seen.append(self.store.record(**common,source='tool_result',source_event_id=f"{row['id']}:{resolved}",
                    artifact_id=str(resolved or path),kind='skill',state='observed' if loaded else 'attempted',
                    content_hash=attrs.get('file.content_hash') or attrs.get('reflect.skill.content_hash')))
        self.conn.execute('CREATE TEMP TABLE IF NOT EXISTS context_seen(id TEXT PRIMARY KEY)')
        self.conn.execute('DELETE FROM context_seen')
        self.conn.executemany('INSERT OR IGNORE INTO context_seen VALUES(?)',((key,) for key in seen))
        self.conn.execute(f"DELETE FROM context_exposures WHERE source_key='tool-context' AND session_id IN ({','.join('?' for _ in params)}) AND id NOT IN (SELECT id FROM context_seen)",params)
        self.conn.execute('DROP TABLE context_seen')
