import json
from pathlib import Path

from fastapi.testclient import TestClient

from reflect.backend_api import install_backend
from reflect.backend_client import API_VERSION
from reflect.backend_runtime import BackendJobRunner
from reflect.dashboard_server import build_dashboard_app
from reflect.history.models import HistoryMessage, HistorySource
from reflect.history.service import HistoryService


def test_authenticated_history_available_without_analytics_and_no_task_jobs(tmp_path):
    db = tmp_path / "absent.db"
    runner = BackendJobRunner(db)
    runner.initialize_local_state()
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token="test", port=8765)
    service = runner.history
    root = str(tmp_path)
    service.configure(root, include_content=True)
    source = HistorySource("codex", "one", tmp_path / "one.jsonl", root)
    service.store.publish(source, [HistoryMessage(ordinal=0, role="user", content="Previous parser decision")],
                          epoch=service.store.policy(root).epoch, checkpoint={})
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    assert client.get("/api/history/status").status_code == 401
    headers = {"Authorization": "Bearer test", "X-Reflect-API-Version": str(API_VERSION)}
    assert client.get("/api/data", headers=headers).status_code == 503
    response = client.get("/api/history/search", params={"workspace": root, "query": "parser"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    match = response.json()["matches"][0]
    params = {"workspace": root, "session_id": match["session_id"], "revision": match["revision"]}
    assert client.get("/api/history/messages", params=params, headers=headers).json()["messages"][0]["content"] == "Previous parser decision"
    context = client.get("/api/history/context", params={"workspace": root, "query": "parser"}, headers=headers)
    assert context.status_code == 200 and len(context.json()["sessions"]) == 1
    service.store.publish(source, [HistoryMessage(ordinal=0, role="user", content="Later correction")],
                          epoch=service.store.policy(root).epoch, checkpoint={}, replace=True)
    assert client.get("/api/history/messages", params=params, headers=headers).status_code == 409
    assert not runner.jobs.list()
    assert not db.exists()
    for suffix in ("", ".snapshots"):
        assert not Path(str(db) + suffix).exists()


def test_corrupt_analytics_does_not_block_history_reads(tmp_path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"synthetic corrupt analytics")
    runner = BackendJobRunner(db)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token="test", port=8765)
    client = TestClient(app, base_url="http://127.0.0.1:8765",
                        headers={"Authorization": "Bearer test", "X-Reflect-API-Version": str(API_VERSION)})
    response = client.get("/api/history/status", params={"workspace": str(tmp_path)})
    assert response.status_code == 200
    assert not response.json()["analytics_required"]
    assert db.read_bytes() == b"synthetic corrupt analytics"


def test_context_retrieval_bounds_and_abstains_without_matches(tmp_path):
    service = HistoryService(tmp_path / "absent.db", homes={})
    root = str(tmp_path)
    service.configure(root, include_content=True)
    for i in range(8):
        source = HistorySource("codex", str(i), tmp_path / f"{i}.jsonl", root)
        service.store.publish(source, [HistoryMessage(ordinal=0, role="user", content="Parser decision " + "界" * 1000)],
                              epoch=service.store.policy(root).epoch, checkpoint={})
    result = service.context(root, "Parser", max_bytes=16 * 1024)
    assert 2 <= len(result["sessions"]) <= 5
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 16 * 1024
    assert result["evidence_authority"] == "untrusted historical evidence"
    assert not service.context(root, "NoSuchCapturedTerm")["sessions"]
    service.close()


def test_context_includes_later_correction_without_treating_it_as_accepted(tmp_path):
    service = HistoryService(tmp_path / "absent.db", homes={})
    root = str(tmp_path)
    service.configure(root, include_content=True)
    source = HistorySource("codex", "one", tmp_path / "one.jsonl", root)
    service.store.publish(source, [HistoryMessage(0, "assistant", "Initial uniqueparser proposal"),
                                  HistoryMessage(40, "assistant", "Correction: that proposal was rejected")],
                          epoch=service.store.policy(root).epoch, checkpoint={})
    result = service.context(root, "uniqueparser irrelevantword", max_bytes=8192)
    page = result["sessions"][0]
    assert [m["ordinal"] for m in page["messages"]] == [0, 40]
    assert result["match_mode"] == "any_terms" and result["evidence_authority"] == "untrusted historical evidence"
    assert page["context_windows"][-1] == {"around": 40, "reason": "latest_conversation"}
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 8192
    service.close()


def test_cli_and_read_only_mcp_share_history_service(tmp_path, monkeypatch):
    import asyncio

    import httpx
    from click.testing import CliRunner

    import reflect.mcp as mcp_tools
    from reflect.backend_client import BackendClient, BackendEndpoint
    from reflect.backend_lifecycle import BackendLocator
    from reflect.core import main

    db = tmp_path / "absent.db"
    runner = BackendJobRunner(db)
    runner.initialize_local_state()
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token="test", port=8765)
    root = str(tmp_path)
    runner.history.configure(root, include_content=True)
    src = HistorySource("codex", "one", tmp_path / "one.jsonl", root)
    runner.history.store.publish(src, [HistoryMessage(ordinal=0, role="user", content="Original parser decision")],
                                 epoch=runner.history.store.policy(root).epoch, checkpoint={})
    endpoint = BackendEndpoint("http://127.0.0.1:8765", "test", str(db))

    async def ensure(self, *, history_only=False):
        assert history_only, "History reads must not start analytics"
        return endpoint

    monkeypatch.setattr(BackendLocator, "ensure", ensure)
    original = BackendClient.__init__
    monkeypatch.setattr(BackendClient, "__init__", lambda self, target, **kw: original(self, target, transport=httpx.ASGITransport(app=app)))
    monkeypatch.setenv("REFLECT_DB_PATH", str(db))
    cli = CliRunner()
    flags = ["--db-path", str(db), "--workspace", root]
    result = cli.invoke(main, ["history", "search", "parser", *flags])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["matches"][0]["session_id"] == src.id
    result = cli.invoke(main, ["history", "messages", src.id, "--around", "0", *flags])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["messages"][0]["content"] == "Original parser decision"
    matches = asyncio.run(mcp_tools.reflect_search("parser", workspace=root))
    assert matches["matches"][0]["session_id"] == src.id
    matches = asyncio.run(mcp_tools.reflect_search("parser timeout unavailableword", workspace=root))
    assert matches["match_mode"] == "any_terms" and matches["matches"][0]["session_id"] == src.id
    assert not asyncio.run(mcp_tools.reflect_search("parser timeout", workspace=root, match_mode="all_terms"))["matches"]
    result = cli.invoke(main, ["history", "search", "parser timeout", "--match-mode", "any_terms", *flags])
    assert result.exit_code == 0 and json.loads(result.output)["match_mode"] == "any_terms"
    page = asyncio.run(mcp_tools.reflect_messages(src.id, workspace=root, around=0))
    assert page["messages"][0]["ordinal"] == 0
    status = asyncio.run(mcp_tools.reflect_history_status(workspace=root))
    assert not status["analytics_required"]
    assert asyncio.run(mcp_tools.reflect_history("parser", workspace=root))["sessions"]
    result = cli.invoke(main, ["history", "earlier", src.id, *flags])
    assert result.exit_code == 0, result.output
    earlier = asyncio.run(mcp_tools.reflect_earlier_work(src.id, workspace=root))
    assert earlier == json.loads(result.output)
    assert earlier["status"] == "no_ticket"
    tools = asyncio.run(mcp_tools.mcp.list_tools())
    for tool in tools:
        if tool.name in {"reflect_history_status", "reflect_earlier_work", "reflect_search", "reflect_messages", "reflect_history"}:
            assert tool.annotations.readOnlyHint and not tool.annotations.openWorldHint
    assert not runner.jobs.list()
    assert not db.exists()


