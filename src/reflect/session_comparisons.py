"""Read-only resource/quality comparisons over a single canonical generation.

Context profiles describe observed artifacts, never an absence of hidden guidance.
Date filters select sessions by start; every measurement covers its lifetime.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from statistics import median
from typing import Any, Literal

from pydantic import Field, model_validator

from reflect.context_evidence import ContextEvidenceStore, ContextProfile
from reflect.execution_assessment import ASSESSMENT_VERSION, attrs_dict
from reflect.heuristics import GROUPING_BASIS
from reflect.improvements.measurement_validity import EXECUTION_EVIDENCE_CURRENT_SQL
from reflect.schema.base import ReflectModel
from reflect.session_quality import SessionQualityEvidence, read_session_quality
from reflect.store.sqlite import id_scope
from reflect.store.workspaces import CHILD_SESSION_EVIDENCE_SQL
from reflect.telemetry_facts import event_time
from reflect.usage_facts import UsageCounts
from reflect.views.measurements import build_measurements
from reflect.views.tool_results import read_tool_results


class ComparisonFilters(ReflectModel):
    agent: str | None = None
    repo: str | None = None
    workspace: str | None = None
    model: str | None = None
    archetype: str | None = None
    date_from: str | None = None
    date_to: str | None = None

    @model_validator(mode='after')
    def valid_dates(self):
        start, end = event_time(self.date_from), event_time(self.date_to)
        if (self.date_from and not start or self.date_to and not end or start and end and start >= end):
            raise ValueError('Expected an increasing ISO-8601 UTC half-open membership window')
        return self


class ComparisonRequest(ReflectModel):
    mode: Literal['sessions', 'cohorts']
    session_a: str | None = None
    session_b: str | None = None
    cohort_key: str | None = None
    reference_profile_id: str | None = None
    candidate_profile_id: str | None = None
    filters: ComparisonFilters = Field(default_factory=ComparisonFilters)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=25, ge=1, le=100)
    context_offset: int = Field(default=0, ge=0)

    @model_validator(mode='after')
    def valid_selectors(self):
        if self.mode == 'sessions':
            if not self.session_a or not self.session_b or self.session_a == self.session_b:
                raise ValueError('Select two different full session IDs')
            if self.cohort_key or self.reference_profile_id or self.candidate_profile_id:
                raise ValueError('Session comparisons do not accept cohort selectors')
        elif (not self.cohort_key or not self.reference_profile_id or not self.candidate_profile_id
              or self.reference_profile_id == self.candidate_profile_id or self.session_a or self.session_b):
            raise ValueError('Select a matched cohort and two different context profiles')
        return self


class Distribution(ReflectModel):
    sample_count: int = 0
    missing_count: int = 0
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    total: float | None = None


class MetricComparison(ReflectModel):
    label: str
    unit: str
    direction: Literal['lower', 'higher', 'descriptive']
    reference: Distribution
    candidate: Distribution
    absolute_delta: float | None = None
    percent_delta: float | None = None
    reason: str = ''


class ContextProfileOption(ReflectModel):
    profile_id: str
    label: str
    member_count: int
    exposure: str
    coverage_state: str
    artifacts: list[dict[str, Any]]
    warnings: list[str]


class CohortOption(ReflectModel):
    grouping_basis: dict[str, Any] = Field(default_factory=lambda: dict(GROUPING_BASIS))
    key: str
    label: str
    match: dict[str, str]
    member_count: int
    profiles: list[ContextProfileOption]


class ComparisonOptions(ReflectModel):
    grouping_basis: dict[str, Any] = Field(default_factory=lambda: dict(GROUPING_BASIS))
    generation: str
    scope: dict[str, Any]
    eligible_sessions: int
    excluded_counts: dict[str, int]
    exclusions: list[dict[str, Any]]
    cohorts: list[CohortOption]
    sessions: list[dict[str, Any]]
    session_count: int
    offset: int
    limit: int
    warnings: list[str]


class ComparisonMember(ReflectModel):
    session_id: str
    agent: str
    started_at: str | None
    ended_at: str | None
    parent_session_id: str | None
    is_child_session: bool = False
    quality: SessionQualityEvidence
    context: ContextProfile
    usage: dict[str, Any]
    reliability: dict[str, Any]
    context_events: list[dict[str, Any]]
    context_event_count: int
    context_offset: int


class ComparisonSide(ReflectModel):
    label: str
    member_count: int
    counts: UsageCounts
    profiles: list[ContextProfileOption]
    quality_rule_sets: list[dict[str, Any]]
    members: list[ComparisonMember]
    offset: int
    limit: int


class SessionComparison(ReflectModel):
    grouping_basis: dict[str, Any] | None = None
    generation: str
    mode: str
    scope: dict[str, Any]
    match: dict[str, str] | None = None
    reference: ComparisonSide
    candidate: ComparisonSide
    metrics: dict[str, MetricComparison]
    excluded_counts: dict[str, int]
    warnings: list[str]


# Ratios and scores are not additive; token totals exclude reasoning (an output subset).
_METRICS = {
    'total_tokens': ('Total tokens', 'tokens', 'lower', True),
    'input_tokens': ('Uncached input', 'tokens', 'lower', True),
    'output_tokens': ('Output', 'tokens', 'descriptive', True),
    'cache_read_tokens': ('Cache read', 'tokens', 'descriptive', True),
    'cache_creation_tokens': ('Cache write', 'tokens', 'descriptive', True),
    'known_token_subtotal': ('Known token subtotal', 'tokens', 'descriptive', True),
    'priced_cost_usd': ('Fully priced cost', 'USD', 'lower', True),
    'known_cost_usd': ('Known priced subtotal', 'USD', 'descriptive', True),
    'tokens_per_request': ('Tokens per complete request', 'tokens/request', 'lower', False),
    'cache_read_ratio': ('Cache read / inclusive input', 'ratio', 'descriptive', False),
    'duration_ms': ('Elapsed duration', 'ms', 'lower', True),
    'quality_score': ('Heuristic quality', 'points', 'higher', False),
    'known_tool_results': ('Known terminal tool results', 'results', 'descriptive', True),
    'unknown_tool_results': ('Unknown tool results', 'results', 'descriptive', True),
    'tool_failures': ('Observed tool failures', 'failures', 'lower', True),
    'retry_attempts': ('Matched retry attempts', 'attempts', 'lower', True),
    'recoveries': ('Matched recoveries', 'recoveries', 'descriptive', True),
    'terminal_checks': ('Terminal checks', 'checks', 'descriptive', True),
    'passed_checks': ('Passed checks', 'checks', 'descriptive', True),
    'failed_checks': ('Failed checks', 'checks', 'lower', True),
    'invalidated_checks': ('Invalidated checks', 'checks', 'lower', True),
}
_WARNINGS = [
    'Observational resource and heuristic-quality evidence; differences do not establish causal savings or task correctness.',
    'Captured context is partial. Unknown profiles do not mean unguided; hidden provider instructions are outside capture coverage.',
    'Strict verified task-success comparisons remain separate at /api/guidance-efficiency.',
    'Children are excluded from automatic samples. Lifetime measurements describe each session itself, without adding child sessions.',
]


def _key(value: object) -> str:
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()[:24]


def _rows(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names,row,strict=True)) for row in cursor]


def _scope(filters: ComparisonFilters) -> dict[str, Any]:
    return {'metric_scope':'session_lifetime','date_filter':'session_started_at_utc_half_open',
            'filters':filters.model_dump(exclude_none=True),'delta_basis':'candidate_minus_reference_per_session_median'}


def _distribution(values: list[float | None], additive: bool) -> Distribution:
    data = sorted(v for v in values if v is not None)
    if not data:
        return Distribution(missing_count=len(values))
    def percentile(p):
        index = (len(data)-1)*p
        low = int(index)
        return data[low]+(data[min(low+1,len(data)-1)]-data[low])*(index-low)
    return Distribution(sample_count=len(data),missing_count=len(values)-len(data),median=median(data),
        p25=percentile(.25),p75=percentile(.75),minimum=data[0],maximum=data[-1],total=sum(data) if additive else None)


class SessionComparisonService:
    def __init__(self, conn: sqlite3.Connection, *, generation: str = 'unpublished'):
        self.conn = conn
        self.generation = generation
        self.context = ContextEvidenceStore(conn)

    def _sessions(self, filters: ComparisonFilters, ids: set[str] | None = None):
        clauses, params = [], []
        for key, column in (('agent','a.name'),('repo','s.repo_id'),('workspace','s.workspace_id')):
            if value := getattr(filters,key):
                if key == 'agent':
                    names = sorted({part.strip() for part in value.split(',') if part.strip()})
                    clauses.append(f"{column} IN ({','.join('?' for _ in names)})")
                    params.extend(names)
                else:
                    clauses.append(f'{column}=?')
                    params.append(value)
        for value, op in ((filters.date_from, '>='),(filters.date_to, '<')):
            if value:
                clauses.append(f'julianday(s.started_at){op}julianday(?)')
                params.append(value)
        if filters.model:
            clauses.append("""EXISTS(SELECT 1 FROM llm_calls lc WHERE lc.session_id=s.id
                AND COALESCE(NULLIF(lc.response_model,''),lc.request_model)=?
                AND COALESCE(json_extract(lc.raw_attrs_json,'$."reflect.model.provenance"'),'observed') NOT IN ('inferred','config_default')
                AND COALESCE(json_extract(lc.raw_attrs_json,'$."gen_ai.request.model_source"'),'')!='codex_config_default')""")
            params.append(filters.model)
        if filters.archetype:
            clauses.append("""EXISTS(SELECT 1 FROM execution_units eu JOIN execution_unit_archetypes ea
                ON ea.execution_unit_id=eu.id WHERE eu.session_id=s.id AND eu.eligible=1 AND ea.task_archetype_id=?)""")
            params.append(filters.archetype)
        if ids is not None:
            clauses.append('s.id IN ('+','.join('?' for _ in ids)+')' if ids else '0=1')
            params.extend(sorted(ids))
        return _rows(self.conn,f"""SELECT s.id,s.parent_session_id,({CHILD_SESSION_EVIDENCE_SQL}) has_child_lineage,s.repo_id,s.workspace_id,s.started_at,s.ended_at,s.status,
            COALESCE(a.name,'unknown') agent,COALESCE(r.full_name,'') repo,COALESCE(w.root_path,'') workspace
            FROM sessions s LEFT JOIN agents a ON a.id=s.agent_id LEFT JOIN repos r ON r.id=s.repo_id
            LEFT JOIN workspaces w ON w.id=s.workspace_id WHERE {' AND '.join(clauses) or '1=1'}
            ORDER BY s.started_at DESC,s.id""",params)

    def _units(self, ids: set[str]):
        if not ids:
            return {}
        result = defaultdict(list)
        scope,params = id_scope('eu.session_id',ids)
        for row in _rows(self.conn,f"""SELECT eu.id,eu.session_id,eu.started_at,eu.ended_at,eu.status,eu.boundary_json,ea.task_archetype_id,
            ea.rule_score,ea.mixed,json_extract(ea.features_json,'$.matched_terms') matched_terms_json,
            ta.name archetype,({EXECUTION_EVIDENCE_CURRENT_SQL}) evidence_current FROM execution_units eu
            LEFT JOIN execution_unit_archetypes ea ON ea.execution_unit_id=eu.id
            LEFT JOIN task_archetypes ta ON ta.id=ea.task_archetype_id
            WHERE eu.eligible=1 AND {scope}""",params):
            row['assessment'] = attrs_dict(attrs_dict(row.pop('boundary_json')).get('assessment'))
            row['matched_terms'] = json.loads(row.pop('matched_terms_json') or '[]')
            result[row['session_id']].append(row)
        return result

    def _population(self, filters: ComparisonFilters):
        sessions = self._sessions(filters)
        ids = {s['id'] for s in sessions}
        usage = build_measurements(self.conn,session_ids=ids,usage_only=True)
        units = self._units(ids)
        profiles = self.context.profiles(ids)
        groups, excluded = {}, []
        for session in sessions:
            sid = session['id']
            observations = usage.sessions[sid]
            owned = units.get(sid,[])
            models = observations['observed_models']
            archetypes = {u['task_archetype_id'] for u in owned}
            reason = (
                'child_session' if session['has_child_lineage'] else
                'unknown_repository_or_workspace' if not session['repo_id'] and not session['workspace'] else
                'unknown_agent' if session['agent'] == 'unknown' else
                'evidence_pending' if any(not u['evidence_current'] for u in owned) else
                'assessment_unavailable' if owned and any(u['assessment'].get('version')!=ASSESSMENT_VERSION for u in owned) else
                'open_or_ambiguous' if session['status'] in {'active','running','started','pending','in_progress'} or not session['ended_at'] or not owned or any(u['assessment'].get('boundary')!='closed' or not event_time(u['ended_at']) or not event_time(u['started_at']) or event_time(u['ended_at'])<event_time(u['started_at']) or u['status'] in {'running','started','pending','in_progress'} for u in owned) else
                'unknown_model' if not models or observations['unknown_model_usage'] else
                'mixed_model' if len(models)!=1 else
                'mixed_or_uncertain_task' if len(archetypes)!=1 or None in archetypes or any(u['mixed'] or (u['rule_score'] or 0)<.65 for u in owned) else None
            )
            if reason:
                excluded.append({'session_id':sid,'reason':reason})
                continue
            match = {'repository_or_workspace':('repo:'+session['repo_id']) if session['repo_id'] else 'workspace:'+session['workspace_id'],
                     'agent':session['agent'],'model':models[0],'task_archetype_id':next(iter(archetypes))}
            key = 'cohort_'+_key(match)
            group = groups.setdefault(key,{'match':match,'label':f"{session['repo'] or session['workspace']} · {session['agent']} · {models[0]} · Heuristic: {owned[0]['archetype']}",'ids':[]})
            group['ids'].append(sid)
            group.setdefault('matched_terms', set()).update(term for unit in owned for term in unit['matched_terms'])
        return sessions,usage,units,profiles,groups,excluded

    @staticmethod
    def _profile_options(ids, profiles):
        groups = defaultdict(list)
        for sid in ids:
            groups[profiles[sid].profile_id].append(profiles[sid])
        result = []
        for profile_id, members in sorted(groups.items()):
            profile = members[0]
            kinds = profile.artifact_counts
            label = ', '.join(f'{n} {kind}' for kind,n in sorted(kinds.items())) or 'Unknown captured context'
            result.append(ContextProfileOption(profile_id=profile_id,label=f'{label} · {profile_id[-8:]}',member_count=len(members),
                exposure=profile.exposure,coverage_state=profile.coverage_state,artifacts=profile.artifacts[:50],
                warnings=sorted({w for p in members for w in p.warnings})))
        return result

    def options(self, filters: ComparisonFilters | None = None, *, offset: int = 0, limit: int = 50) -> ComparisonOptions:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError('Expected offset >= 0 and limit in 1..100')
        filters = filters or ComparisonFilters()
        sessions,usage,units,profiles,groups,excluded = self._population(filters)
        cohorts = [CohortOption(key=key,label=g['label'],match=g['match'],member_count=len(g['ids']),
            profiles=self._profile_options(g['ids'],profiles),
            grouping_basis={**GROUPING_BASIS,'matched_terms':sorted(g['matched_terms'])}) for key,g in sorted(groups.items())]
        return ComparisonOptions(generation=self.generation,scope=_scope(filters),eligible_sessions=sum(len(g['ids']) for g in groups.values()),
            excluded_counts=dict(Counter(row['reason'] for row in excluded)),exclusions=excluded[offset:offset+limit],cohorts=cohorts,
            sessions=sessions[offset:offset+limit],session_count=len(sessions),offset=offset,limit=limit,warnings=_WARNINGS)

    def _reliability(self, ids, units, tools):
        result = {sid:{'known_tool_results':0,'unknown_tool_results':0,'tool_failures':0,
            'retry_attempts':0,'recoveries':0,'retry_supported_results':0,'retry_unattributed_results':0,
            'terminal_checks':None,'passed_checks':None,'failed_checks':None,'invalidated_checks':None,
            'retry_coverage':'unknown'} for sid in ids}
        previous = {}
        times = defaultdict(list)
        current_units = {u['id'] for owned in units.values() for u in owned
            if u['evidence_current'] and u['assessment'].get('version')==ASSESSMENT_VERSION}
        for tool in tools:
            info = result[tool['session_id']]
            info['known_tool_results' if tool['known'] else 'unknown_tool_results'] += 1
            if not tool['known']:
                continue
            failed = tool['failed']
            info['tool_failures'] += int(failed)
            supported = bool(tool['input_hash'] and tool['execution_unit_id'] in current_units and tool['result_at'])
            info['retry_supported_results' if supported else 'retry_unattributed_results'] += 1
            if not supported:
                continue
            times[tool['session_id']].append(tool['result_at'])
            identity = (tool['session_id'],tool['execution_unit_id'],tool['tool_name'],tool['input_hash'])
            prior = previous.get(identity)
            if prior and prior[0] and event_time(prior[1])<event_time(tool['result_at']):
                info['retry_attempts'] += 1
                info['recoveries'] += int(not failed)
            previous[identity] = failed,tool['result_at']
        for sid in ids:
            info = result[sid]
            if (info['known_tool_results'] and not info['unknown_tool_results'] and not info['retry_unattributed_results']
                    and len(set(times[sid]))==len(times[sid])):
                info['retry_coverage'] = 'complete'
            elif info['retry_supported_results']:
                info['retry_coverage'] = 'partial'
            checks = {}
            for unit in units.get(sid,[]):
                if unit['id'] not in current_units:
                    continue
                for check in unit['assessment'].get('checks') or []:
                    if isinstance(check,dict):
                        checks[check.get('invocation_id') or check.get('step_id')] = check
            if checks:
                info.update(terminal_checks=sum(c.get('exit_code') is not None for c in checks.values()),
                    passed_checks=sum(c.get('exit_code')==0 and not c.get('invalidated') for c in checks.values()),
                    failed_checks=sum(c.get('exit_code') not in (None,0) and not c.get('invalidated') for c in checks.values()),
                    invalidated_checks=sum(bool(c.get('invalidated')) for c in checks.values()))
        return result

    @staticmethod
    def _values(session, usage, quality, reliability):
        observed = usage['observed_usage']
        complete = bool(observed and not usage['estimated_usage'])
        values = {k:float(usage[k]) if complete and usage['token_bucket_records'][k]==observed else None
                  for k in ('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens')}
        values['total_tokens'] = sum(values.values()) if all(v is not None for v in values.values()) else None
        values['known_token_subtotal'] = sum(usage[k] for k in ('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens')) if observed else None
        values['priced_cost_usd'] = usage['known_cost_usd'] if usage['cost_status']=='complete' and not usage['estimated_usage'] and not set(usage.get('pending_phases',[])) & {'canonical','cost'} else None
        values['known_cost_usd'] = usage['known_cost_usd'] if usage['cost_status']!='unavailable' else None
        requests = usage['usage_counts']['request_usage_observations']
        values['tokens_per_request'] = usage['request_tokens']/requests if requests and usage['complete_request_usage']==requests else None
        inclusive = [values[k] for k in ('input_tokens','cache_read_tokens','cache_creation_tokens')]
        values['cache_read_ratio'] = values['cache_read_tokens']/sum(inclusive) if all(v is not None for v in inclusive) and sum(inclusive)>0 else None
        start,end = event_time(session['started_at']),event_time(session['ended_at'])
        values['duration_ms'] = (end-start).total_seconds()*1000 if start and end and start.year>=2000 and end.year>=2000 and end>=start else None
        values['quality_score'] = quality.score
        for key in ('known_tool_results','unknown_tool_results','tool_failures','retry_attempts','recoveries','terminal_checks','passed_checks','failed_checks','invalidated_checks'):
            values[key] = reliability[key]
        if reliability['unknown_tool_results'] or not reliability['known_tool_results']:
            values['tool_failures'] = None
        if reliability['retry_coverage']!='complete':
            values['retry_attempts'] = values['recoveries'] = None
        return values

    def compare(self, request: ComparisonRequest) -> SessionComparison:
        excluded,match = [],None
        if request.mode == 'cohorts':
            sessions,usage,units,profiles,groups,excluded = self._population(request.filters)
            group = groups.get(request.cohort_key)
            if group is None:
                raise KeyError('Matched cohort no longer exists in this generation; rediscover options')
            match = group['match']
            ref = [sid for sid in group['ids'] if profiles[sid].profile_id==request.reference_profile_id]
            cand = [sid for sid in group['ids'] if profiles[sid].profile_id==request.candidate_profile_id]
            if not ref or not cand:
                raise KeyError('Context profile no longer exists in this cohort; rediscover options')
        else:
            # Explicit IDs are independent of the current dashboard page/filters.
            sessions = self._sessions(ComparisonFilters(),{request.session_a,request.session_b})
            ids = {s['id'] for s in sessions}
            if ids != {request.session_a,request.session_b}:
                raise KeyError('Session not found in this generation')
            ref,cand = [request.session_a],[request.session_b]
            usage = build_measurements(self.conn,session_ids=ids,usage_only=True)
            units,profiles = self._units(ids),self.context.profiles(ids)
        ids = set(ref+cand)
        if request.context_offset:
            profiles.update(self.context.profiles(set(ref[request.offset:request.offset+request.limit]+cand[request.offset:request.offset+request.limit]),coverage_offset=request.context_offset))
        tools = read_tool_results(self.conn,ids)
        quality = read_session_quality(self.conn,ids,measurements=usage,tool_results=tools)
        reliability = self._reliability(ids,units,tools)
        for sid in ids:
            usage.sessions[sid]['pending_phases'] = [row[0] for row in self.conn.execute('SELECT phase FROM pending_refresh WHERE session_id=? ORDER BY phase',(sid,))]
        session_map = {s['id']:s for s in sessions}
        values = {sid:self._values(session_map[sid],usage.sessions[sid],quality[sid],reliability[sid]) for sid in ids}
        def quality_key(sid):
            q = quality[sid]
            return q.rules_fingerprint,tuple(q.available_dimensions)
        def side(label, members):
            counts = UsageCounts(**{key:sum(usage.sessions[sid]['usage_counts'][key] for sid in members) for key in UsageCounts.model_fields})
            detail = []
            for sid in members[request.offset:request.offset+request.limit]:
                events = _rows(self.conn,'SELECT id,artifact_id,kind,state,scope,source,source_key,source_event_id,observed_at,content_hash,step_id,task_run_id,legacy_coalesced,time_provenance,version_hash,capture_state FROM context_exposures WHERE session_id=? ORDER BY observed_at,id LIMIT 50 OFFSET ?',(sid,request.context_offset))
                profile = profiles[sid].model_copy(update={'artifacts':profiles[sid].artifacts[:50],'coverage':profiles[sid].coverage[:50]})
                s = session_map[sid]
                detail.append(ComparisonMember(session_id=sid,agent=s['agent'],started_at=s['started_at'],ended_at=s['ended_at'],parent_session_id=s['parent_session_id'],is_child_session=bool(s['has_child_lineage']),
                    quality=quality[sid],context=profile,usage=usage.sessions[sid],reliability=reliability[sid],context_events=events,
                    context_event_count=self.conn.execute('SELECT COUNT(*) FROM context_exposures WHERE session_id=?',(sid,)).fetchone()[0],context_offset=request.context_offset))
            rule_sets = Counter(quality_key(sid) for sid in members)
            return ComparisonSide(label=label,member_count=len(members),counts=counts,profiles=self._profile_options(members,profiles),
                quality_rule_sets=[{'rules_fingerprint':fingerprint,'available_dimensions':list(dimensions),'member_count':n}
                    for (fingerprint,dimensions),n in sorted(rule_sets.items())],members=detail,offset=request.offset,limit=request.limit)
        reference,candidate = side('Reference',ref),side('Candidate',cand)
        metrics = {}
        for key,(label,unit,direction,additive) in _METRICS.items():
            a,b = (_distribution([values[sid][key] for sid in members],additive) for members in (ref,cand))
            reason = ''
            if not a.sample_count or not b.sample_count or a.missing_count or b.missing_count:
                reason = 'Incomplete or unavailable evidence; distributions show eligible samples only.'
            if key == 'quality_score' and ({quality_key(sid) for sid in ref}!={quality_key(sid) for sid in cand} or len({quality_key(sid) for sid in ids})!=1):
                reason = 'Quality rule versions or available dimensions differ.'
            if key in {'known_token_subtotal','known_cost_usd'}:
                reason = 'Subtotal only; use the complete-coverage metric for supported differences.'
            delta = b.median-a.median if not reason else None
            metrics[key] = MetricComparison(label=label,unit=unit,direction=direction,reference=a,candidate=b,absolute_delta=delta,
                percent_delta=100*delta/a.median if delta is not None and a.median else None,reason=reason)
        warnings = list(_WARNINGS)
        if request.mode=='sessions' and any(session_map[sid]['has_child_lineage'] for sid in ids):
            warnings.append('Selected child sessions have shared ancestry; they are not independent automatic samples.')
        if request.mode=='sessions':
            warnings.append('Explicit sessions are user-selected and are not guaranteed to match repository, model, task, or context coverage.')
        return SessionComparison(generation=self.generation,mode=request.mode,scope=_scope(request.filters),match=match,
            grouping_basis={**GROUPING_BASIS,'matched_terms':sorted(group['matched_terms'])} if request.mode=='cohorts' else None,
            reference=reference,candidate=candidate,metrics=metrics,excluded_counts=dict(Counter(row['reason'] for row in excluded)),warnings=warnings)
