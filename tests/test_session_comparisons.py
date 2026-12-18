"""Comparisons measure canonical lifetimes, with explicit support and matching."""
import json

import pytest

from reflect.context_evidence import ContextEvidenceStore
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite

NOW = '2026-12-08T10:00:00Z'
END = '2026-12-08T10:01:00Z'


@pytest.fixture
def conn(tmp_path):
    db = connect_sqlite(tmp_path / 'compare.db')
    migrate(db)
    db.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES('a','codex',?1,?1)",(NOW,))
    db.execute("INSERT INTO repos(id,full_name,created_at,updated_at) VALUES('r','reflect',?1,?1)",(NOW,))
    db.execute("INSERT INTO task_archetypes(id,name,description,created_at,updated_at) VALUES('task','Debug','Debug',?1,?1)",(NOW,))
    yield db
    db.close()


def session(db, ident, tokens=100, *, profile='one', model='model', parent=None, closed=True, complete=True, grain='request'):
    db.execute("INSERT INTO sessions(id,agent_id,repo_id,parent_session_id,status,started_at,ended_at,created_at,updated_at) VALUES(?,'a','r',?,'completed',?,?,?,?)",(ident,parent,NOW,END,NOW,NOW))
    db.execute("INSERT INTO steps(id,session_id,seq,type,started_at,status,raw_attrs_json,created_at,updated_at) VALUES(?,?,1,'llm_call',?,'ok','{}',?,?)",(ident,ident,NOW,NOW,NOW))
    attrs = {'reflect.usage.grain':grain,'gen_ai.usage.input_tokens':tokens,'gen_ai.usage.output_tokens':10,
             'reflect.cost.source':'test_price','reflect.model.provenance':'observed'}
    if complete:
        attrs.update({'gen_ai.usage.cache_read.input_tokens':0,'gen_ai.usage.cache_creation.input_tokens':0})
    db.execute("INSERT INTO llm_calls(id,step_id,session_id,request_model,input_tokens,output_tokens,estimated_cost_usd,raw_attrs_json,created_at,updated_at) VALUES(?,?,?,?,?,10,?,?,?,?)",(ident,ident,ident,model,tokens,tokens/1000,json.dumps(attrs),NOW,NOW))
    assessment = {'assessment':{'version':3,'boundary':'closed' if closed else 'open_or_ambiguous','verification':'unknown'}}
    db.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,boundary_json,created_at,updated_at) VALUES(?,?,'native',?,?,?,?,?)",(ident,ident,NOW,END,json.dumps(assessment),NOW,NOW))
    db.execute("INSERT INTO execution_unit_archetypes(execution_unit_id,task_archetype_id,rule_score,mixed,classified_at,updated_at) VALUES(?,'task',0.9,0,?,?)",(ident,NOW,NOW))
    if profile:
        ContextEvidenceStore(db).record(source_event_id=ident,session_id=ident,source='native',artifact_id='instructions',kind='instruction',observed_at=NOW,content_hash=profile,scope='session')


