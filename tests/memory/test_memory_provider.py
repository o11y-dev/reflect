import json
from unittest.mock import patch

import pytest

from reflect.memory import MemoryItem, MemoryService, MemorySourceMetadata, MemoryValidationError
from reflect.memory.registry import LiteLLMMemoryProvider
from reflect.store.graph_normalize import rebuild_graph
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


def _service(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    return conn, MemoryService(conn)


def test_memory_requires_source_metadata_unless_manual(tmp_path):
    conn, service = _service(tmp_path)
    try:
        with pytest.raises(MemoryValidationError):
            service.remember(
                MemoryItem(
                    content="Use provider metadata.",
                    type="repo_convention",
                    scope="project",
                    source_metadata=MemorySourceMetadata(source_kind="", source_ref=""),
                )
            )

        row = service.remember(
            MemoryItem(
                content="Manual reminder",
                type="note",
                scope="project",
                source_metadata=MemorySourceMetadata.manual(),
            )
        )
        assert row["source"] == "manual"
        assert row["validation_status"] == "validated"
    finally:
        conn.close()


def test_sqlite_memory_search_inspect_forget_and_validate(tmp_path):
    conn, service = _service(tmp_path)
    source_file = tmp_path / "repo" / "AGENTS.md"
    source_file.parent.mkdir()
    source_file.write_text("Memory provider rules\n", encoding="utf-8")
    try:
        result = service.sync_path(source_file.parent, home_root=tmp_path / "home")
        assert result["inserted"] == 1

        rows = service.search("provider", path=source_file.parent)
        assert rows
        memory_id = rows[0]["id"]
        inspected = service.inspect(memory_id)
        assert inspected["source_metadata"]["path"] == str(source_file)

        validation = service.validate(memory_id)
        assert validation["status"] == "validated"

        assert service.forget(memory_id) is True
        assert service.inspect(memory_id) is None
    finally:
        conn.close()


def test_stale_memory_detection_for_deleted_source(tmp_path):
    conn, service = _service(tmp_path)
    source_file = tmp_path / "repo" / "AGENTS.md"
    source_file.parent.mkdir()
    source_file.write_text("Memory provider rules\n", encoding="utf-8")
    try:
        service.sync_path(source_file.parent, home_root=tmp_path / "home")
        memory_id = service.list_memories(path=source_file.parent)[0]["id"]
        source_file.unlink()

        validation = service.validate(memory_id)

        assert validation["status"] == "stale"
        assert validation["stale_reason"] == "source_path_missing"
    finally:
        conn.close()


def test_sync_resets_stale_validation_state_for_updated_source(tmp_path):
    conn, service = _service(tmp_path)
    source_file = tmp_path / "repo" / "AGENTS.md"
    source_file.parent.mkdir()
    source_file.write_text("Original memory provider rules\n", encoding="utf-8")
    try:
        service.sync_path(source_file.parent, home_root=tmp_path / "home")
        memory_id = service.list_memories(path=source_file.parent)[0]["id"]
        source_file.write_text("Updated memory provider rules\n", encoding="utf-8")

        validation = service.validate(memory_id)
        assert validation["status"] == "stale"
        assert validation["stale_reason"] == "source_hash_changed"

        result = service.sync_path(source_file.parent, home_root=tmp_path / "home")
        refreshed = service.inspect(memory_id)

        assert result["updated"] == 1
        assert refreshed["validation_status"] == "unvalidated"
        assert refreshed["stale_reason"] is None
        assert refreshed["validation_error"] is None
    finally:
        conn.close()


def test_refresh_and_read_only_reuse_validate_sources_without_user_flow(tmp_path, monkeypatch):
    conn, service = _service(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "AGENTS.md"
    source.write_text("Release gate instructions\n")
    try:
        service.sync_path(root, home_root=tmp_path / "home")
        assert service.local.validate_sources() == {"validated": 1}
        memory_id, validated_at = conn.execute('SELECT id,validated_at FROM memories').fetchone()
        monkeypatch.setattr('reflect.memory.sqlite_provider.utc_now', lambda: '2040-01-01T00:00:00+00:00')
        before = conn.total_changes
        assert service.local.validate_sources() == {"validated": 1}
        assert conn.total_changes == before
        assert conn.execute('SELECT validated_at FROM memories').fetchone()[0] == validated_at
        # Explicit operator validation still records its inspection time.
        service.local.validate(memory_id)
        assert conn.execute('SELECT validated_at FROM memories').fetchone()[0] == '2040-01-01T00:00:00+00:00'
        source.write_text("Changed release gate instructions\n")
        conn.execute("PRAGMA query_only = ON")
        context = service.select_context("release gate", path=root)
        assert context[0]["validation_status"] == "stale"
        assert context[0]["context_content"] == ""
        conn.execute("PRAGMA query_only = OFF")
        assert service.local.validate_sources() == {"stale": 1}
    finally:
        conn.close()


def test_generated_pattern_freshness_never_proves_its_recommendation(tmp_path):
    conn, service = _service(tmp_path)
    try:
        item = service.remember(MemoryItem(content="A repeated procedure may help", type="graph_pattern", scope="project",
            source_metadata=MemorySourceMetadata(source_kind="graph_candidate", source_ref="observed-pattern")))
        assert service.validate(item["id"])["status"] == "needs_review"
        assert service.inspect(item["id"])["stale_reason"] == "generated_recommendation"
    finally:
        conn.close()


def test_provider_discovery_reports_external_stubs(tmp_path):
    conn, service = _service(tmp_path)
    try:
        health = {item["name"]: item for item in service.provider_health()}
    finally:
        conn.close()

    assert health["local_sqlite"]["available"] is True
    assert health["agentmemory"]["available"] is False
    assert health["litellm"]["status"] == "not_configured"
    assert health["memorypalace"]["status"] == "not_configured"
    assert health["omega"]["status"] in {"not_configured", "not_installed"}
    assert health["mem0"]["status"] == "not_configured"
    assert health["graphiti"]["status"] == "not_configured"
    assert health["tencentdb_agent_memory"]["status"] == "not_configured"


def test_agentmemory_routing_falls_back_to_local_sqlite(tmp_path):
    conn, service = _service(tmp_path)
    try:
        with patch.dict("os.environ", {"AGENTMEMORY_URL": "http://127.0.0.1:9"}):
            row = service.remember(
                MemoryItem(
                    content="Generic agent memory",
                    type="workflow_note",
                    scope="session",
                    source_metadata=MemorySourceMetadata(
                        source_kind="session",
                        source_ref="session://abc",
                        session_id="abc",
                    ),
                ),
                semantic_domain="generic_agent_session",
            )

        assert row["provider"] == "agentmemory"
        assert row["provider_status"] == "local_fallback"
    finally:
        conn.close()


class _FakeHTTPResponse:
    def __init__(self, payload: str, status: int = 200):
        self.payload = payload.encode("utf-8")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def test_litellm_memory_provider_uses_v1_memory_contract():
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, request.get_method(), request.data, timeout))
        if request.get_method() == "GET":
            return _FakeHTTPResponse('{"memories": [], "total": 0}')
        return _FakeHTTPResponse(
            '{"memory_id": "remote-1", "key": "reflect:project:repo_convention:abc", "value": "Keep docs current."}'
        )

    provider = LiteLLMMemoryProvider("http://litellm.local", "sk-test")
    item = MemoryItem(
        id="abc",
        content="Keep docs current.",
        type="repo_convention",
        scope="project",
        source_metadata=MemorySourceMetadata.manual(),
    )

    with patch("reflect.memory.registry.urllib_request.urlopen", fake_urlopen):
        assert provider.health().available is True
        result = provider.remember(item)

    assert result["memory_id"] == "remote-1"
    assert calls[0][0] == "http://litellm.local/v1/memory?page_size=1"
    assert calls[0][1] == "GET"
    assert calls[1][0] == "http://litellm.local/v1/memory/reflect%3Aproject%3Arepo_convention%3Aabc"
    assert calls[1][1] == "PUT"
    assert b'"value": "Keep docs current."' in calls[1][2]


