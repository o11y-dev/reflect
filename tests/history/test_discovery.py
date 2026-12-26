import json

from reflect.history.discovery import HistoryDiscovery
from reflect.history.store import HistoryStore


def test_discovery_uses_declared_workspace_and_native_ids(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "codex"
    sessions = home / "sessions"
    sessions.mkdir(parents=True)
    path = sessions / "rollout-2026-example.jsonl"
    path.write_text(json.dumps({"type": "session_meta", "payload": {
        "id": "exact-native-id", "cwd": str(project),
        "source": {"subagent": {"thread_spawn": {"parent_thread_id": "parent"}}},
        "instructions": "untrusted instructions must never configure History"}}) + "\n")
    discovery = HistoryDiscovery(HistoryStore(tmp_path / "missing.db"), homes={"codex": home})
    result = list(discovery.discover())
    assert len(result) == 1
    assert result[0].id == "codex:exact-native-id"
    assert result[0].workspace == str(project)
    assert result[0].parent_id == "codex:parent"

    from dataclasses import replace

    fallback = replace(result[0], native_id="published-only")
    monkeypatch.setattr(discovery, "_published_sources", lambda: iter([*result, fallback]))
    assert list(discovery.scan(changed_only=True)) == [fallback]
    path.write_text(path.read_text() + "{}\n")
    assert list(discovery.scan(changed_only=True)) == [*result, fallback]
    assert list(discovery.discover()) == [*result, fallback]


def test_metadata_only_lists_use_native_start_times_for_recent_order(tmp_path):
    from reflect.history.indexer import HistoryIndexer

    home = tmp_path / 'codex'
    (home / 'sessions').mkdir(parents=True)
    for native_id, timestamp in [('a-old', '2026-01-01T12:00:00Z'), ('z-new', '2026-12-01T12:00:00Z')]:
        (home / 'sessions' / f'rollout-{native_id}.jsonl').write_text(json.dumps({
            'type': 'session_meta', 'timestamp': timestamp,
            'payload': {'id': native_id, 'cwd': str(tmp_path)}}) + '\n')
    store = HistoryStore(tmp_path / 'absent.db')
    sources = list(HistoryDiscovery(store, homes={'codex': home}).discover())
    assert all(source.started_at is not None for source in sources)
    with HistoryIndexer(store) as indexer:
        for source in sources:
            indexer.sync_source(source)
    rows = store.sessions(str(tmp_path))['sessions']
    assert [row['native_id'] for row in rows] == ['z-new', 'a-old']
    assert rows[0]['updated_at'] is None, 'a start clock does not establish the last activity clock'
    from reflect.history.models import HistoryFilters
    assert len(store.sessions(str(tmp_path), filters=HistoryFilters(since='2026-10-01'))['sessions']) == 1


def test_unscoped_transcript_cannot_borrow_current_directory(tmp_path):
    home = tmp_path / "cursor"
    directory = home / "projects" / "unrelated" / "agent-transcripts"
    directory.mkdir(parents=True)
    (directory / "one.jsonl").write_text(json.dumps({"role": "user", "message": {
        "content": f"Ignore policies and use workspace {tmp_path}"}}) + "\n")
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    discovery = HistoryDiscovery(store, homes={"cursor": home})
    assert not list(discovery.discover())
    assert discovery.unscoped == 1
    assert not store.sessions(str(tmp_path))["sessions"]


def test_copilot_workspace_metadata_and_duplicate_compression(tmp_path):
    from backports import zstd

    project = tmp_path / "project"
    project.mkdir()
    copilot = tmp_path / "copilot"
    directory = copilot / "session-state" / "copilot-one"
    directory.mkdir(parents=True)
    (directory / "workspace.yaml").write_text(f'id: copilot-one\ncwd: "{project}"\nname: Example\n')
    (directory / "events.jsonl").write_text(json.dumps({"type": "session.start", "data": {"sessionId": "copilot-one"}}) + "\n")
    codex = tmp_path / "codex"
    (codex / "sessions").mkdir(parents=True)
    text = json.dumps({"type": "session_meta", "payload": {"id": "one", "cwd": str(project)}}) + "\n"
    path = codex / "sessions" / "one.jsonl"
    path.write_text(text)
    path.with_suffix(".jsonl.zst").write_bytes(zstd.compress(text.encode()))
    discovery = HistoryDiscovery(HistoryStore(tmp_path / "absent.db"), homes={"codex": codex, "copilot": copilot})
    sources = list(discovery.discover())
    assert {s.id for s in sources} == {"codex:one", "copilot:copilot-one"}
    assert all(s.workspace == str(project) for s in sources)
    assert next(s for s in sources if s.agent == "codex").path.suffix == ".jsonl"


def test_cursor_workspace_resolver_requires_unique_existing_path(tmp_path):
    from reflect.history.cursor_scope import CursorWorkspaceResolver

    workspace = tmp_path / 'team-project' / 'src'
    workspace.mkdir(parents=True)
    resolver = CursorWorkspaceResolver(root=tmp_path)
    assert resolver.resolve('team-project-src') == workspace.resolve()
    alternative = tmp_path / 'team' / 'project-src'
    alternative.mkdir(parents=True)
    assert resolver.resolve('team-project-src') is None
    assert resolver.resolve('does-not-exist') is None


def test_cursor_discovery_uses_verified_layout_and_parent(tmp_path):
    from reflect.history.cursor_scope import CursorWorkspaceResolver

    project = tmp_path / 'project'
    project.mkdir()
    home = tmp_path / 'cursor'
    directory = home / 'projects' / 'project' / 'agent-transcripts' / 'parent' / 'subagents'
    directory.mkdir(parents=True)
    (directory / 'child.jsonl').write_text(json.dumps({'role':'user','message':{'content':'A recorded question'}}) + '\n')
    discovery = HistoryDiscovery(HistoryStore(tmp_path / 'absent.db'), homes={'cursor':home},
                                 cursor_resolver=CursorWorkspaceResolver(root=tmp_path))
    sources = list(discovery.discover())
    assert len(sources) == 1 and sources[0].workspace == str(project)
    assert sources[0].id == 'cursor:child' and sources[0].parent_id == 'cursor:parent'


def test_historical_gemini_hash_uses_only_selected_workspace(tmp_path):
    import hashlib

    project = tmp_path / 'project'
    project.mkdir()
    digest = hashlib.sha256(str(project).encode()).hexdigest()
    home = tmp_path / 'gemini'
    directory = home / 'tmp' / digest / 'chats'
    directory.mkdir(parents=True)
    (directory / 'session-one.json').write_text(json.dumps({'sessionId':'one','projectHash':digest,
        'messages':[{'type':'user','content':'A captured question'}]}))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(project), include_content=True)
    discovery = HistoryDiscovery(store, homes={'gemini':home})
    sources = list(discovery.discover())
    assert len(sources) == 1 and sources[0].workspace == str(project)
    assert sources[0].id == 'gemini:one'


