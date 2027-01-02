"""Exercise both canonical comparison modes through the installed package."""
import json
import os
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.backend_client import API_VERSION
from reflect.context_evidence import ContextEvidenceStore
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot


@pytest.fixture
def comparison_dashboard(dashboard,tmp_path):
    db = tmp_path/'reflect.db'
    now = '2026-02-01T08:00:00+00:00'
    end = '2026-02-01T08:01:00+00:00'
    with closing(connect_sqlite(db)) as conn:
        conn.execute("INSERT INTO repos(id,full_name,created_at,updated_at) VALUES('compare-repo','Comparison project',?1,?1)",(now,))
        conn.execute("INSERT INTO task_archetypes(id,name,description,created_at,updated_at) VALUES('compare-task','Comparable debugging','Fixture',?1,?1)",(now,))
        for i in range(56):
            sid = f'recent-{i}' if i<55 else 'parent'
            model = 'observed-model' if i<55 else 'pair-model'
            tokens = 100 if i<50 else 80 if i<55 else 0
            profile = 'reference' if i<50 else 'candidate'
            conn.execute("UPDATE sessions SET repo_id='compare-repo',status='completed',ended_at=? WHERE id=?",(end,sid))
            step = sid+':usage'
            conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,status,raw_attrs_json,created_at,updated_at) VALUES(?,?,100,'llm_call',?,'ok','{}',?,?)",(step,sid,now,now,now))
            attrs = {'reflect.usage.grain':'request','reflect.model.provenance':'observed','reflect.cost.source':'fallback',
                'gen_ai.usage.input_tokens':tokens,'gen_ai.usage.output_tokens':10,
                'gen_ai.usage.cache_read.input_tokens':0,'gen_ai.usage.cache_creation.input_tokens':0}
            conn.execute("INSERT INTO llm_calls(id,step_id,session_id,request_model,input_tokens,output_tokens,estimated_cost_usd,raw_attrs_json,created_at,updated_at) VALUES(?,?,?,?,?,10,?,?,?,?)",(step,step,sid,model,tokens,tokens/1000,json.dumps(attrs),now,now))
            conn.execute("INSERT INTO execution_units(id,session_id,source,started_at,ended_at,boundary_json,created_at,updated_at) VALUES(?,?,'native',?,?,?,?,?)",(sid,sid,now,end,json.dumps({'assessment':{'version':3,'boundary':'closed','verification':'unknown'}}),now,now))
            conn.execute("INSERT INTO execution_unit_archetypes(execution_unit_id,task_archetype_id,rule_score,mixed,classified_at,updated_at) VALUES(?,'compare-task',.9,0,?,?)",(sid,now,now))
            ContextEvidenceStore(conn).record(source_event_id=sid,session_id=sid,artifact_id='AGENTS.md',kind='instruction',source='fixture',content_hash=profile,observed_at=now,scope='session')
        rebuild_rollups(conn)
        mark_snapshot(conn,ready=True)
    PublishedSnapshotStore(db,reserve_bytes=0).publish(evidence_revision='comparisons')
    return dashboard,db


def test_installed_session_pair_pagination_refresh_and_url_restore(comparison_dashboard):
    url,db = comparison_dashboard
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('https://**',lambda route:route.abort())
        errors = []
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(f'{url}/?tab=sessions&range=all&cmpA=parent&cmpB=recent-0')
        compare = page.locator('#session-compare')
        compare.locator('summary').first.click()
        expect(page.locator('#cmp-a')).to_have_value('parent')
        expect(page.locator('#cmp-b')).to_have_value('recent-0')
        expect(page.locator('#cmp-result')).to_contain_text('Full lifetime of selected sessions',timeout=30000)
        row = page.locator('#cmp-result tr').filter(has=page.get_by_role('cell',name='Uncached input tokens',exact=True))
        expect(row.locator('td').nth(3)).not_to_contain_text('%')  # No percentage can divide by zero.
        page.locator('#cmp-options-next').click()
        expect(page.locator('#cmp-options-caption')).to_contain_text('Session choices 50')
        expect(page.locator('#cmp-a')).to_have_value('parent')
        expect(page.locator('#cmp-b')).to_have_value('recent-0')
        with closing(connect_sqlite(db)) as conn:
            conn.execute("UPDATE llm_calls SET input_tokens=120,raw_attrs_json=json_set(raw_attrs_json,'$.\"gen_ai.usage.input_tokens\"',120) WHERE session_id='recent-0'")
            conn.commit()
        published = PublishedSnapshotStore(db,reserve_bytes=0).publish(evidence_revision='comparison-refresh')
        page.reload()
        page.locator('#session-compare > summary').click()
        expect(page.locator('#cmp-result')).to_contain_text(published.generation,timeout=30000)
        expect(page.locator('#cmp-a')).to_have_value('parent')
        expect(page.locator('#cmp-b')).to_have_value('recent-0')
        expect(page.locator('#cmp-result')).to_contain_text('120')
        page.evaluate("""() => { const url=new URL(location.href);url.searchParams.set('cmpA','recent-1');history.pushState({},'',url);window.dispatchEvent(new PopStateEvent('popstate')); }""")
        expect(page.locator('#cmp-a')).to_have_value('recent-1')
        page.go_back()
        expect(page.locator('#cmp-a')).to_have_value('parent')
        expect(page.locator('#cmp-result')).to_contain_text(published.generation,timeout=30000)
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(Path(directory)/'session-comparison.png'),full_page=True)
        assert not errors
        browser.close()


def test_installed_matched_cohorts_and_member_evidence(comparison_dashboard):
    url,_ = comparison_dashboard
    with httpx.Client(base_url=url,trust_env=False,headers={"X-Reflect-API-Version": str(API_VERSION)}) as client:
        client.get('/').raise_for_status()
        options = client.get('/api/session-comparison-cohorts').json()
    cohort = next(c for c in options['cohorts'] if c['member_count']==55)
    ref = next(p for p in cohort['profiles'] if p['member_count']==50)
    cand = next(p for p in cohort['profiles'] if p['member_count']==5)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('https://**',lambda route:route.abort())
        reads=[]
        page.on('request',lambda request:reads.append(request.url))
        page.goto(f"{url}/?tab=explore&view=usage&range=all&model=observed-model&cmpCohort={cohort['key']}&cmpRef={ref['profile_id']}&cmpCandidate={cand['profile_id']}")
        page.locator('#usage-diagnostics > summary').click()
        result = page.locator('#cohort-comparison-details')
        expect(result).to_contain_text('Full lifetime of selected sessions',timeout=30000)
        assert any('session-comparison-cohorts?' in request and 'model=observed-model' in request for request in reads)
        expect(result).to_contain_text('Reference · 50 sessions')
        expect(result).to_contain_text('Candidate · 5 sessions')
        expect(result).to_contain_text('n=50')
        expect(result).to_contain_text('causal savings')
        expect(result).to_contain_text('Heuristic keyword grouping')
        expect(result).to_contain_text('Task equivalence is unverified')
        result.get_by_role('button',name='Next members',exact=True).click()
        expect(result).to_contain_text('Members 25–50 of 50 per side')
        member = result.locator('.comparison-evidence').first.locator(':scope > details').first
        member.locator(':scope > summary').click()
        expect(member).to_contain_text('Quality rules')
        expect(member).to_contain_text('Source coverage receipts')
        expect(page.locator('#cohort-reference')).to_have_value(ref['profile_id'])
        expect(page.locator('#cohort-candidate')).to_have_value(cand['profile_id'])
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(Path(directory)/'cohort-comparison.png'),full_page=True)
        browser.close()