def test_litellm_routing_mirrors_remote_memory_locally(tmp_path):
    conn, service = _service(tmp_path)

    def fake_urlopen(request, timeout):
        if request.get_method() == "GET":
            return _FakeHTTPResponse('{"memories": [], "total": 0}')
        return _FakeHTTPResponse(
            '{"memory_id": "remote-1", "key": "reflect:session:workflow_note:abc", "value": "Use LiteLLM memory."}'
        )

    try:
        with (
            patch.dict("os.environ", {"LITELLM_MEMORY_URL": "http://litellm.local", "LITELLM_API_KEY": "sk-test"}),
            patch("reflect.memory.registry.urllib_request.urlopen", fake_urlopen),
        ):
            row = service.remember(
                MemoryItem(
                    id="abc",
                    content="Use LiteLLM memory.",
                    type="workflow_note",
                    scope="session",
                    source_metadata=MemorySourceMetadata.manual(),
                ),
                provider="litellm",
            )

        assert row["provider"] == "litellm"
        assert row["provider_status"] == "mirrored"
        assert row["provider_memory_id"] == "remote-1"
    finally:
        conn.close()


def test_remote_provider_recovery_clears_local_fallback_error(tmp_path):
    conn, service = _service(tmp_path)
    item = MemoryItem(
        id="abc",
        content="Recover provider memory.",
        type="workflow_note",
        scope="session",
        source_metadata=MemorySourceMetadata.manual(),
    )

    def failing_urlopen(_request, timeout):
        raise OSError("provider offline")

    def successful_urlopen(request, timeout):
        if request.get_method() == "GET":
            return _FakeHTTPResponse('{"memories": [], "total": 0}')
        return _FakeHTTPResponse(
            '{"memory_id": "remote-healthy", "key": "reflect:session:workflow_note:abc", "value": "Recover provider memory."}'
        )

    try:
        with (
            patch.dict("os.environ", {"LITELLM_MEMORY_URL": "http://litellm.local", "LITELLM_API_KEY": "sk-test"}),
            patch("reflect.memory.registry.urllib_request.urlopen", failing_urlopen),
        ):
            fallback = service.remember(item, provider="litellm")

        assert fallback["provider_status"] == "local_fallback"
        assert "provider offline" in fallback["validation_error"]

        with (
            patch.dict("os.environ", {"LITELLM_MEMORY_URL": "http://litellm.local", "LITELLM_API_KEY": "sk-test"}),
            patch("reflect.memory.registry.urllib_request.urlopen", successful_urlopen),
        ):
            recovered = service.remember(item, provider="litellm")

        assert recovered["provider_status"] == "mirrored"
        assert recovered["provider_memory_id"] == "remote-healthy"
        assert recovered["validation_error"] is None
    finally:
        conn.close()


