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
    inputs = {
        'completion': any(row.get(key) for key in ('status', 'has_stop', 'has_subagent_stop')),
        'efficiency': any(key in row for key in ('input_tokens', 'output_tokens', 'total_tokens', 'token_provenance')),
        'tool_reliability': any(key in row for key in ('tool_call_count', 'tool_calls', 'failure_count', 'failures')),
        'duration_health': 'duration_ms' in row,
        'error_recovery': any(key in row for key in ('failure_count', 'failures', 'recovered_failure_count')),
    }
    for item in breakdown:
        if item['id'] in inputs and not inputs[item['id']]:
            item['available'] = False
    versions = {str(rule['id']): int(rule['version']) for rule in scorer.rules_payload()}
    fingerprint = hashlib.sha256(json.dumps(scorer.rules_payload(), sort_keys=True).encode()).hexdigest()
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
    conn: sqlite3.Connection, session_ids: set[str] | None = None, *, measurements=None,
) -> dict[str, SessionQualityEvidence]:
    """Read bounded canonical session inputs, independently of presentation cards."""
    from reflect.views.measurements import build_measurements

    if session_ids == set():
        return {}
    clause = '1=1' if session_ids is None else f"s.id IN ({','.join('?' for _ in session_ids)})"
    params = sorted(session_ids) if session_ids is not None else []
    cursor = conn.execute(f"""SELECT s.id,s.status,s.started_at,s.ended_at,s.token_provenance,
        s.failure_count,s.recovered_failure_count,
        COALESCE(sr.tool_call_count, (SELECT COUNT(*) FROM tool_calls tc WHERE tc.session_id=s.id)) AS tool_call_count,
        COALESCE(sr.duration_ms, MAX(0, (julianday(s.ended_at)-julianday(s.started_at))*86400000)) AS duration_ms
        FROM sessions s LEFT JOIN session_rollups sr ON sr.session_id=s.id WHERE {clause}""", params)
    names = [column[0] for column in cursor.description]
    rows: list[dict[str, Any]] = [dict(zip(names, row, strict=True)) for row in cursor]
    measurement = measurements or build_measurements(conn, session_ids={row['id'] for row in rows}, usage_only=True)
    result = {}
    for row in rows:
        usage = measurement.sessions.get(row['id'], {})
        for key in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_creation_tokens'):
            if usage.get('observed_usage'):
                row[key] = usage[key]
        result[row['id']] = quality_from_summary(row)
    return result
