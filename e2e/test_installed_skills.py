"""Named native skill invocations stay visible without guessed registry identity."""
import json
import os
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from reflect.improvements.skills import SkillRegistryService
from reflect.store.ingest import ingest_native_session_file
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def test_installed_named_invocation_keeps_unknown_identity_in_both_views(dashboard, tmp_path):
    source = tmp_path/'native-skill.jsonl'
    common = {'sessionId':'native-skill','cwd':str(tmp_path),'timestamp':'2026-12-08T12:00:00Z'}
    source.write_text(''.join(json.dumps(row)+'\n' for row in [
        {**common,'uuid':'prompt','type':'user','message':{'role':'user','content':'Review the fixture.'}},
        {**common,'uuid':'invoke','type':'assistant','message':{'role':'assistant','id':'request',
            'model':'claude-sonnet-4','content':[{'type':'tool_use','id':'call','name':'Skill','input':{'skill':'verify-first'}}]}},
        {**common,'uuid':'result','type':'user','message':{'role':'user',
            'content':[{'type':'tool_result','tool_use_id':'call','content':'Launching skill: verify-first','is_error':False}]}},
    ]))
    db = tmp_path/'reflect.db'
    with closing(connect_sqlite(db)) as conn:
        ingest_native_session_file(conn,file_path=source,agent='claude')
        assert normalize_pending_raw_events(conn)['failed'] == 0
        SkillRegistryService(conn).sync_usage()
        assert conn.execute('SELECT COUNT(*) FROM skill_usage').fetchone()[0] == 0
        rebuild_rollups(conn)
        mark_snapshot(conn,ready=True)
    PublishedSnapshotStore(db,reserve_bytes=0).publish(evidence_revision='named-skill')

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('https://**',lambda route:route.abort())
        errors = []
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(f'{dashboard}/?tab=explore&view=tools&range=all&session=native-skill')
        row = page.locator('#skills-list tbody tr').filter(has_text='verify-first')
        expect(row).to_contain_text('1 named invocation',timeout=30000)
        expect(row).to_contain_text('installation and version unknown')
        expect(row.locator('td').first).to_have_text('1')
        page.locator('#tab-button-sessions').click()
        page.locator('#sb-detail [data-tab="execution"]').click(timeout=30000)
        section = page.locator('#sb-detail .tool-inventory-section').filter(has=page.get_by_role('heading',name='Skills',exact=True))
        expect(section).to_contain_text('verify-first')
        expect(section).to_contain_text('installation and version unknown')
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(Path(directory)/'named-skill-identity.png'),full_page=True)
        assert not errors
        browser.close()