def test_generic_agent_session_routes_to_litellm_when_configured(tmp_path):
    conn, service = _service(tmp_path)

    def fake_urlopen(request, timeout):
        if request.get_method() == "GET":
            return _FakeHTTPResponse('{"memories": [], "total": 0}')
        return _FakeHTTPResponse(
            '{"memory_id": "remote-2", "key": "reflect:session:workflow_note:abc", "value": "Route generic memory."}'
        )

    try:
        with (
            patch.dict("os.environ", {"LITELLM_MEMORY_URL": "http://litellm.local", "LITELLM_API_KEY": "sk-test"}),
            patch("reflect.memory.registry.urllib_request.urlopen", fake_urlopen),
        ):
            row = service.remember(
                MemoryItem(
                    id="abc",
                    content="Route generic memory.",
                    type="workflow_note",
                    scope="session",
                    source_metadata=MemorySourceMetadata.manual(),
                ),
                semantic_domain="generic_agent_session",
            )

        assert row["provider"] == "litellm"
        assert row["provider_status"] == "mirrored"
        assert row["provider_memory_id"] == "remote-2"
    finally:
        conn.close()


def test_graph_candidate_id_is_stable_when_support_changes(tmp_path):
    conn, service = _service(tmp_path)

    _candidate_workspace(conn, tmp_path)

    def add_graph_edge(session_id: str) -> None:
        conn.execute("INSERT INTO sessions(id, agent_id, workspace_id, started_at, status, created_at, updated_at) VALUES (?, 'candidate-agent', 'candidate-workspace', 'now', 'completed', 'now', 'now')", (session_id,))
        now = "2026-01-01T00:00:00+00:00"
        conn.execute(
            """
            INSERT OR IGNORE INTO graph_nodes(
              id, kind, label, session_id, first_seen_at, last_seen_at, attrs_json, created_at, updated_at
            ) VALUES (?, 'Session', ?, ?, ?, ?, '{}', ?, ?)
            """,
            (f"session:{session_id}", session_id, session_id, now, now, now, now),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO graph_nodes(
              id, kind, label, session_id, first_seen_at, last_seen_at, attrs_json, created_at, updated_at
            ) VALUES ('skill:verify', 'Skill', 'verify', NULL, ?, ?, '{}', ?, ?)
            """,
            (now, now, now, now),
        )
        conn.execute(
            """
            INSERT INTO graph_edges(
              id, source_node_id, target_node_id, kind, session_id, weight,
              first_seen_at, last_seen_at, attrs_json, created_at, updated_at
            ) VALUES (?, ?, 'skill:verify', 'used_skill', ?, 1, ?, ?, '{}', ?, ?)
            """,
            (f"edge:{session_id}", f"session:{session_id}", session_id, now, now, now, now),
        )
        conn.commit()

    try:
        add_graph_edge("sess-a")
        add_graph_edge("sess-b")
        candidates = service.candidates(path=tmp_path)
        read_candidate = next(item for item in candidates if "verify" in item["content"])
        first_id = read_candidate["id"]

        add_graph_edge("sess-c")
        candidates = service.candidates(path=tmp_path)
        read_candidates = [item for item in candidates if "verify" in item["content"]]

        assert len(read_candidates) == 1
        assert read_candidates[0]["id"] == first_id
        assert read_candidates[0]["evidence"]["session_support"] == 3
    finally:
        conn.close()


def test_graph_candidates_promote_to_memory(tmp_path):
    conn, service = _service(tmp_path)
    _candidate_workspace(conn, tmp_path)
    try:
        now = "2026-01-01T00:00:00+00:00"
        conn.execute(
            "INSERT INTO agents(id, name, raw_json, created_at, updated_at) VALUES ('a', 'codex', '{}', ?, ?)",
            (now, now),
        )
        for session_id in ("sess-a", "sess-b"):
            conn.execute(
                """
                INSERT INTO sessions(id, agent_id, workspace_id, started_at, status, created_at, updated_at)
                VALUES (?, 'a', 'candidate-workspace', ?, 'ok', ?, ?)
                """,
                (session_id, now, now, now),
            )
            conn.execute(
                """
                INSERT INTO steps(id, session_id, seq, type, started_at, status, raw_attrs_json, created_at, updated_at)
                VALUES (?, ?, 1, 'tool_call', ?, 'ok', '{}', ?, ?)
                """,
                (f"step-{session_id}", session_id, now, now, now),
            )
            conn.execute(
                """
                INSERT INTO tool_calls(
                  id, step_id, session_id, tool_name, status, raw_attrs_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'Read', 'ok', ?, ?, ?)
                """,
                (f"tool-{session_id}", f"step-{session_id}", session_id, json.dumps({"gen_ai.client.file_path": str(tmp_path / "src" / "service.py")}), now, now),
            )
        conn.commit()
        rebuild_graph(conn)

        candidates = service.candidates(path=tmp_path)
        read_candidate = next(item for item in candidates if "folder: src " in item["content"])
        remembered = service.promote_candidate(read_candidate["id"])

        assert remembered["type"] == "graph_pattern"
        assert remembered["source"] == "graph_candidate"
    finally:
        conn.close()


def _candidate_workspace(conn, root):
    conn.execute("INSERT INTO agents(id, name, created_at, updated_at) VALUES ('candidate-agent', 'test', 'now', 'now')")
    conn.execute("INSERT INTO workspaces(id, root_path, path_hash, label, source_key, created_at, updated_at) VALUES ('candidate-workspace', ?, 'candidate-hash', 'test', 'test', 'now', 'now')", (str(root),))
    conn.commit()
