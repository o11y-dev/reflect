"""Verify evidence distinctions in the installed dashboard and its API."""
import json
import os
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.backend_client import API_VERSION
from reflect.store.cursor_usage import apply_cursor_transcript_usage_estimates
from reflect.store.invocations import refresh_invocations
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def test_untimed_file_activity_keeps_reads_and_failures_separate(dashboard, tmp_path):
    db = tmp_path / 'reflect.db'
    with closing(connect_sqlite(db)) as conn:
        conn.execute("UPDATE tool_calls SET input_preview_redacted=?,output_preview_redacted=? WHERE id='parallel-checks'",
                     ('text(await Promise.all([tools.Write({path:"wrapped-good.py"}),tools.Edit({path:"wrapped-failed.py"}),tools.Edit({path:"wrapped-pending.py"})]));',
                      json.dumps([{'isError':False},{'isError':True},{}])))
        for index, (name, path, status) in enumerate([
            ('Read', 'README.md', 'ok'), ('Edit', 'failed.py', 'error'), ('Write', 'created.py', 'ok'),
        ]):
            key = f'file-{index}'
            attrs = json.dumps({'gen_ai.client.file_path': path, 'reflect.tool.terminal': True,
                                'reflect.time.provenance':'synthetic'})
            conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) "
                         "VALUES(?,'parent',?,'tool_call','2026-02-01T08:00:00Z',?,'now','now')", (key, index + 2, attrs))
            conn.execute("INSERT INTO tool_calls(id,step_id,session_id,tool_name,status,raw_attrs_json,created_at,updated_at) "
                         "VALUES(?,?,'parent',?,?,?,'now','now')", (key,key,name,status,attrs))
        refresh_invocations(conn,{'parent'})
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='file-evidence')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':1440,'height':1000})
        page.route('https://**', lambda route: route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(f'{dashboard}/?tab=sessions&range=all&session=parent')
        expect(page.locator('#sb-detail')).to_contain_text('Sequence · timing unavailable', timeout=30000)
        expect(page.locator('#sb-detail').get_by_title('Time unavailable',exact=True).first).to_be_visible()
        directory = os.environ.get('REFLECT_E2E_ARTIFACTS')
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(directory) / 'sequence-desktop.png'), full_page=True)
        page.locator('#sb-detail [data-tab="changes"]').click()
        confirmed = page.locator('#sb-detail .tool-inventory-section').filter(has=page.get_by_role('heading',name='Confirmed changes',exact=True))
        expect(confirmed).to_contain_text('created.py')
        expect(confirmed).not_to_contain_text('README.md')
        expect(confirmed).not_to_contain_text('failed.py')
        expect(confirmed).to_contain_text('wrapped-good.py')
        expect(confirmed).not_to_contain_text('wrapped-pending.py')
        activity = page.locator('#sb-detail .tool-inventory-section').filter(has=page.get_by_role('heading',name='Captured file activity',exact=True))
        expect(activity).to_contain_text('README.md')
        expect(activity.locator('tr').filter(has=page.get_by_text('failed.py',exact=True))).to_contain_text('failed')
        expect(activity.locator('tr').filter(has_text='wrapped-pending.py')).to_contain_text('attempted')
        for width,height,label in [(1440,1000,'desktop'),(390,844,'mobile')]:
            page.set_viewport_size({'width':width,'height':height})
            if directory:
                page.screenshot(path=str(Path(directory) / f'file-activity-{label}.png'), full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            for point in page.locator('#sb-detail .session-timeline-span').all():
                point.focus()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors
        browser.close()


def test_partial_token_coverage_is_unavailable_in_the_installed_header(dashboard,tmp_path):
    db = tmp_path / 'reflect.db'
    with closing(connect_sqlite(db)) as conn:
        for index,attrs in enumerate([
            {'gen_ai.usage.input_tokens':10,'gen_ai.usage.output_tokens':3},
            {'gen_ai.usage.output_tokens':3},
        ]):
            key = f'partial-{index}'
            attrs['reflect.usage.grain'] = 'request'
            conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) "
                         "VALUES(?,'other',?,'llm_call','2026-02-04','now','now')",(key,index))
            conn.execute("INSERT INTO llm_calls(id,step_id,session_id,input_tokens,output_tokens,raw_attrs_json,created_at,updated_at) "
                         "VALUES(?,?,'other',?,3,?,'now','now')",(key,key,attrs.get('gen_ai.usage.input_tokens',0),json.dumps(attrs)))
        rebuild_rollups(conn)
        mark_snapshot(conn,ready=True)
    PublishedSnapshotStore(db,reserve_bytes=0).publish(evidence_revision='partial-usage')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('https://**',lambda route:route.abort())
        page.goto(f'{dashboard}/?tab=sessions&agents=claude&range=all&session=other')
        page.locator('#sb-detail [data-tab="summary"]').click()
        header = page.locator('#sb-detail .sb-detail-stats').first
        expect(header).to_contain_text('In: Unavailable',timeout=30000)
        expect(header).to_contain_text('Out: 6')
        browser.close()


