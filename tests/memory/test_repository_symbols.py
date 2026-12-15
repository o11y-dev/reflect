import json

import pytest

from reflect.memory import MemoryService
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


@pytest.fixture
def observed_repo(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".git").mkdir()
    source = root / "worker.py"
    source.write_text(
        "class Widget:\n    def encode(self):\n        return 1\n\ndef helper():\n    return 2\n"
    )
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    now = "2026-12-15T00:00:00+00:00"
    conn.execute(
        "INSERT INTO agents(id,name,created_at,updated_at) VALUES ('a','any-provider',?,?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO workspaces(id,root_path,path_hash,label,source_key,created_at,updated_at) VALUES ('w',?,'hash','repo','test',?,?)",
        (str(root), now, now),
    )
    conn.execute(
        "INSERT INTO sessions(id,agent_id,workspace_id,started_at,status,created_at,updated_at) VALUES ('s','a','w',?,'completed',?,?)",
        (now, now, now),
    )
    conn.execute(
        "INSERT INTO steps(id,session_id,seq,type,status,started_at,raw_attrs_json,created_at,updated_at) VALUES ('read','s',1,'tool','ok',?,?,?,?)",
        (now, json.dumps({"gen_ai.client.file_path": str(source)}), now, now),
    )
    conn.commit()
    yield conn, root, source
    conn.close()