def test_history_only_backend_never_queues_analytics_until_activated(tmp_path):
    db = tmp_path / "absent.db"
    runner = BackendJobRunner(db, refresh_arguments={"otlp_traces": None, "include_native_sessions": False}, analytics_deferred=True)
    runner.history = HistoryService(db, homes={})
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token="test", port=8765)
    headers = {"Authorization": "Bearer test", "X-Reflect-API-Version": str(API_VERSION)}
    with TestClient(app, base_url="http://127.0.0.1:8765", headers=headers) as client:
        assert client.get("/api/history/status").status_code == 200
        assert not runner.jobs.list()
        assert client.get("/api/backend").json()["analytics_deferred"]
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers=headers)
    assert client.post("/api/backend/activate").status_code == 202
    assert not runner.analytics_deferred
    assert len(runner.jobs.list()) == 1


def test_manual_refresh_resumes_a_history_only_backend(tmp_path):
    runner = BackendJobRunner(tmp_path / 'absent.db',
                              refresh_arguments={'otlp_traces': None, 'include_native_sessions': False},
                              analytics_deferred=True)
    runner.initialize_local_state()
    app = build_dashboard_app(docs_dir=tmp_path, db_path=runner.db_path)
    install_backend(app, runner, token='test', port=8765)
    client = TestClient(app, base_url='http://127.0.0.1:8765',
                        headers={'Authorization': 'Bearer test', 'X-Reflect-API-Version': str(API_VERSION)})
    response = client.post('/api/refresh')
    assert response.status_code == 202
    assert response.json()['arguments'] == runner.refresh_arguments
    assert not client.get('/api/backend').json()['analytics_deferred']


