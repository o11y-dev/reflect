"""Thin terminal presentation of the shared, read-only comparison resources."""
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from reflect.cli.backend import request
from reflect.cli.common import REFLECT_HOME, echo_json
from reflect.session_comparisons import ComparisonOptions, SessionComparison


def _options(fn):
    for decorator in (
        click.option('--db-path',type=click.Path(path_type=Path),default=REFLECT_HOME/'state'/'reflect.db'),
        click.option('--json','as_json',is_flag=True),
        click.option('--offset',type=click.IntRange(min=0),default=0),
        click.option('--limit',type=click.IntRange(1,100),default=25),
    ):
        fn = decorator(fn)
    return fn


def _filters(fn):
    for name in ('agent','repo','workspace','model','archetype','date-from','date-to'):
        fn = click.option('--'+name,help='Membership filter; dates select session starts in a UTC half-open window.')(fn)
    return fn


@click.group()
def compare():
    """Compare lifetime resources and heuristic quality, with captured context evidence."""


@compare.command('options')
@_options
@_filters
def comparison_options(db_path,as_json,offset,limit,**filters):
    """Discover matched cohorts, context profiles, exclusions and session IDs."""
    params = {key:value for key,value in filters.items() if value is not None}
    payload = request(db_path,'GET','/api/session-comparison-cohorts',params={**params,'offset':offset,'limit':limit})
    if as_json:
        echo_json(payload)
        return
    result = ComparisonOptions.model_validate(payload)
    console = Console()
    console.print(f'Generation {result.generation} · {result.eligible_sessions} eligible closed root sessions')
    for cohort in result.cohorts:
        console.print(f'{cohort.label}\nCohort: {cohort.key}')
        for profile in cohort.profiles:
            console.print(f'  {profile.profile_id} · {profile.member_count} sessions · {profile.label} · capture {profile.coverage_state}')
    if result.excluded_counts:
        console.print('Exclusions: '+', '.join(f'{key}={count}' for key,count in result.excluded_counts.items()))
    console.print(f'Session options {offset}–{offset+len(result.sessions)} of {result.session_count}:')
    for session in result.sessions:
        console.print(f"  {session['id']} · {session['agent']} · {session['started_at']}")
    console.print('Metrics cover session lifetimes. Use compare sessions A B or compare cohorts KEY REFERENCE_PROFILE CANDIDATE_PROFILE.')


def _show(db_path,as_json,body):
    payload = request(db_path,'POST','/api/session-comparisons',body=body)
    if as_json:
        echo_json(payload)
        return
    result = SessionComparison.model_validate(payload)
    console = Console()
    console.print(f'Generation {result.generation} · lifetime metrics · candidate minus reference median')
    console.print(f'Reference: {result.reference.member_count} sessions · Candidate: {result.candidate.member_count} sessions')
    table = Table('Metric','Reference median (n)','Candidate median (n)','Delta','Totals A / B')
    def fmt(value):
        return 'Unavailable' if value is None else f'{value:,.4g}'
    for metric in result.metrics.values():
        table.add_row(f'{metric.label} ({metric.unit})',f'{fmt(metric.reference.median)} ({metric.reference.sample_count})',
            f'{fmt(metric.candidate.median)} ({metric.candidate.sample_count})',fmt(metric.absolute_delta),
            f'{fmt(metric.reference.total)} / {fmt(metric.candidate.total)}')
    console.print(table)
    for side in (result.reference,result.candidate):
        console.print(f'{side.label} evidence page {side.offset} · {len(side.members)}/{side.member_count} members')
        for member in side.members:
            console.print(f'  {member.session_id} · quality {fmt(member.quality.score)} · coverage {member.quality.coverage_pct:.0f}% · context {member.context.profile_id}')
            for event in member.context_events:
                console.print(f"    {event['observed_at']} · {event['state']} {event['kind']} · {event['artifact_id']} · {event['source']}")
            if member.context_event_count>len(member.context_events):
                console.print(f'    {member.context_event_count} context events; use --context-offset to inspect more.')
    for warning in result.warnings:
        console.print(warning)
    console.print('Use --json for quality rule versions/breakdown, coverage receipts and source event IDs.')


@compare.command('sessions')
@click.argument('session_a')
@click.argument('session_b')
@click.option('--context-offset',type=click.IntRange(min=0),default=0)
@_options
def comparison_sessions(session_a,session_b,context_offset,db_path,as_json,offset,limit):
    """Compare two full session IDs, including IDs outside the dashboard page."""
    _show(db_path,as_json,{'mode':'sessions','session_a':session_a,'session_b':session_b,
        'offset':offset,'limit':limit,'context_offset':context_offset})


@compare.command('cohorts')
@click.argument('cohort_key')
@click.argument('reference_profile_id')
@click.argument('candidate_profile_id')
@click.option('--context-offset',type=click.IntRange(min=0),default=0)
@_options
@_filters
def comparison_cohorts(cohort_key,reference_profile_id,candidate_profile_id,context_offset,db_path,as_json,offset,limit,**filters):
    """Compare observed context profiles within one automatically matched cohort."""
    _show(db_path,as_json,{'mode':'cohorts','cohort_key':cohort_key,'reference_profile_id':reference_profile_id,
        'candidate_profile_id':candidate_profile_id,'filters':{key:value for key,value in filters.items() if value is not None},
        'offset':offset,'limit':limit,'context_offset':context_offset})