def test_index_recall_is_source_backed_compact_and_read_only(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    assert adapter.sync(session_ids={"s"})["indexed"] == 1
    unobserved = root / "unseen.py"
    unobserved.write_text("class Unobserved: pass\n")
    conn.execute("PRAGMA query_only=ON")
    before = conn.total_changes
    rows = MemoryService(conn, maintain_search_index=False).select_context(
        "Fix Widget.encode and verify the result",
        path=root,
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["source_metadata"]["session_id"] == "s"
    assert row["source_metadata"]["step_id"] == "read"
    assert row["source_metadata"]["path"] == str(source)
    assert row["validation_status"] == "validated"
    assert "Widget" in row["context_content"] and "worker.py" in row["context_content"]
    assert "helper" not in row["context_content"]
    assert row["reported_confidence"] is None
    assert conn.total_changes == before
    assert adapter.recall("Unobserved", path=root) == []


def test_stale_source_is_suppressed_then_refreshed_without_new_session(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    source.write_text("class Replacement: pass\n")
    assert adapter.recall("Widget", path=root) == []
    adapter.sync(session_ids={"s"})
    assert adapter.recall("Widget", path=root) == []
    assert len(adapter.recall("Replacement", path=root)) == 1


def test_wrong_repository_and_redundant_path_do_not_deliver(observed_repo, tmp_path):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, _ = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    assert adapter.recall("Widget", path=tmp_path / "sibling") == []
    assert adapter.recall("Fix Widget in worker.py", path=root) == []
    assert adapter.recall("Unrelated task with no matching identifier", path=root) == []


@pytest.mark.parametrize("kind", ["symlink", "outside", "syntax", "oversize"])
def test_invalid_sources_never_become_memories(observed_repo, tmp_path, kind):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    other = tmp_path / "external.py"
    other.write_text("class External: pass\n")
    if kind == "symlink":
        source.unlink()
        source.symlink_to(other)
    elif kind == "outside":
        conn.execute(
            "UPDATE steps SET raw_attrs_json=?",
            (json.dumps({"gen_ai.client.file_path": str(other)}),),
        )
        conn.commit()
    elif kind == "syntax":
        source.write_text("class Broken(\n")
    else:
        source.write_text("#" * (1024 * 1024 + 1))
    adapter = RepositorySymbolMemoryAdapter(conn)
    assert adapter.sync(session_ids={"s"})["indexed"] == 0
    assert adapter.recall("External Broken Widget", path=root) == []


def test_repeated_refresh_reuses_fact_and_does_not_reparse(observed_repo, monkeypatch):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, _, _ = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    monkeypatch.setattr(
        "reflect.memory.repository_symbols.ast.parse",
        lambda *a, **k: pytest.fail("Unchanged source reparsed"),
    )
    assert adapter.sync(session_ids={"s"})["unchanged"] == 1
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM memories WHERE source='repository_symbol_index'"
        ).fetchone()[0]
        == 1
    )


def test_refresh_indexes_structured_file_events_and_context_recalls_them(tmp_path):
    from reflect.preparation_pipeline import prepare_sql_report_db

    root = tmp_path / "project"
    root.mkdir()
    (root / ".git").mkdir()
    source = root / "widget.py"
    source.write_text("class RefreshWidget: pass\n")
    trace = tmp_path / "file-events.jsonl"
    attrs = {
        "gen_ai.client.name": "another-agent",
        "gen_ai.client.session_id": "observed",
        "gen_ai.client.hook.event": "Read",
        "gen_ai.client.file_path": str(source),
        "gen_ai.client.cwd": str(root),
        "code.workspace.root": str(root),
    }
    trace.write_text(
        json.dumps(
            {
                "resourceSpans": [
                    {
                        "scopeSpans": [
                            {
                                "spans": [
                                    {
                                        "name": "Read",
                                        "traceId": "trace",
                                        "spanId": "read",
                                        "startTimeUnixNano": "1797292800000000000",
                                        "endTimeUnixNano": "1797292800000000001",
                                        "attributes": [
                                            {"key": key, "value": {"stringValue": value}}
                                            for key, value in attrs.items()
                                        ],
                                    }
                                ]
                            }
                        ]
                    }
                ]
            }
        )
        + "\n"
    )
    db = tmp_path / "refresh.db"
    result = prepare_sql_report_db(db, otlp_traces=trace, include_native_sessions=False)
    assert result["repository_memory"]["indexed"] == 1
    conn = connect_sqlite(db)
    try:
        rows = MemoryService(conn).select_context("Where is RefreshWidget?", path=root)
        assert len(rows) == 1
        assert rows[0]["validation_status"] == "validated"
        assert "widget.py" in rows[0]["context_content"]
    finally:
        conn.close()


def test_file_budget_applies_to_cached_entries_too(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, _ = observed_repo
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    other = root / "second.py"
    other.write_text("class AnotherWidget: pass\n")
    conn.execute(
        """INSERT INTO steps(id,session_id,seq,type,status,started_at,raw_attrs_json,created_at,updated_at)
        SELECT 'second',session_id,2,type,status,'2026-01-01',?,created_at,updated_at
        FROM steps WHERE id='read'""",
        (json.dumps({"gen_ai.client.tool_input": json.dumps({"path": str(other)})}),),
    )
    conn.commit()
    result = RepositorySymbolMemoryAdapter(conn, max_files=1).sync(session_ids={"s"})
    assert result["unchanged"] == 1 and result["indexed"] == 0 and result["truncated"] == 1


def test_structured_tool_input_is_supported_but_shell_text_is_not(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    for attrs in (
        {"gen_ai.client.tool_input": {"path": str(source)}},
        {"gen_ai.client.tool_input": json.dumps({"file_path": "worker.py"})},
    ):
        conn.execute("UPDATE steps SET raw_attrs_json=?", (json.dumps(attrs),))
        result = adapter.sync(session_ids={"s"})
        assert result["indexed"] + result["unchanged"] == 1
        assert len(adapter.recall("Widget", path=root)) == 1
    conn.execute("DELETE FROM memories")
    conn.execute(
        "UPDATE steps SET raw_attrs_json=?",
        (json.dumps({"gen_ai.client.tool_input": {"command": "cat worker.py"}}),),
    )
    assert adapter.sync(session_ids={"s"})["indexed"] == 0


def test_deleted_files_and_missing_source_sessions_are_suppressed(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    source.unlink()
    assert adapter.recall("Widget", path=root) == []
    source.write_text(
        "class Widget:\n    def encode(self):\n        return 1\n\ndef helper():\n    return 2\n"
    )
    conn.execute("DELETE FROM sessions WHERE id='s'")
    assert adapter.recall("Widget", path=root) == []


def test_supplied_dotted_module_location_is_suppressed(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    package = root / "package"
    package.mkdir()
    (package / "__init__.py").write_text("")
    moved = package / source.name
    source.rename(moved)
    conn.execute("UPDATE steps SET raw_attrs_json=?", (json.dumps({"file_path": str(moved)}),))
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    assert adapter.recall("Fix package.worker.Widget", path=root) == []
    assert len(adapter.recall("Fix Widget", path=root)) == 1


def test_plain_words_do_not_match_common_method_names(observed_repo):
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    source.write_text("def text(): pass\ndef json(): pass\ndef encode(): pass\n")
    adapter = RepositorySymbolMemoryAdapter(conn)
    adapter.sync(session_ids={"s"})
    assert adapter.recall("Update the documentation text and json examples", path=root) == []
    assert len(adapter.recall("Fix `text`", path=root)) == 1
    assert len(adapter.recall("Fix encode()", path=root)) == 1
