import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from reflect.history.indexer import HistoryIndexer
from reflect.history.models import HistorySource
from reflect.history.store import HistoryStore


def record(text, role="user", channel=None):
    return {"type": "response_item", "timestamp": datetime.now(UTC).isoformat(),
            "payload": {"type": "message", "role": role, "channel": channel,
                        "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}]}}


def write(path, rows, mode="w"):
    with path.open(mode) as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def opencode_fixture(tmp_path):
    import sqlite3

    path = tmp_path / 'native.db'
    with sqlite3.connect(path) as db:
        db.executescript('''PRAGMA journal_mode=WAL;
            CREATE TABLE session(id TEXT PRIMARY KEY,parent_id,directory,title,time_created,time_updated);
            CREATE TABLE message(id TEXT PRIMARY KEY,session_id,time_created,data);
            CREATE TABLE part(id TEXT PRIMARY KEY,message_id,session_id,time_created,data);''')
        db.execute("INSERT INTO session VALUES('one',NULL,?,'Example',1,2)", (str(tmp_path),))
        now = int(datetime.now(UTC).timestamp() * 1000)
        for index in range(3):
            db.execute("INSERT INTO message VALUES(?,?,?,?)", (f'm{index}', 'one', now + index, '{"role":"user"}'))
            db.execute("INSERT INTO part VALUES(?,?,?,?,?)", (f'p{index}', f'm{index}', 'one', now + index,
                       json.dumps({'type': 'text', 'text': f'Old turn {index}'})))
    source = HistorySource('opencode', 'one', path, str(tmp_path), updated_at='1970-01-01T00:00:00.002000+00:00')
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    return source, store


def update_opencode(source, prefix, revision):
    import sqlite3

    with sqlite3.connect(source.path) as db:
        for index in range(3):
            db.execute('UPDATE part SET data=? WHERE id=?',
                       (json.dumps({'type': 'text', 'text': f'{prefix} turn {index}'}), f'p{index}'))
        db.execute('UPDATE session SET time_updated=?', (revision,))


def test_codex_append_restart_unchanged_and_partial_line(tmp_path):
    path = tmp_path / "rollout-one.jsonl"
    rows = [record(f"Fictional turn number {i}") for i in range(25)]
    write(path, rows)
    source = HistorySource("codex", "one", path, str(tmp_path))
    store = HistoryStore(tmp_path / "unavailable-analytics.db")
    store.configure(str(tmp_path), include_content=True)
    indexer = HistoryIndexer(store, batch_records=7)
    first = indexer.sync_source(source)
    assert first["records"] == 7 and not first["complete"]
    indexer.close()
    indexer = HistoryIndexer(store, batch_records=7)
    while not indexer.sync_source(source)["complete"]:
        pass
    page = store.messages(str(tmp_path), source.id)
    assert [m["content"] for m in page["messages"]] == [f"Fictional turn number {i}" for i in range(25)]
    revision = page["revision"]
    unchanged = indexer.sync_source(source)
    assert unchanged["records"] == unchanged["bytes_read"] == 0
    assert store.messages(str(tmp_path), source.id)["revision"] == revision
    write(path, [record("Appended correction")], "a")
    appended = indexer.sync_source(source)
    assert appended["records"] == 1
    assert store.messages(str(tmp_path), source.id)["messages"][-1]["content"] == "Appended correction"
    partial = json.dumps(record("Completed partial turn"))
    with path.open("a") as stream:
        stream.write(partial[:50])
    indexer.sync_source(source)
    assert len(store.messages(str(tmp_path), source.id)["messages"]) == 26
    with path.open("a") as stream:
        stream.write(partial[50:] + "\n")
    indexer.sync_source(source)
    assert len(store.messages(str(tmp_path), source.id)["messages"]) == 27
    indexer.close()


def test_rewrite_atomic_and_hidden_records_excluded(tmp_path):
    path = tmp_path / "one.jsonl"
    write(path, [record("Old visible conversation")])
    source = HistorySource("codex", "one", path, str(tmp_path))
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    indexer = HistoryIndexer(store, batch_records=2)
    indexer.sync_source(source)
    replacement = tmp_path / "replacement"
    write(replacement, [record("New conversation"), record("private reasoning", "assistant", "analysis"),
                        record("developer instruction", "developer"), record("New answer", "assistant", "final")])
    replacement.replace(path)
    assert not indexer.sync_source(source)["complete"]
    assert store.messages(str(tmp_path), source.id)["messages"][0]["content"] == "Old visible conversation"
    while not indexer.sync_source(source)["complete"]:
        pass
    assert [m["content"] for m in store.messages(str(tmp_path), source.id)["messages"]] == ["New conversation", "New answer"]
    assert not store.search(str(tmp_path), "private")["matches"]
    indexer.close()


def test_rotation_during_projection_keeps_the_previous_revision(tmp_path, monkeypatch):
    path = tmp_path / 'one.jsonl'
    write(path, [record('Old readable conversation')])
    source = HistorySource('codex', 'one', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    indexer = HistoryIndexer(store)
    indexer.sync_source(source)
    revision = store.messages(str(tmp_path), source.id)['revision']
    write(path, [record('Uncommitted append')], 'a')
    original = indexer.project

    def rotate(*args):
        replacement = tmp_path / 'replacement'
        write(replacement, [record('Replacement conversation')])
        replacement.replace(path)
        return original(*args)

    monkeypatch.setattr(indexer, 'project', rotate)
    assert indexer.sync_source(source)['discarded']
    assert store.messages(str(tmp_path), source.id)['revision'] == revision
    monkeypatch.setattr(indexer, 'project', original)
    assert indexer.sync_source(source)['complete']
    assert [m['content'] for m in store.messages(str(tmp_path), source.id)['messages']] == ['Replacement conversation']
    indexer.close()


def test_metadata_mode_never_projects_content(tmp_path, monkeypatch):
    path = tmp_path / "one.jsonl"
    write(path, [record("not consented")])
    source = HistorySource("codex", "one", path, str(tmp_path))
    store = HistoryStore(tmp_path / "absent.db")
    indexer = HistoryIndexer(store)
    monkeypatch.setattr(indexer, "project", lambda *_: (_ for _ in ()).throw(AssertionError("content projection without consent")))
    result = indexer.sync_source(source)
    assert result["records"] == 0
    assert store.sessions(str(tmp_path))["sessions"][0]["availability"] == "metadata-only"
    indexer.close()


def test_revoked_consent_during_decode_cannot_publish(tmp_path, monkeypatch):
    path = tmp_path / "one.jsonl"
    write(path, [record("should never publish")])
    source = HistorySource("codex", "one", path, str(tmp_path))
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    indexer = HistoryIndexer(store)
    project = indexer.project

    def revoke(*args):
        result = project(*args)
        store.configure(str(tmp_path), include_content=False)
        return result

    monkeypatch.setattr(indexer, "project", revoke)
    assert indexer.sync_source(source)["discarded"]
    assert not store.search(str(tmp_path), "publish")["matches"]
    indexer.close()


def test_parent_identity_and_unknown_times_remain_source_backed(tmp_path):
    path = tmp_path / "one.jsonl"
    row = record("Untimed message")
    row.pop("timestamp")
    write(path, [row])
    source = HistorySource("codex", "child", path, str(tmp_path), parent_id="codex:parent")
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store) as indexer:
        indexer.sync_source(source)
    result = store.messages(str(tmp_path), source.id)
    assert result["parent_id"] == "codex:parent"
    assert result["messages"][0]["timestamp"] is None
    assert replace(source, native_id="other").id != source.id


def test_all_jsonl_providers_share_incremental_projection(tmp_path):
    fixtures = {
        "claude": [{"type": "user", "message": {"content": "Provider question"}},
                   {"type": "assistant", "message": {"content": [{"type": "text", "text": "Provider answer"}]}}],
        "copilot": [{"type": "user.message", "data": {"content": "Provider question"}},
                    {"type": "assistant.message", "data": {"content": "Provider answer"}}],
        "cursor": [{"role": "user", "message": {"content": "Provider question"}},
                   {"role": "assistant", "message": {"content": "Provider answer"}}],
    }
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_records=1) as indexer:
        for agent, rows in fixtures.items():
            path = tmp_path / f"{agent}.jsonl"
            write(path, rows)
            source = HistorySource(agent, agent, path, str(tmp_path))
            while not indexer.sync_source(source)["complete"]:
                pass
            assert [m["content"] for m in store.messages(str(tmp_path), source.id)["messages"]] == ["Provider question", "Provider answer"]
            assert indexer.sync_source(source)["records"] == 0


def test_compressed_codex_restart_and_malformed_input(tmp_path):
    from backports import zstd

    path = tmp_path / "one.jsonl.zst"
    path.write_bytes(zstd.compress(b"invalid json\n" + b"\n".join(json.dumps(record(f"Turn {i}")).encode() for i in range(8)) + b"\n"))
    source = HistorySource("codex", "compressed", path, str(tmp_path))
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_records=3) as indexer:
        assert not indexer.sync_source(source)["complete"]
    with HistoryIndexer(store, batch_records=3) as indexer:
        while not indexer.sync_source(source)["complete"]:
            pass
        assert indexer.sync_source(source)["records"] == 0
    result = store.messages(str(tmp_path), source.id)
    assert [m["content"] for m in result["messages"]] == [f"Turn {i}" for i in range(8)]
    assert result["availability"] == "partial"