def test_explicit_sessions_keep_zero_missing_and_supported_deltas(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a',0)
    session(conn,'b',200)
    result = SessionComparisonService(conn,generation='pinned').compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    assert result.generation == 'pinned'
    metric = result.metrics['total_tokens']
    assert metric.reference.median == 10
    assert metric.candidate.median == 210
    assert metric.absolute_delta == 200
    assert result.metrics['input_tokens'].percent_delta is None
    assert result.metrics['priced_cost_usd'].absolute_delta == pytest.approx(.2)
    assert result.reference.counts.request_usage_observations == 1
    assert result.reference.members[0].quality.rules_fingerprint
    assert result.scope['metric_scope'] == 'session_lifetime'


def test_incomplete_buckets_suppress_total_cost_and_token_deltas(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a')
    session(conn,'b',complete=False)
    result = SessionComparisonService(conn).compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    for key in ('total_tokens','priced_cost_usd'):
        assert result.metrics[key].absolute_delta is None
        assert result.metrics[key].reason
    assert result.metrics['output_tokens'].absolute_delta == 0
    assert result.metrics['known_token_subtotal'].candidate.total == 110


def test_aggregate_usage_never_divides_session_tokens_by_request_count(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a',grain='session')
    session(conn,'b')
    result = SessionComparisonService(conn).compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    assert result.reference.counts.aggregate_usage_observations == 1
    assert result.metrics['tokens_per_request'].reference.median is None
    assert result.metrics['tokens_per_request'].absolute_delta is None


def test_cohorts_use_all_history_and_per_session_distributions(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    for i in range(105):
        session(conn,f'base-{i}',100,profile='base')
    for i in range(3):
        session(conn,f'candidate-{i}',80,profile='candidate')
    service = SessionComparisonService(conn)
    options = service.options(limit=2)
    cohort = options.cohorts[0]
    assert cohort.member_count == 108
    profiles = {p.profile_id:p for p in cohort.profiles}
    ref = next(p for p in profiles.values() if p.member_count==105)
    cand = next(p for p in profiles.values() if p.member_count==3)
    result = service.compare(ComparisonRequest(mode='cohorts',cohort_key=cohort.key,reference_profile_id=ref.profile_id,candidate_profile_id=cand.profile_id,offset=100,limit=2))
    assert result.reference.member_count == 105
    assert len(result.reference.members) == 2
    assert result.metrics['total_tokens'].reference.sample_count == 105
    assert result.metrics['total_tokens'].absolute_delta == -20
    assert result.metrics['total_tokens'].reference.total == 105*110
    assert result.metrics['total_tokens'].candidate.total == 3*90


def test_cohort_exclusions_and_unknown_context_are_explicit(conn):
    from reflect.session_comparisons import SessionComparisonService

    session(conn,'root',profile=None)
    session(conn,'child',parent='root')
    session(conn,'open',closed=False)
    session(conn,'unknown-model',model=None)
    session(conn,'mixed-task')
    conn.execute("UPDATE execution_unit_archetypes SET mixed=1 WHERE execution_unit_id='mixed-task'")
    options = SessionComparisonService(conn).options()
    assert options.eligible_sessions == 1
    assert options.excluded_counts == {'child_session':1,'open_or_ambiguous':1,'unknown_model':1,'mixed_or_uncertain_task':1}
    profile = options.cohorts[0].profiles[0]
    assert profile.exposure == 'unknown'
    assert 'unguided' not in profile.label.lower()


def test_membership_dates_select_lifetime_not_windowed_usage(conn):
    from reflect.session_comparisons import ComparisonFilters, SessionComparisonService

    session(conn,'a')
    options = SessionComparisonService(conn).options(ComparisonFilters(date_from='2026-12-08',date_to='2026-12-09'))
    assert options.eligible_sessions == 1
    assert options.scope['date_filter'] == 'session_started_at_utc_half_open'
    assert SessionComparisonService(conn).options(ComparisonFilters(date_from='2026-12-09')).eligible_sessions == 0


def test_same_ids_and_empty_cohorts_are_rejected(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    with pytest.raises(ValueError):
        ComparisonRequest(mode='sessions',session_a='same',session_b='same')
    with pytest.raises(KeyError):
        SessionComparisonService(conn).compare(ComparisonRequest(mode='cohorts',cohort_key='missing',reference_profile_id='a',candidate_profile_id='b'))


def test_comparison_scopes_json_reads_before_large_history_joins(conn,monkeypatch):
    from reflect.session_comparisons import ComparisonFilters, SessionComparisonService

    session(conn,'included')
    session(conn,'outside')
    conn.execute("INSERT INTO repos(id,full_name,created_at,updated_at) VALUES('other','Other',?1,?1)",(NOW,))
    conn.execute("UPDATE sessions SET repo_id='other' WHERE id='outside'")
    conn.execute("UPDATE llm_calls SET raw_attrs_json=json_set(raw_attrs_json,'$.\"gen_ai.request.id\"','outside-record') WHERE session_id='outside'")
    from reflect.views import measurements
    original = measurements._attrs
    def bounded(value,keys=()):
        assert 'outside-record' not in value
        return original(value,keys)
    monkeypatch.setattr(measurements,'_attrs',bounded)
    # An unscoped JSON scan would fail before it reached the selected population.
    options = SessionComparisonService(conn).options(ComparisonFilters(repo='r'))
    assert options.eligible_sessions == 1
    assert options.cohorts[0].member_count == 1


def test_mixed_models_and_different_quality_dimensions_cannot_create_false_match(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a')
    session(conn,'b',model='other')
    conn.execute("UPDATE sessions SET started_at='unknown',ended_at=NULL WHERE id='b'")
    result = SessionComparisonService(conn).compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    assert result.metrics['quality_score'].absolute_delta is None
    assert 'dimensions' in result.metrics['quality_score'].reason


def test_comparison_member_pages_and_context_evidence_pages_do_not_change_metrics(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a')
    session(conn,'b')
    store = ContextEvidenceStore(conn)
    for i in range(75):
        store.record(session_id='a',source_event_id=f'repeat-{i}',source='native',artifact_id='extra',kind='skill',content_hash='v1',observed_at=NOW)
    service = SessionComparisonService(conn)
    first = service.compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    second = service.compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b',context_offset=50))
    assert first.metrics == second.metrics
    assert len(first.reference.members[0].context_events)==50
    assert len(second.reference.members[0].context_events)==26
    assert first.reference.members[0].context_event_count == 76


def test_model_bearing_activity_without_usage_excludes_mixed_model_session(conn):
    from reflect.session_comparisons import SessionComparisonService

    session(conn,'mixed')
    conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES('response','mixed',2,'conversation_event',?1,?1,?1)",(NOW,))
    conn.execute("INSERT INTO llm_calls(id,step_id,session_id,response_model,created_at,updated_at) VALUES('response','response','mixed','other',?1,?1)",(NOW,))
    options = SessionComparisonService(conn).options()
    assert options.eligible_sessions == 0
    assert options.excluded_counts == {'mixed_model':1}


def test_model_and_archetype_filters_apply_to_choices_and_exclusion_counts(conn):
    from reflect.session_comparisons import ComparisonFilters, SessionComparisonService

    session(conn,'matching')
    session(conn,'other',model='other')
    session(conn,'missing',model=None)
    options = SessionComparisonService(conn).options(ComparisonFilters(model='model',archetype='task'))
    assert [s['id'] for s in options.sessions] == ['matching']
    assert options.session_count == options.eligible_sessions == 1
    assert options.excluded_counts == {}


def test_pending_and_old_execution_assessments_are_not_automatic_samples(conn):
    from reflect.session_comparisons import SessionComparisonService
    from reflect.store.pending_refresh import PendingRefreshState

    session(conn,'pending')
    session(conn,'old')
    PendingRefreshState(conn).mark({'pending'},phases=('improvements',))
    conn.execute("UPDATE execution_units SET boundary_json=json_set(boundary_json,'$.assessment.version',1) WHERE id='old'")
    options = SessionComparisonService(conn).options()
    assert options.eligible_sessions == 0
    assert options.excluded_counts == {'evidence_pending':1,'assessment_unavailable':1}


def test_large_history_does_not_use_a_sql_variable_for_every_member(conn):
    import sqlite3

    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    for i in range(80):
        session(conn,f'large-{i}',profile='reference' if i<40 else 'candidate')
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER,64)
    service = SessionComparisonService(conn)
    options = service.options(limit=1)
    assert options.eligible_sessions==80
    cohort = options.cohorts[0]
    result = service.compare(ComparisonRequest(mode='cohorts',cohort_key=cohort.key,
        reference_profile_id=cohort.profiles[0].profile_id,candidate_profile_id=cohort.profiles[1].profile_id,limit=1))
    assert result.reference.member_count==result.candidate.member_count==40
    assert len(result.reference.members)==1


def test_epoch_placeholder_cannot_supply_elapsed_duration(conn):
    from reflect.session_comparisons import ComparisonRequest, SessionComparisonService

    session(conn,'a')
    session(conn,'b')
    conn.execute("UPDATE sessions SET started_at='1970-01-01T00:00:00Z' WHERE id='a'")
    result = SessionComparisonService(conn).compare(ComparisonRequest(mode='sessions',session_a='a',session_b='b'))
    assert result.metrics['duration_ms'].reference.median is None
    assert result.metrics['duration_ms'].absolute_delta is None


def test_child_with_uncaptured_parent_is_not_an_independent_root_sample(conn):
    from reflect.session_comparisons import SessionComparisonService

    session(conn,'unresolved-child')
    conn.execute("UPDATE steps SET origin_kind='native_session',raw_attrs_json=json_set(raw_attrs_json,'$.\"source.subagent.thread_spawn.parent_thread_id\"','uncaptured-parent') WHERE id='unresolved-child'")
    options = SessionComparisonService(conn).options()
    assert options.eligible_sessions==0
    assert options.excluded_counts=={'child_session':1}
