import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from click.testing import CliRunner

from reflect.core import main
from reflect.session_diagnostics import diagnose_sessions
from reflect.store.migrate import migrate
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite

NOW = datetime(2026, 11, 22, 16).astimezone()
PUBLISHED = NOW - timedelta(hours=2)


def test_native_day_locates_ids_in_published_default_navigation(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("REFLECT_ANALYSIS_WINDOW_DAYS", "2")
    working = tmp_path / "reflect.db"
    snapshots = PublishedSnapshotStore(working)
    snapshots.directory.mkdir()
    generation = "a" * 32
    snapshots.manifest.write_text(json.dumps({
        "generation": generation, "completed_at": PUBLISHED.isoformat(), "source_revision": "test",
    }))
    with closing(connect_sqlite(snapshots.directory / (generation + ".db"))) as conn:
        migrate(conn)
        for agent in ("codex", "cursor"):
            conn.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES (?,?,?,?)",
                         (agent, agent, NOW.isoformat(), NOW.isoformat()))
        def session(sid, age, *, agent="codex", parent=None, kind="conversation_event"):
            ts = (NOW - age).isoformat()
            conn.execute("""
                INSERT INTO sessions(id,agent_id,started_at,created_at,updated_at,parent_session_id)
                VALUES (?,?,?,?,?,?)""", (sid, agent, ts, ts, ts, parent))
            conn.execute("""
                INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at)
                VALUES (?,?,1,?,?,?,?)""", ("step-" + sid, sid, kind, ts, ts, ts))
        session("outside", timedelta(days=3))
        session("visible-parent", timedelta(days=4))
        session("nested", timedelta(hours=1), parent="visible-parent")
        session("visible", timedelta(hours=1))
        session("transport", timedelta(hours=1), kind="runtime_span")
        conn.execute("UPDATE steps SET summary='code_mode.grpc.call' WHERE session_id='transport'")
        # Some historical imports contain a dangling parent id.
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")
        session("orphan", timedelta(hours=1), parent="absent-parent")
        session("memory", timedelta(hours=1), kind="memory_event")
        session("different-agent", timedelta(hours=1), agent="cursor")
        session("paginated", timedelta(days=1))
        for i in range(50):
            session(f"cursor-{i}", timedelta(hours=5), agent="cursor")
        conn.commit()

    with closing(sqlite3.connect(tmp_path / "state_5.sqlite")) as conn, conn:
        conn.execute("CREATE TABLE threads(id, created_at, updated_at)")
        for sid in ("outside", "visible-parent", "nested", "visible", "memory", "different-agent",
                    "paginated", "missing", "after", "yesterday", "transport", "orphan"):
            created = NOW if sid == "after" else NOW - timedelta(days=8)
            updated = NOW if sid != "yesterday" else NOW - timedelta(days=1)
            conn.execute("INSERT INTO threads VALUES (?,?,?)", (sid, int(created.timestamp()), int(updated.timestamp())))
    rollout = tmp_path / "sessions" / NOW.strftime("%Y/%m/%d") / "rollout-test.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(json.dumps({
        "type": "session_meta", "timestamp": PUBLISHED.isoformat(), "payload": {"id": "rollout-only"},
    }) + "\n")
    before = set(snapshots.directory.iterdir())
    result = diagnose_sessions(working, "codex", NOW.date(), now=NOW)
    assert set(snapshots.directory.iterdir()) == before
    assert not working.exists()
    rows = {row["session_id"]: row for row in result["sessions"]}
    assert {sid: row["status"] for sid, row in rows.items()} == {
        "visible": "visible", "visible-parent": "visible", "nested": "nested", "paginated": "paginated",
        "after": "created_after_publication", "missing": "missing_from_snapshot",
        "rollout-only": "missing_from_snapshot", "outside": "excluded_from_default_scope",
        "memory": "excluded_from_default_scope", "different-agent": "agent_mismatch",
        "orphan": "visible", "transport": "transport_group",
    }
    assert rows["memory"]["reason"] == "context_only"
    assert rows["outside"]["reason"] == "outside_activity_window"
    assert rows["visible"]["day_activity_after_publication"]
    assert rows["paginated"]["day_activity_after_publication"]
    assert not rows["rollout-only"]["day_activity_after_publication"]
    assert result["publication"]["generation"] == generation
    assert result["native_count"] == sum(result["counts"].values()) == 12
    assert result["dashboard"]["range_days"] == 2
    assert rows["visible-parent"]["navigation_context"] and rows["nested"]["parent_session_id"] == "visible-parent"


def test_cursor_day_uses_metadata_and_timestamped_messages_without_file_mtime(tmp_path, monkeypatch):
    monkeypatch.setenv("CURSOR_HOME", str(tmp_path))
    stamp = int(NOW.timestamp() * 1000)
    chat = tmp_path / "chats" / "project" / "resumed"
    chat.mkdir(parents=True)
    (chat / "meta.json").write_text(json.dumps({"updatedAtMs": stamp}))
    with closing(sqlite3.connect(chat / "store.db")) as conn, conn:
        conn.execute("CREATE TABLE meta(key,value)")
        encoded = json.dumps({"createdAt": stamp - 86400 * 1000, "blobEncryptionKey": "SECRET"})
        conn.execute("INSERT INTO meta VALUES ('0',?)", (encoded.encode().hex(),))
    transcripts = tmp_path / "projects" / "example" / "agent-transcripts"
    transcripts.mkdir(parents=True)
    for sid, ts in [("resumed", NOW), ("transcript-only", NOW), ("previous-day", NOW - timedelta(days=1)), ("undated", None)]:
        (transcripts / f"{sid}.jsonl").write_text(json.dumps({
            "role": "user", "timestamp": ts.isoformat() if ts else None, "message": {"content": "SECRET"},
        }))
    missing = tmp_path / "nested" / "missing.db"
    result = CliRunner().invoke(main, [
        "doctor", "sessions", "--agent", "cursor", "--date", NOW.date().isoformat(), "--db-path", str(missing), "--json",
    ])
    assert result.exit_code == 0, result.output
    assert "SECRET" not in result.output
    data = json.loads(result.output)
    assert data["publication"] is None
    assert data["counts"] == {"no_publication": 2}
    assert data["undated_native_count"] == 1
    assert {row["session_id"]: row["sources"] for row in data["sessions"]} == {
        "resumed": ["chat.updated_at", "transcript.timestamp"], "transcript-only": ["transcript.timestamp"],
    }
    assert not missing.parent.exists()


def test_generation_switch_during_open_retries_current_manifest(tmp_path, monkeypatch):
    from reflect.session_diagnostics import _published_read

    store = PublishedSnapshotStore(tmp_path / "working.db")
    store.directory.mkdir()
    old, new = "a" * 32, "b" * 32
    def publish(generation):
        store.manifest.write_text(json.dumps({
            "generation": generation, "completed_at": PUBLISHED.isoformat(), "source_revision": generation,
        }))
    publish(old)
    with closing(sqlite3.connect(store.directory / (new + ".db"))) as conn:
        conn.execute("CREATE TABLE example(id)")
    connect = sqlite3.connect
    def open_new(*args, **kwargs):
        if old + ".db" in args[0]:
            publish(new)
        return connect(*args, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", open_new)
    with _published_read(store) as (publication, conn):
        assert publication.generation == new
        assert conn.execute("SELECT * FROM example").fetchall() == []