def test_gemini_json_streaming_replacement_and_resume(tmp_path):
    path = tmp_path / "session-one.json"
    path.write_text(json.dumps({"sessionId": "one", "messages": [
        {"type": "user", "content": f"Historical Gemini turn {i}"} for i in range(7)]}))
    source = HistorySource("gemini", "one", path, str(tmp_path))
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_records=3) as indexer:
        assert indexer.sync_source(source)["records"] == 3
    with HistoryIndexer(store, batch_records=3) as indexer:
        while not indexer.sync_source(source)["complete"]:
            pass
        assert indexer.sync_source(source)["records"] == 0
        assert len(store.messages(str(tmp_path), source.id)["messages"]) == 7
        path.write_text(json.dumps({"messages": [{"type": "user", "content": "Replacement JSON message"}]}))
        indexer.sync_source(source)
        assert store.messages(str(tmp_path), source.id)["messages"][0]["content"] == "Replacement JSON message"


def test_opencode_sqlite_batches_and_wal_updates(tmp_path):
    import sqlite3
    from datetime import UTC, datetime

    path = tmp_path / "opencode.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE session(id TEXT PRIMARY KEY,parent_id,directory,title,time_created,time_updated);
            CREATE TABLE message(id TEXT PRIMARY KEY,session_id,time_created,data);
            CREATE TABLE part(id TEXT PRIMARY KEY,message_id,session_id,time_created,data);
            CREATE INDEX message_session ON message(session_id,time_created,id);
            CREATE INDEX part_message ON part(message_id,time_created,id);
        """)
        db.execute("INSERT INTO session VALUES('one',NULL,?,'Example',1,2)", (str(tmp_path),))
        base = int(datetime.now(UTC).timestamp() * 1000)
        for i in range(7):
            db.execute("INSERT INTO message VALUES(?,?,?,?)", (f"m{i}", "one", base + i, '{"role":"user"}'))
            db.execute("INSERT INTO part VALUES(?,?,?,?,?)", (f"p{i}", f"m{i}", "one", base + i, json.dumps({"type": "text", "text": f"SQLite turn {i}"})))
    source = HistorySource("opencode", "one", path, str(tmp_path), updated_at="1970-01-01T00:00:00.002000+00:00")
    store = HistoryStore(tmp_path / "absent.db")
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_records=3) as indexer:
        assert not indexer.sync_source(source)["complete"]
    with HistoryIndexer(store, batch_records=3) as indexer:
        while not indexer.sync_source(source)["complete"]:
            pass
        assert len(store.messages(str(tmp_path), source.id)["messages"]) == 7
        assert indexer.sync_source(source)["records"] == 0
        with sqlite3.connect(path) as db:
            db.execute("UPDATE part SET data=? WHERE id='p0'", (json.dumps({"type": "text", "text": "Corrected SQLite turn"}),))
            db.execute("UPDATE session SET time_updated=3")
        source = replace(source, updated_at="1970-01-01T00:00:00.003000+00:00")
        while not indexer.sync_source(source)["complete"]:
            pass
        assert store.messages(str(tmp_path), source.id)["messages"][0]["content"] == "Corrected SQLite turn"


def test_native_preview_limit_is_reported_without_false_full_content(tmp_path):
    path = tmp_path / 'one.jsonl'
    write(path, [record('Captured detail. ' * 3000)])
    source = HistorySource('codex', 'one', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store) as indexer:
        indexer.sync_source(source)
    message = store.messages(str(tmp_path), source.id)['messages'][0]
    assert len(message['content']) == 20_000
    assert message['truncated'], 'bounded native previews must never be presented as complete source text'


@pytest.mark.parametrize('unterminated', [False, True])
def test_gemini_single_huge_item_yields_before_materialization(tmp_path, unterminated):
    path = tmp_path / 'session-large.json'
    if unterminated:
        path.write_text('{"messages":[{"type":"user","content":"' + 'x' * 8_000_000)
    else:
        path.write_text(json.dumps({'messages': [{'type': 'user', 'content': 'x' * 8_000_000}]}))
    source = HistorySource('gemini', 'large', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_bytes=1024, batch_records=1) as indexer:
        result = indexer.sync_source(source)
    assert result['bytes_read'] <= 4096, 'one scalar must not bypass the bounded native-read batch'
    assert not result['complete']


def test_gemini_oversized_item_skip_survives_restart_and_preserves_neighbors(tmp_path):
    path = tmp_path / 'session-large.json'
    path.write_text(json.dumps({'messages': [{'type': 'user', 'content': 'Before oversized record'},
                                            {'type': 'gemini', 'content': 'x' * 1_000_000},
                                            {'type': 'user', 'content': 'After oversized record'}]}))
    source = HistorySource('gemini', 'large', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    with HistoryIndexer(store, batch_bytes=32768) as indexer:
        indexer.sync_source(source)
    with HistoryIndexer(store, batch_bytes=32768) as indexer:
        for _ in range(100):
            result = indexer.sync_source(source)
            assert result['bytes_read'] <= 4 * 32768
            if result['complete']:
                break
        else:
            pytest.fail('bounded JSON scan failed to resume across a large skipped item')
    page = store.messages(str(tmp_path), source.id)
    assert [row['content'] for row in page['messages']] == ['Before oversized record', 'After oversized record']
    assert page['availability'] == 'partial'


@pytest.mark.parametrize('native_clock', [None, '9999-01-01T00:00:00Z'])
def test_fallback_retention_survives_tool_consent_rewrite_and_restart(tmp_path, monkeypatch, native_clock):
    from datetime import UTC, datetime

    import reflect.history.store as store_module

    class OldClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2000, 1, 1, tzinfo=UTC)

    path = tmp_path / 'retention.jsonl'
    row = record('Previously captured parser decision')
    if native_clock is None:
        row.pop('timestamp')
    else:
        row['timestamp'] = native_clock
    write(path, [row])
    source = HistorySource('codex', 'retention', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True, retention_days=1)
    with monkeypatch.context() as clock:
        clock.setattr(store_module, 'datetime', OldClock)
        with HistoryIndexer(store) as indexer:
            assert indexer.sync_source(source)['complete']
    assert store.retain() == 1
    store.configure(str(tmp_path), include_content=True, include_tools=True, retention_days=1)
    with HistoryIndexer(store) as indexer:
        assert indexer.sync_source(source)['complete']
    assert not store.search(str(tmp_path), 'parser')['matches']
    replacement = tmp_path / 'replacement.jsonl'
    write(replacement, [row])
    replacement.replace(path)
    with HistoryIndexer(store) as indexer:
        assert indexer.sync_source(source)['complete']
    assert not store.search(str(tmp_path), 'parser')['matches']


def test_opencode_wal_revision_change_cannot_publish_a_mixed_edition(tmp_path):
    source, store = opencode_fixture(tmp_path)
    expected = [f'New turn {index}' for index in range(3)]
    with HistoryIndexer(store, batch_records=1) as indexer:
        assert not indexer.sync_source(source)['complete']
        update_opencode(source, 'New', 3)
        for _ in range(10):
            result = indexer.sync_source(source)
            observed = [row['content'] for row in store.messages(str(tmp_path), source.id)['messages']]
            assert observed in (['Old turn 0'], expected), 'only a coherent old or new edition may be cited'
            if result['complete']:
                break
        assert observed == expected
        assert indexer.sync_source(source)['unchanged']


def test_opencode_change_during_projection_preserves_published_revision(tmp_path, monkeypatch):
    source, store = opencode_fixture(tmp_path)
    with HistoryIndexer(store) as indexer:
        assert indexer.sync_source(source)['complete']
        previous = store.messages(str(tmp_path), source.id)['revision']
        update_opencode(source, 'Intermediate', 3)
        source = replace(source, updated_at='1970-01-01T00:00:00.003000+00:00')
        original = indexer.project

        def write_during_projection(*args):
            result = original(*args)
            update_opencode(source, 'New', 4)
            return result

        monkeypatch.setattr(indexer, 'project', write_during_projection)
        result = indexer.sync_source(source)
        assert result.get('discarded') and result.get('retry')
        assert store.messages(str(tmp_path), source.id)['revision'] == previous


def test_gemini_framing_preserves_escaped_unicode_and_skips_wrong_shapes(tmp_path):
    path = tmp_path / 'session-one.json'
    texts = ['Quoted " braces }][ and Unicode 界', 'A later captured answer']
    path.write_text(json.dumps({'messages': [{'type': 'user', 'content': texts[0]},
                                            1, 'not a message', ['nested'], None,
                                            {'type': 'gemini', 'content': texts[1]}]}, ensure_ascii=False))
    source = HistorySource('gemini', 'one', path, str(tmp_path))
    store = HistoryStore(tmp_path / 'absent.db')
    store.configure(str(tmp_path), include_content=True)
    for _ in range(10):
        # Restart every batch: checkpoints contain byte structure, never raw text.
        with HistoryIndexer(store, batch_bytes=512, batch_records=2) as indexer:
            result = indexer.sync_source(source)
        assert texts[0] not in json.dumps(store.source_state(source))
        if result['complete']:
            break
    assert result['complete']
    page = store.messages(str(tmp_path), source.id)
    assert [row['content'] for row in page['messages']] == texts
    assert page['availability'] == 'partial'