def test_cursor_estimates_match_api_and_visible_usage(dashboard, tmp_path):
    db = tmp_path / 'reflect.db'
    transcript = tmp_path / 'estimate.jsonl'
    transcript.write_text('\n'.join(json.dumps({'role':role,'message':{'content':'abcdef'}})
                                    for role in ('user','assistant')) + '\n')
    with closing(connect_sqlite(db)) as conn:
        conn.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES('cursor','cursor','now','now')")
        conn.execute("INSERT INTO sessions(id,agent_id,title,started_at,source_kind,source_ref,created_at,updated_at) "
                     "VALUES('estimate','cursor','Estimated transcript','2026-02-01T08:00:00Z','native_session',?,'now','now')",
                     (f'native_session:cursor:{transcript}',))
        apply_cursor_transcript_usage_estimates(conn, [transcript])
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='estimated-usage')
    with httpx.Client(base_url=dashboard, trust_env=False, headers={'X-Reflect-API-Version': str(API_VERSION)}) as client:
        client.get('/').raise_for_status()
        response = client.get('/api/session/estimate')
        response.raise_for_status()
        usage = response.json()['token_usage']
        assert (usage['input_tokens'],usage['output_tokens']) == (1,1)
        assert usage['algorithm'] == 'characters_div4_v1'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('https://**', lambda route: route.abort())
        page.goto(f'{dashboard}/?tab=sessions&agents=cursor&range=all&session=estimate')
        page.locator('#sb-detail [data-tab="summary"]').click()
        expect(page.locator('#sb-detail .sb-detail-stats').first).to_contain_text('In: ~1', timeout=30000)
        expect(page.locator('#sb-detail .sb-detail-stats').first).to_contain_text('Out: ~1')
        expect(page.locator('#sb-detail')).to_contain_text('estimated from captured Cursor transcript text')
        browser.close()


@pytest.mark.parametrize('font_family', [None, 'DejaVu Sans'], ids=['system-font', 'linux-font'])
def test_memory_shows_source_checks_instead_of_confidence(dashboard, tmp_path, font_family):
    import hashlib

    from reflect.memory import MemoryItem, MemoryService, MemorySourceMetadata

    db = tmp_path / 'reflect.db'
    with closing(connect_sqlite(db)) as conn:
        service = MemoryService(conn)
        for memory_id, label in [('unchecked', 'Scanned instruction'), ('current', 'Current instruction'),
                                 ('changed', 'Changed instruction'), ('expired', 'Expired instruction')]:
            path = tmp_path / f'{memory_id}.md'
            path.write_text(label)
            service.remember(MemoryItem(
                id=memory_id, content=label, type='instruction', scope='project',
                expires_at='2000-01-01T00:00:00+00:00' if memory_id == 'expired' else '',
                source_metadata=MemorySourceMetadata.from_path(path, workspace_root=tmp_path,
                    source_kind='filesystem_instruction_scan', content_hash=hashlib.sha256(label.encode()).hexdigest())))
            if memory_id == 'current':
                assert service.validate(memory_id)['status'] == 'validated'
            elif memory_id == 'changed':
                path.write_text('New instructions')
                assert service.validate(memory_id)['status'] == 'stale'
            elif memory_id == 'expired':
                assert service.validate(memory_id)['stale_reason'] == 'expired'
        service.remember(MemoryItem(id='manual', content='User note', type='note', scope='user',
            source_metadata=MemorySourceMetadata.manual()))
        service.remember(MemoryItem(id='zero', content='Source reported zero', type='note', scope='user',
            reported_confidence=0, source_metadata=MemorySourceMetadata(source_kind='hook', source_ref='capture:1')))
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='memory-source-checks')
    with httpx.Client(base_url=dashboard, trust_env=False, headers={'X-Reflect-API-Version': str(API_VERSION)}) as client:
        client.get('/').raise_for_status()
        response = client.get('/api/explore/context')
        response.raise_for_status()
        rows = {row['id']: row for row in response.json()['memory']['recent_memories']}
        assert rows['zero']['reported_confidence'] == 0
        assert rows['zero']['confidence_basis'] == 'reported_uncalibrated'
        assert rows['unchecked']['reported_confidence'] is None
        assert all('confidence' not in row for row in rows.values())
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':1440,'height':1000})
        page.route('https://**', lambda route: route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(f'{dashboard}/?tab=explore&view=context&range=all')
        if font_family:
            page.add_style_tag(content=f'body{{font-family:"{font_family}",sans-serif}}')
        panel = page.locator('#sql-memory-panel')
        expect(panel.get_by_role('columnheader', name='Source check')).to_be_visible(timeout=30000)
        for label, state in [('Scanned instruction', 'Unchecked'), ('Current instruction', 'Current'),
                             ('Changed instruction', 'Stale'), ('Expired instruction', 'Stale'), ('User note', 'User supplied'),
                             ('Source reported zero', 'Unchecked')]:
            expect(panel.locator('tr').filter(has=page.get_by_text(label, exact=True))).to_contain_text(state)
        expect(panel).not_to_contain_text('%')
        expect(panel).not_to_contain_text('Confidence')
        expect(panel.get_by_title('Source freshness or supplied status; factual accuracy is unverified.')).to_be_visible()
        directory = os.environ.get('REFLECT_E2E_ARTIFACTS')
        for width, height, label in [(1440,1000,'desktop'), (390,844,'mobile')]:
            page.set_viewport_size({'width':width, 'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if directory:
                Path(directory).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(directory) / f'memory-source-checks-{label}.png'), full_page=True)
        assert not errors
        browser.close()