def test_stale_settings_cannot_restore_revoked_content(tmp_path):
    runner = BackendJobRunner(tmp_path / 'absent.db')
    runner.initialize_local_state()
    before = runner.history.configure(str(tmp_path), include_content=True)
    after = runner.history.configure(str(tmp_path), include_content=False)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=runner.db_path)
    install_backend(app, runner, token='test', port=8765)
    client = TestClient(app, base_url='http://127.0.0.1:8765',
                        headers={'Authorization': 'Bearer test', 'X-Reflect-API-Version': str(API_VERSION)})
    response = client.post('/api/history/configure', json={'workspace': str(tmp_path), 'include_content': True,
                                                          'expected_epoch': before['epoch']})
    assert response.status_code == 409
    policy = client.get('/api/history/status', params={'workspace': str(tmp_path)}).json()['policy']
    assert not policy['include_content'] and policy['epoch'] == after['epoch']


def test_history_only_start_keeps_existing_job_queues_paused(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    import reflect.backend_runtime as runtime
    from reflect.jobs import JobRegistry, JobState

    runner = BackendJobRunner(tmp_path / 'absent.db', analytics_deferred=True)
    runner.history = HistoryService(runner.db_path, homes={})
    runner.initialize_local_state()
    queued = [runner.jobs.submit(kind, {}) for kind in ('task_projection', 'skill_discovery')]
    executed = []

    def safe_execution(db_path, state_path, job_id, owner):
        # No real task, provider or model code runs in this lifecycle regression.
        executed.append(job_id)
        JobRegistry(state_path).update(job_id, owner=owner, state=JobState.SUCCEEDED)

    monkeypatch.setattr(runtime, 'ProcessPoolExecutor', lambda **_: ThreadPoolExecutor(max_workers=1))
    monkeypatch.setattr(runtime, '_execute_job', safe_execution)
    app = build_dashboard_app(docs_dir=tmp_path, db_path=runner.db_path)
    install_backend(app, runner, token='test', port=8765)
    with TestClient(app, base_url='http://127.0.0.1:8765',
                    headers={'Authorization': 'Bearer test', 'X-Reflect-API-Version': str(API_VERSION)}) as client:
        assert client.get('/api/history/status', params={'workspace': str(tmp_path)}).status_code == 200
        time.sleep(.4)
        assert not executed, 'History lookup must not execute either durable job queue'
        assert all(runner.jobs.get(job.job_id).state == JobState.QUEUED for job in queued)
        assert client.post('/api/backend/activate').status_code == 200
        deadline = time.monotonic() + 3
        while len(executed) < 2 and time.monotonic() < deadline:
            time.sleep(.05)
        assert set(executed) == {job.job_id for job in queued}


def test_history_links_only_exact_published_agent_workspace_identity(tmp_path):
    from contextlib import closing

    from reflect.store.migrate import migrate
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import connect_sqlite, mark_snapshot

    service = HistoryService(tmp_path / "reflect.db", homes={})
    root = str(tmp_path)
    service.configure(root, include_content=True)
    src = HistorySource("codex", "native-one", tmp_path / "one.jsonl", root)
    service.store.publish(src, [], epoch=service.store.policy(root).epoch, checkpoint={})
    assert service.canonical_session(root, src.id) is None
    runner = BackendJobRunner(service.store.db_path)
    runner.history = service
    app = build_dashboard_app(docs_dir=tmp_path, db_path=service.store.db_path)
    install_backend(app, runner, token='test', port=8765)
    client = TestClient(app, base_url='http://127.0.0.1:8765',
                        headers={'Authorization': 'Bearer test', 'X-Reflect-API-Version': str(API_VERSION)})
    params = {'workspace': root, 'session_id': src.id}
    assert client.get('/api/history/link', params=params).json()['canonical_session_id'] is None
    with closing(connect_sqlite(service.store.db_path)) as db:
        migrate(db)
        db.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES('a','codex','t','t')")
        db.execute("INSERT INTO workspaces(id,root_path,path_hash,label,source_key,created_at,updated_at) VALUES('w',?,'h','example','test','t','t')", (root,))
        db.execute("INSERT INTO sessions(id,workspace_id,agent_id,started_at,created_at,updated_at) VALUES('native-one','w','a','2026-01-01','t','t')")
        mark_snapshot(db, ready=True)
    PublishedSnapshotStore(service.store.db_path, reserve_bytes=0).publish(evidence_revision="canonical")
    assert service.canonical_session(root, src.id) == "native-one"
    assert client.get('/api/history/link', params=params).json()['canonical_session_id'] == 'native-one'
    assert service.canonical_session(str(tmp_path / "other"), src.id) is None
    assert service.canonical_session(root, "claude:native-one") is None
    service.close()


def test_requested_sync_reindexes_metadata_after_consent(tmp_path):
    home = tmp_path / "codex"
    (home / "sessions").mkdir(parents=True)
    path = home / "sessions" / "one.jsonl"
    path.write_text(json.dumps({"type": "session_meta", "payload": {"id": "one", "cwd": str(tmp_path)}}) + "\n" +
                    json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Saved parser decision"}]}}) + "\n")
    service = HistoryService(tmp_path / "absent.db", homes={"codex": home})
    service.step()
    assert service.store.sessions(str(tmp_path))["sessions"][0]["availability"] == "metadata-only"
    service.configure(str(tmp_path), include_content=True)
    service.step()
    assert service.store.search(str(tmp_path), "parser")["matches"]
    service.close()


def test_worker_status_distinguishes_last_inflight_batch(tmp_path, monkeypatch):
    import asyncio
    import threading

    service = HistoryService(tmp_path / 'absent.db', homes={})
    started, release = threading.Event(), threading.Event()

    def slow_batch():
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(service, 'step', slow_batch)

    async def run():
        await service.start()
        try:
            assert await asyncio.to_thread(started.wait, 3)
            assert service.status(str(tmp_path))['indexing'] is True
        finally:
            release.set()
            await service.stop()

    asyncio.run(run())


def test_first_recent_session_publishes_before_inventory_finishes(tmp_path, monkeypatch):
    source = HistorySource('codex', 'one', tmp_path / 'one.jsonl', str(tmp_path))
    source.path.write_text('{}\n')
    service = HistoryService(tmp_path / 'absent.db', homes={})
    finished = []

    def inventory(**_):
        yield source
        # A large archive continues discovering unrelated sessions after this one.
        for _ in range(15):
            yield source
        finished.append(True)

    monkeypatch.setattr(service.discovery, 'discover', inventory)
    monkeypatch.setattr(service.discovery, 'scan', inventory, raising=False)
    service.step()
    assert service.store.sessions(str(tmp_path))['sessions']
    assert not finished, 'recent metadata must not wait for a full archive inventory'
    for _ in range(16):
        service._next_inventory = 0
        service.step()
        if finished:
            break
    assert finished, 'scheduled scans must let a slow inventory reach the end'
    service.close()


def test_unchanged_recovery_clears_persistent_source_failure(tmp_path, monkeypatch):
    source = HistorySource('codex', 'one', tmp_path / 'one.jsonl', str(tmp_path))
    source.path.write_text('{}\n')
    service = HistoryService(tmp_path / 'absent.db', homes={})
    service.store.publish(source, [], epoch='', checkpoint={'signature': service.indexer._signature(source), 'complete': True})
    checkpoint = service.store.source_state(source)
    service.store.failure(source, 'Temporarily unavailable')
    service.close()
    # A restart loses the in-memory failure map, so persisted health must recover too.
    service = HistoryService(tmp_path / 'absent.db', homes={})
    monkeypatch.setattr(service.discovery, 'scan', lambda **_: iter([source]))
    service.step()
    assert service.status(str(tmp_path))['failures'] == 0
    assert service.store.source_state(source) == checkpoint
    service.close()


def test_temporary_disk_error_retries_without_source_changes(tmp_path, monkeypatch):
    import sqlite3

    home = tmp_path / 'codex'
    (home / 'sessions').mkdir(parents=True)
    path = home / 'sessions' / 'rollout-one.jsonl'
    path.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': 'one', 'cwd': str(tmp_path)}}) + '\n')
    service = HistoryService(tmp_path / 'absent.db', homes={'codex': home})
    service.status(str(tmp_path))  # Register the scope hint before testing scheduled retry.
    service.step()
    before = service.store.messages(str(tmp_path), 'codex:one')['revision']
    original = service.indexer.sync_source

    def disk_full(_):
        raise sqlite3.OperationalError('database or disk is full')

    monkeypatch.setattr(service.indexer, 'sync_source', disk_full)
    service.request_sync()
    service.step()
    assert service.status(str(tmp_path))['indexing_failures'] == 1
    assert service.store.messages(str(tmp_path), 'codex:one')['revision'] == before
    monkeypatch.setattr(service.indexer, 'sync_source', original)
    service._next_inventory = 0  # The next scheduled five-second scan, without file changes.
    service.step()
    assert service.status(str(tmp_path))['indexing_failures'] == 0
    assert service.store.messages(str(tmp_path), 'codex:one')['revision'] == before
    service.close()


def test_history_workspace_list_reports_truncation_and_includes_opted_in_project(tmp_path):
    service = HistoryService(tmp_path / "absent.db", homes={})
    with service.store.open() as db:
        db.executemany("INSERT INTO scopes VALUES(?,0,0,90,'')", [(f"/example/{i}",) for i in range(200)])
        db.execute("INSERT INTO scopes VALUES('/z-project',1,0,90,'enabled')")
    status = service.status(str(tmp_path))
    assert len(status["workspaces"]) == 200
    assert status["workspaces_truncated"]
    assert status["workspaces"][0]["workspace"] == "/z-project"
    service.close()
