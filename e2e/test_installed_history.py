"""Source-backed History remains usable without an analytical publication."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.backend_client import API_VERSION


def publish_analytics_fixture(db_path, project):
    from contextlib import closing

    from reflect.store.migrate import migrate
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import connect_sqlite, mark_snapshot

    with closing(connect_sqlite(db_path)) as db:
        migrate(db)
        db.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES('a','codex','t','t')")
        db.execute("INSERT INTO workspaces(id,root_path,path_hash,label,source_key,created_at,updated_at) VALUES('w',?,'h','example','test','t','t')", (str(project),))
        db.execute("INSERT INTO sessions(id,workspace_id,agent_id,started_at,created_at,updated_at) VALUES('history-one','w','a','2026-01-01','t','t')")
        mark_snapshot(db, ready=True)
    PublishedSnapshotStore(db_path, reserve_bytes=0).publish(evidence_revision='synthetic-canonical')


@pytest.mark.parametrize('corrupt_analytics', [False, True], ids=['absent-analytics', 'corrupt-analytics'])
def test_history_cold_search_citations_consent_and_refresh_stability(tmp_path, corrupt_analytics):
    project = tmp_path / "project"
    project.mkdir()
    sessions = tmp_path / ".codex" / "sessions"
    sessions.mkdir(parents=True)
    path = sessions / "rollout-example.jsonl"
    records = [{"type": "session_meta", "payload": {"id": "history-one", "cwd": str(project)}}]
    for index in range(125):
        records.append({"type": "response_item", "timestamp": "2026-12-20T12:00:00Z", "payload": {
            "type": "message", "role": "user" if index % 2 == 0 else "assistant", "content": [
                {"type": "input_text" if index % 2 == 0 else "output_text",
                 "text": f"Fictional parser turn {index}. " + ('<img src=x onerror="window.evidenceExecuted=true">' if index == 42 else "Captured example.")}]}})
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    claude = tmp_path / ".claude" / "projects" / "example"
    claude.mkdir(parents=True)
    envelope = {"sessionId": "history-two", "cwd": str(project)}
    (claude / "history-two.jsonl").write_text("\n".join(
        json.dumps({**envelope, "type": role, "message": {"role": role, "content": text}})
        for role, text in [("user", "Check final record"), ("assistant", "Final answer without newline")]
    ))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    db = tmp_path / "absent.db"
    if corrupt_analytics:
        db.write_bytes(b'Synthetic corrupt canonical database')
    command = [sys.executable, "-I", "-m", "reflect.report_server", "--db-path", str(db),
               "--port", str(port), "--no-open-browser", "--refresh", "--defer-refresh"]
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    with (tmp_path / "server.log").open("w") as log, subprocess.Popen(command, cwd=tmp_path, env=env, stdout=log, stderr=log) as server:
        try:
            with httpx.Client(base_url=url, trust_env=False, headers={"X-Reflect-API-Version": str(API_VERSION)}) as client:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    assert server.poll() is None, (tmp_path / "server.log").read_text()
                    try:
                        response = client.get("/")
                        if response.status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
                response = client.post("/api/history/configure", json={"workspace": str(project), "include_content": True, "retention_days": 3650})
                assert response.status_code == 200, response.text
                other_project = tmp_path / 'other-project'
                other_project.mkdir()
                assert client.post('/api/history/configure', json={'workspace': str(other_project), 'retention_days': 3}).status_code == 200
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    result = client.get("/api/history/search", params={"workspace": str(project), "query": "parser"}).json()
                    if result["matches"]:
                        break
                    time.sleep(0.1)
                assert result["matches"]
                assert client.get("/api/jobs").json()["jobs"] == []
                if not corrupt_analytics:
                    assert not db.exists()
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    page = browser.new_page(viewport={"width": 1440, "height": 1000})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.route("https://**", lambda route: route.abort())
                    page.goto(url + "/?tab=sessions")
                    expect(page.get_by_label('History workspace', exact=True)).to_have_value(str(project), timeout=10000)
                    expect(page.locator("#history-status")).to_contain_text("History", timeout=10000)
                    page.get_by_role('tab', name='Explore', exact=True).click()
                    expect(page.get_by_label('History scope and settings')).not_to_be_visible()
                    page.get_by_role('tab', name='Sessions', exact=True).click()
                    page.locator('.history-controls summary').click()
                    page.get_by_label('History workspace', exact=True).select_option(str(other_project))
                    expect(page.locator('#history-settings input[name=content]')).not_to_be_checked()
                    expect(page.locator('#history-settings input[name=retention]')).to_have_value('3')
                    page.locator('#history-settings input[name=retention]').fill('2')
                    page.get_by_role('button', name='Save History settings', exact=True).click()
                    expect(page.get_by_role('button', name='Save History settings', exact=True)).to_be_enabled()
                    other_policy = client.get('/api/history/status', params={'workspace': str(other_project)}).json()['policy']
                    assert not other_policy['include_content'] and not other_policy['include_tools']
                    assert other_policy['retention_days'] == 2
                    page.get_by_label('History workspace', exact=True).select_option(str(project))
                    expect(page.locator('#history-settings input[name=content]')).to_be_checked()
                    expect(page.locator('#history-settings input[name=retention]')).to_have_value('3650')
                    page.locator('#sb-list [data-history-session="claude:history-two"]').click()
                    expect(page.locator("#sb-detail .history-message")).to_have_count(2)
                    expect(page.locator("#sb-detail .history-message").last).to_contain_text("Final answer without newline")
                    page.go_back()
                    expect(page.locator('#sb-list [data-history-session="codex:history-one"]')).to_be_visible()
                    page.locator('#sb-list [data-history-session="codex:history-one"]').click()
                    expect(page.locator("#sb-detail .history-message")).to_have_count(100)
                    page.get_by_role('button', name='Save History settings', exact=True).click()
                    expect(page.get_by_role('button', name='Save History settings', exact=True)).to_be_enabled()
                    page.get_by_role("button", name="Next messages", exact=True).click()
                    expect(page.locator("#sb-detail .history-message")).to_have_count(25)
                    page.go_back()
                    expect(page.locator("#session-table-view")).to_be_visible()
                    search = page.get_by_role("searchbox", name="Search sessions", exact=True)
                    mode = page.get_by_label("Search match", exact=True)
                    mode.select_option("substring")
                    search.fill("ar")
                    expect(page.locator("#sb-list")).to_contain_text("at least three characters")
                    search.fill("arser turn 42")
                    expect(page.locator(".history-search-match")).to_have_count(1)
                    mode.select_option("phrase")
                    expect(page.locator("#sb-list")).to_contain_text("No matching messages")
                    search.fill("Fictional parser turn 42")
                    expect(page.locator(".history-search-match")).to_have_count(1)
                    page.locator(".history-search-match").click()
                    expect(page.locator('#sb-detail [data-history-ordinal="42"]')).to_be_visible()
                    assert page.evaluate("window.evidenceExecuted !== true")
                    assert page.locator("#sb-detail img").count() == 0
                    current = page.url
                    page.get_by_role("tab", name="Summary", exact=True).click()
                    expect(page.locator("#history-analysis")).to_contain_text("available", timeout=10000)
                    page.get_by_role("tab", name="Conversation", exact=True).click()
                    assert page.url == current
                    expect(page.locator('#sb-detail [data-history-ordinal="42"]')).to_be_visible()
                    if not corrupt_analytics:
                        page.evaluate("window.retainedMessage = document.querySelector('#sb-detail [data-history-ordinal=\"42\"]')")
                        publish_analytics_fixture(db, project)
                        page.evaluate("document.dispatchEvent(new CustomEvent('reflect-snapshot-published', {detail:{revision:'synthetic-published', initial:false}}))")
                        assert page.evaluate("window.retainedMessage === document.querySelector('#sb-detail [data-history-ordinal=\"42\"]')")
                        page.get_by_role('tab', name='Summary', exact=True).click()
                        expect(page.locator('#history-analysis')).to_contain_text('Sessions', timeout=10000)
                        page.get_by_role('tab', name='Conversation', exact=True).click()
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    if directory := os.environ.get("REFLECT_E2E_ARTIFACTS"):
                        Path(directory).mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(Path(directory) / "history-mobile.png"), full_page=True)
                    assert not errors
                    browser.close()
                response = client.post("/api/history/configure", json={"workspace": str(project), "include_content": False})
                assert response.status_code == 200
                assert not client.get("/api/history/search", params={"workspace": str(project), "query": "parser"}).json()["matches"]
                if corrupt_analytics:
                    assert db.read_bytes() == b'Synthetic corrupt canonical database'
                assert client.get('/api/jobs').json()['jobs'] == []
        finally:
            server.terminate()
            server.wait(timeout=15)