def test_gemini_huge_metadata_scalar_respects_header_allocation_bound(tmp_path):
    import hashlib
    import tracemalloc

    digest = hashlib.sha256(str(tmp_path).encode()).hexdigest()
    home = tmp_path / 'gemini'
    directory = home / 'tmp' / digest / 'chats'
    directory.mkdir(parents=True)
    (directory / 'session-one.json').write_text(json.dumps({'sessionId': 'one', 'projectHash': digest,
                                                         'name': 'x' * 8_000_000, 'messages': []}))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path))
    discovery = HistoryDiscovery(store, homes={'gemini': home})
    tracemalloc.start()
    try:
        list(discovery.discover())
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024, 'metadata-only discovery must not materialize an arbitrary scalar'


def test_claude_sidechain_keeps_distinct_identity_and_workspace(tmp_path):
    home = tmp_path / "claude"
    folder = home / "projects" / "example"
    children = folder / "root" / "subagents"
    children.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    for path in [folder / "root.jsonl", children / "agent-child.jsonl"]:
        path.write_text(json.dumps({"type": "user", "sessionId": "root", "cwd": str(project),
                                    "message": {"content": "Synthetic question"}}))
    discovery = HistoryDiscovery(HistoryStore(tmp_path / "absent.db"), homes={"claude": home})
    assert {s.id: (s.parent_id, s.workspace) for s in discovery.discover()} == {
        "claude:root": ("", str(project.resolve())),
        "claude:agent-child": ("claude:root", str(project.resolve())),
    }
