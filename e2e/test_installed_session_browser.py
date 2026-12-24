"""Browse captured conversations without losing the filtered session context."""
import json
import os
from contextlib import closing
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.store.ingest import ingest_native_session_file
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def test_session_browser_preserves_scope_history_and_mobile_access(dashboard):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':1440, 'height':1000})
        page.route('https://**', lambda route: route.abort())
        errors, reads = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: reads.append(request.url) if '/api/data?' in request.url else None)
        page.goto(f'{dashboard}/?tab=sessions&agents=codex&range=all')
        expect(page.locator('#sb-list-head')).to_have_text('Showing 50 of 59 sessions', timeout=30000)
        expect(page.locator('#sb-list tr').nth(1)).to_contain_text('Resumed conversation', timeout=30000)
        search = page.get_by_role('searchbox', name='Search sessions', exact=True)
        expect(search).to_be_visible()
        page.keyboard.press('Control+k')
        expect(search).to_be_focused()
        page.locator('#sb-list [data-session-id="parent"]').click()
        expect(page.locator('#sb-detail [data-tab="conversation"]')).to_have_attribute('aria-pressed', 'true')
        navigation = page.locator('#session-navigation')
        expect(navigation).to_be_visible()
        expect(navigation.locator('[data-session-nav-id="parent"]')).to_have_attribute('aria-current', 'page')
        expect(navigation.locator('[data-session-nav-id="transport-12345678"]')).to_have_count(0)
        original_reads = len(reads)
        navigation.locator('[data-session-nav-id="resumed"]').click()
        expect(page.locator('#sb-detail .sb-detail-title')).to_have_text('Resumed conversation')
        assert 'agents=codex' in page.url and 'range=all' in page.url
        assert len(reads) == original_reads
        page.go_back()
        expect(page.locator('#session-table-view')).to_be_visible()
        expect(page.locator('#session-detail-view')).to_be_hidden()
        assert 'session=' not in page.url
        page.locator('#sb-list [data-session-id="parent"]').click()
        expect(page.locator('#sb-detail .sb-detail-title')).to_have_text('Original investigation')
        expect(navigation.locator('[data-session-nav-id="parent"]')).to_have_attribute('aria-current', 'page')
        navigation.locator('[data-session-branch="parent"]').click()
        expect(navigation.locator('[data-session-nav-id="child"]')).to_be_visible()
        navigation.locator('[data-session-nav-id="child"]').click()
        expect(page.locator('#sb-detail .sb-detail-title')).to_have_text('Reviewer · Finch')
        page.go_back()
        expect(page.locator('#session-table-view')).to_be_visible()
        expect(page.locator('#session-detail-view')).to_be_hidden()
        page.locator('#sb-list [data-session-id="parent"]').click()
        expect(page.locator('#sb-detail .sb-detail-title')).to_have_text('Original investigation')
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(directory) / 'session-browser-desktop.png'), full_page=True)
        page.set_viewport_size({'width':390, 'height':844})
        switcher = navigation.get_by_role('button', name='Browse sessions', exact=True)
        expect(switcher).to_be_visible()
        expect(navigation.locator('#session-navigation-content')).to_be_hidden()
        switcher.click()
        expect(switcher).to_have_attribute('aria-expanded', 'true')
        navigation.locator('[data-session-nav-id="resumed"]').click()
        expect(page.locator('#sb-detail .sb-detail-title')).to_have_text('Resumed conversation')
        expect(switcher).to_have_attribute('aria-expanded', 'false')
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if directory := os.environ.get('REFLECT_E2E_ARTIFACTS'):
            page.screenshot(path=str(Path(directory) / 'session-browser-mobile.png'), full_page=True)
        page.keyboard.press('Control+k')
        search.fill('Original investigation')
        expect(page.locator('#session-table-view')).to_be_visible()
        expect(page.locator('#session-detail-view')).to_be_hidden()
        expect(page.locator('#sb-list [data-session-id="parent"]')).to_be_visible(timeout=30000)
        assert 'session=' not in page.url
        page.get_by_role('link', name='Browse workspace History').click()
        expect(page.get_by_label('History workspace', exact=True)).to_be_visible(timeout=10000)
        assert not errors
        browser.close()


@pytest.mark.parametrize('font_family', [None, 'DejaVu Sans'], ids=['system-font', 'linux-font'])
def test_mobile_conversation_uses_page_scroll_and_distinguishes_repeated_titles(dashboard, tmp_path, font_family):
    db = tmp_path / 'reflect.db'
    with closing(connect_sqlite(db)) as conn:
        for sid in ('repeated-one', 'repeated-two'):
            messages = []
            for index in range(20):
                for role in ('user', 'assistant'):
                    messages.append({'sessionId':sid, 'uuid':f'{sid}-{index}-{role}', 'type':role,
                                     'cwd':str(tmp_path), 'timestamp':f'2026-12-09T10:00:{index * 2 + (role == "assistant"):02d}Z',
                                     'message':{'role':role, 'id':f'{sid}-{index}-{role}', 'model':'claude-sonnet-4',
                                                'content':f'Fictional {role} turn {index}. ' + 'Captured example text. ' * 12}})
            source = tmp_path / f'{sid}.jsonl'
            source.write_text(''.join(json.dumps(row) + '\n' for row in messages))
            ingest_native_session_file(conn, file_path=source, agent='claude')
        assert normalize_pending_raw_events(conn)['failed'] == 0
        conn.execute("UPDATE sessions SET title='Repeated session title' WHERE id LIKE 'repeated-%'")
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='long-conversations')

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':390, 'height':844})
        page.route('https://**', lambda route: route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(f'{dashboard}/?tab=sessions&agents=claude&range=all&session=repeated-one')
        if font_family:
            page.add_style_tag(content=f'body{{font-family:"{font_family}",sans-serif}}')
        messages = page.locator('#sb-detail .chat-msg')
        expect(messages.last).to_contain_text('Fictional assistant turn 19.', timeout=30000)
        assert messages.count() >= 20
        first_line_bottom = messages.first.locator('.ev-preview').evaluate('''element => {
            const style = getComputedStyle(element);
            const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5;
            return element.getBoundingClientRect().top + parseFloat(style.paddingTop) + line;
        }''')
        assert first_line_bottom < page.locator('.app-rail').bounding_box()['y']
        page.locator('#sb-detail [data-tab="summary"]').click()
        expect(page.locator('#sb-detail .sb-detail-sid')).to_be_visible()
        page.locator('#sb-detail [data-tab="conversation"]').click()
        position = page.get_by_role('slider', name='Conversation position', exact=True)
        position.focus()
        position.press('End')
        expect(messages.last).to_be_in_viewport(ratio=0.5)
        assert page.evaluate('window.scrollY > 0')
        navigation = page.locator('#session-navigation')
        navigation.get_by_role('button', name='Browse sessions', exact=True).click()
        names = [navigation.locator(f'[data-session-nav-id="{sid}"]').get_attribute('aria-label')
                 for sid in ('repeated-one', 'repeated-two')]
        assert len(set(names)) == 2
        assert all('Claude' in name and 'repeated-' in name for name in names)
        assert not errors
        browser.close()
