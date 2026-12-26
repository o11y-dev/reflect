from contextlib import closing

from reflect.dashboard_session_sections import load_session_section
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def test_sections_read_only_their_canonical_evidence(tmp_path):
    db_path = tmp_path / "reflect.db"
    with closing(connect_sqlite(db_path)) as db:
        migrate(db)
        db.execute("INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('one','2026-01-01','t','t')")
        for i in range(105):
            db.execute("INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES(?,'one',?,'prompt','2026-01-01','t','t')", (str(i), i))
            db.execute("INSERT INTO conversation_facts(id,step_id,session_id,kind,role,content_preview_redacted,created_at,updated_at) VALUES(?,?,'one','prompt','user',?,'t','t')", (str(i), str(i), f"Recorded request {i}"))
        mark_snapshot(db, ready=True)
    section = load_session_section(db_path, "one", "evidence")
    assert len(section["data"]["events"]) == 100
    assert section["data"]["truncated"]
    assert section["data"]["events"][0]["content"] == "Recorded request 0"
    summary = load_session_section(db_path, "one", "summary")["data"]
    assert summary["session_count"] == 1
    assert summary["estimated_cost_usd"] is None
    assert load_session_section(db_path, "one", "changes")["data"]["items"] == []
    assert load_session_section(db_path, "one", "execution")["data"]["invocations"] == []
