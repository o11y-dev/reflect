"""Versioned heuristic evidence shared by cards, comparisons and transports."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from pydantic import Field

from reflect.schema.base import ReflectModel
from reflect.session_rules import DEFAULT_SESSION_RULE_SCORER, context_from_summary
from reflect.store.sqlite import id_scope

MIN_QUALITY_COVERAGE_PCT = 50.0


class SessionQualityEvidence(ReflectModel):
    scope: str = 'session_lifetime'
    score: float | None = None
    coverage_pct: float = 0
    available_dimensions: list[str] = Field(default_factory=list)
    rule_versions: dict[str, int] = Field(default_factory=dict)
    rules_fingerprint: str
    breakdown: list[dict] = Field(default_factory=list)
    reason: str = ''


def quality_from_summary(row: Mapping[str, object]) -> SessionQualityEvidence:
    """Apply existing rules once; absent evidence cannot establish a zero score."""
    scorer = DEFAULT_SESSION_RULE_SCORER
    context = context_from_summary(row, recovered=row.get('recovered_failure_count'))
    breakdown = scorer.breakdown(context)
    for item, definition in zip(breakdown, scorer.rules_payload(), strict=True):
        item.update(id=definition['id'], version=definition['version'])
    tools_available = bool(row.get('_tool_evidence_available',int(row.get('tool_call_count') or row.get('tool_calls') or 0)>0))
    complete_usage = row.get('_usage_complete',all(key in row for key in ('input_tokens','output_tokens','cache_read_tokens')) and any(key in row for key in ('cache_creation_tokens','cache_write_tokens')))
    inputs = {
        'completion': str(row.get('status') or 'unknown') not in {'','unknown','unavailable'} or bool(row.get('has_stop') or row.get('has_subagent_stop')),
        'efficiency': bool(complete_usage),
        'tool_reliability': tools_available,
        'duration_health': row.get('duration_ms') is not None and float(row.get('duration_ms') or 0)>0,
        'error_recovery': bool(row.get('_recovery_evidence_available',tools_available and ('recovered_failure_count' in row or not int(row.get('failure_count') or row.get('failures') or 0)))),
    }
    for item in breakdown:
        if item['id'] in inputs and not inputs[item['id']]:
            item.update(available=False,earned=0,inputs={'evidence_available':False},summary='Observed evidence for this dimension is unavailable.')
    versions = {str(rule['id']): int(rule['version']) for rule in scorer.rules_payload()}
    fingerprint = hashlib.sha256(json.dumps({'rules':scorer.rules_payload(),'evidence_policy_version':1}, sort_keys=True).encode()).hexdigest()
    coverage = scorer.coverage_from_breakdown(breakdown)
    available = coverage >= MIN_QUALITY_COVERAGE_PCT
    return SessionQualityEvidence(
        score=scorer.score_from_breakdown(breakdown) if available else None,
        coverage_pct=coverage,
        available_dimensions=sorted(str(item['id']) for item in breakdown if item['available']),
        rule_versions=versions, rules_fingerprint=fingerprint, breakdown=breakdown,
        reason='' if available else f'Only {coverage:.0f}% of quality evidence is available; at least 50% is required.',
    )


def read_session_quality(
    conn: sqlite3.Connection, session_ids: set[str] | None = None, *, measurements=None, tool_results=None,
) -> dict[str, SessionQualityEvidence]:
    """Read canonical evidence; SQL defaults and partial totals are not observations."""
    from collections import defaultdict

    from reflect.telemetry_facts import event_time
    from reflect.views.measurements import build_measurements
    from reflect.views.tool_results import read_tool_results

    if session_ids == set():
        return {}
    clause,params = id_scope('s.id',session_ids)
    cursor = conn.execute(f"SELECT s.id,s.status,s.started_at,s.ended_at FROM sessions s WHERE {clause}",params)
    names = [column[0] for column in cursor.description]
    rows: list[dict[str, Any]] = [dict(zip(names,row,strict=True)) for row in cursor]
    ids = {row['id'] for row in rows}
    measurement = measurements if measurements is not None else build_measurements(conn,session_ids=ids,usage_only=True)
    if measurement.scope.get('kind') != 'session_lifetime':
        raise ValueError('Quality requires lifetime measurements')
    tools = defaultdict(list)
    for tool in tool_results if tool_results is not None else read_tool_results(conn,ids):
        tools[tool['session_id']].append(tool)
    pending = defaultdict(list)
    if ids:
        pending_scope,pending_params = id_scope('session_id',ids)
        for sid,phase in conn.execute(f"SELECT session_id,phase FROM pending_refresh WHERE {pending_scope} AND phase IN ('canonical','cost','rollup','improvements')",pending_params):
            pending[sid].append(phase)
    result = {}
    for row in rows:
        sid = row['id']
        usage = measurement.sessions.get(sid,{})
        observed = usage.get('observed_usage',0)
        row['_usage_complete'] = bool(observed and not usage.get('estimated_usage') and all(usage['token_bucket_records'][key]==observed for key in ('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens')))
        row['token_provenance'] = 'local_telemetry' if row['_usage_complete'] else 'unavailable'
        if row['_usage_complete']:
            row.update({key:usage[key] for key in ('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens')})
        all_tools = tools[sid]
        known = [tool for tool in all_tools if tool['known']]
        row['_tool_evidence_available'] = bool(known and len(known)==len(all_tools))
        row['tool_call_count'] = len(known)
        row['failure_count'] = sum(tool['failed'] for tool in known)
        times = [tool['result_at'] for tool in known]
        row['_recovery_evidence_available'] = row['_tool_evidence_available'] and (not row['failure_count'] or all(times) and len(set(times))==len(times))
        if row['_recovery_evidence_available']:
            row['recovered_failure_count'] = sum(a['failed'] and not b['failed'] for a,b in zip(known,known[1:],strict=False))
        start,end = event_time(row['started_at']),event_time(row['ended_at'])
        if start and end and start.year>=2000 and end.year>=2000 and end>start:
            row['duration_ms'] = (end-start).total_seconds()*1000
        evidence = quality_from_summary(row)
        if pending[sid]:
            evidence = evidence.model_copy(update={'score':None,'reason':'Quality inputs are pending refresh: '+', '.join(sorted(pending[sid]))})
        result[sid] = evidence
    return result
