"""The installed dashboard loads full agent categories only on inspection."""
import json
import os
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from reflect.store.ingest import ingest_native_session_file
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def test_installed_session_mission_and_filtered_agent_breakdown(dashboard, tmp_path):
    db = tmp_path / 'reflect.db'
    requests = {
        'mission-code': ['Implement the Python function and unit tests.'],
        'mission-plan': ['Draft Jira tickets and plan the sprint.'],
        'mission-unknown': ['Continue.'],
        'mission-mixed': ['Implement the Python function.', 'Draft an email to the team.'],
    }
    with closing(connect_sqlite(db)) as conn:
        for sid, prompts in requests.items():
            source = tmp_path / f'{sid}.jsonl'
            source.write_text(''.join(json.dumps({
                'sessionId': sid, 'uuid': f'{sid}-{index}', 'type': 'user', 'cwd': str(tmp_path),
                'timestamp': f'2026-12-09T10:00:0{index}Z', 'message': {'role': 'user', 'content': prompt},
            }) + '\n' for index, prompt in enumerate(prompts)))
            ingest_native_session_file(conn, file_path=source, agent='claude')
        assert normalize_pending_raw_events(conn)['failed'] == 0
        conn.execute("UPDATE sessions SET title='Mission fixture ' || id WHERE id LIKE 'mission-%'")
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='mission-categories')

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        page.route('https://**', lambda route: route.abort())
        errors, mission_reads = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: mission_reads.append(request.url) if '/api/explore/missions' in request.url else None)
        page.goto(f'{dashboard}/?tab=sessions&range=all&agents=claude&q=Mission%20fixture&session=mission-code')
        expect(page.locator('#sb-detail .sb-mission-badge')).to_contain_text('Coding', timeout=30000)
        assert mission_reads == []
        expect(page.locator('#sb-detail .sb-mission-badge')).to_contain_text('inferred')
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(directory) / 'session-mission.png'), full_page=True)
        page.locator('#sb-detail [data-agent-missions]').click()
        dialog = page.locator('#ledger-dialog')
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text('4 sessions', timeout=30000)
        rows = dialog.locator('.mission-breakdown tbody tr')
        expect(rows).to_have_count(17)
        for label in ['Coding', 'Project Management', 'Mixed', 'Unknown']:
            row = rows.filter(has=page.get_by_role('rowheader', name=label, exact=True))
            expect(row).to_contain_text('25.0%')
            expect(row.locator('td').last).to_have_text('1')
        assert 'session=' not in mission_reads[0]
        assert 'q=Mission' in mission_reads[0]
        assert len(mission_reads) == 1
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(directory) / 'agent-missions.png'), full_page=True)
        page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()
        assert 'session=mission-code' in page.url
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('#sb-detail [data-agent-missions]').click()
        expect(dialog.locator('.mission-breakdown')).to_be_visible()
        expect(dialog).to_contain_text('4 sessions')
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            page.screenshot(path=str(Path(directory) / 'agent-missions-mobile.png'), full_page=True)
        page.keyboard.press('Escape')
        for sid, label in [('mission-plan', 'Project Management'), ('mission-mixed', 'Mixed'), ('mission-unknown', 'Unknown')]:
            page.goto(f'{dashboard}/?tab=sessions&range=all&agents=claude&q=Mission%20fixture&session={sid}')
            expect(page.locator('#sb-detail .sb-mission-badge')).to_contain_text(label, timeout=30000)
        assert not errors
        browser.close()
