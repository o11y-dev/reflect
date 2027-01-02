"""Upgrade retained project assignments without replaying native sources."""

import hashlib
import json
import subprocess
from contextlib import closing
from unittest.mock import patch

import pytest
from test_git_activity import add_call
from test_workspace_identity import _insert_session, _insert_step

from reflect.preparation_pipeline import prepare_sql_report_db, prepare_usage_db
from reflect.store.invocations import refresh_invocations
from reflect.store.migrate import load_migrations, migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.sqlite import connect_sqlite
from reflect.store.workspaces import WorkspaceIdentity, WorkspaceStore
from tests.schema_contract import LATEST_SCHEMA_VERSION

NOW = "2026-12-01T10:00:00+00:00"


def previous_store(conn, root):
    previous = [item for item in load_migrations() if item.version <= 74]
    with patch("reflect.store.migrate.load_migrations", return_value=previous):
        migrate(conn)
    store = WorkspaceStore(conn)
    old, _ = store.upsert(WorkspaceIdentity(str(root / "later"), "later", "cwd", 0.8), NOW)
    kept, _ = store.upsert(WorkspaceIdentity(str(root / "kept"), "kept", "cwd", 0.8), NOW)
    for sid in ("a", "b", "c", "z"):
        _insert_session(conn, sid, NOW)
        conn.execute("UPDATE sessions SET workspace_id=? WHERE id=?", (kept if sid == "z" else old, sid))
        entry = root / ("kept" if sid == "z" else "entry")
        _insert_step(conn, sid, sid + "0", 0, NOW, {"gen_ai.client.cwd": str(entry)})
        _insert_step(conn, sid, sid + "1", 1, NOW, {"gen_ai.client.cwd": str(root / "later")})
    conn.execute("""INSERT INTO source_ingestion_state
        (source_id,source_type,size_bytes,modified_ns,updated_at)
        VALUES('owned-fixture','native_session',100,42,'frozen')""")
    conn.execute("""INSERT INTO raw_events(id,source_id,source_type,event_type,session_id,
        observed_at,received_at,attrs_json,content_hash,created_at,normalized_status,origin_kind)
        VALUES('retained','owned-fixture','native_session','event','a',?,?,'{"reflect.telemetry.origin":"native_session"}',
               'hash',?,'ok','native_session')""",
        (NOW, NOW, NOW))
    conn.commit()


def roots(conn):
    return dict(conn.execute("SELECT s.id,w.root_path FROM sessions s JOIN workspaces w ON w.id=s.workspace_id"))


def test_upgrade_repairs_assigned_sessions_once_without_touching_intake_or_raw_evidence(tmp_path):
    with closing(connect_sqlite(tmp_path / "store.db")) as conn:
        previous_store(conn, tmp_path)
        raw = conn.execute("SELECT * FROM raw_events").fetchall()
        steps = conn.execute("SELECT id,raw_attrs_json FROM steps ORDER BY id").fetchall()
        checkpoints = conn.execute("SELECT * FROM source_ingestion_state").fetchall()
        assert migrate(conn) == list(range(75, LATEST_SCHEMA_VERSION + 1))
        changed = set()
        assert normalize_pending_raw_events(conn, batch_size=2, changed_session_ids=changed) == {
            "processed": 0, "failed": 0, "skipped": 0,
        }
        assert roots(conn) == {"a": str(tmp_path / "entry"), "b": str(tmp_path / "entry"),
                               "c": str(tmp_path / "entry"), "z": str(tmp_path / "kept")}
        assert changed == {"a", "b", "c"}
        assert conn.execute("SELECT * FROM raw_events").fetchall() == raw
        assert conn.execute("SELECT id,raw_attrs_json FROM steps ORDER BY id").fetchall() == steps
        assert conn.execute("SELECT * FROM source_ingestion_state").fetchall() == checkpoints
        assert conn.execute("SELECT count(*) FROM project_repair_queue").fetchone()[0] == 0
        assert migrate(conn) == []
        statements = []
        conn.set_trace_callback(statements.append)
        normalize_pending_raw_events(conn)
        conn.set_trace_callback(None)
        assert not any("SELECT raw_attrs_json FROM steps" in sql for sql in statements)


def test_interrupted_repair_keeps_committed_batches_and_resumes_remaining_sessions(tmp_path):
    with closing(connect_sqlite(tmp_path / "store.db")) as conn:
        previous_store(conn, tmp_path)
        assert migrate(conn) == list(range(75, LATEST_SCHEMA_VERSION + 1))
        batches = 0

        def interrupt(message):
            nonlocal batches
            if message.startswith("Repairing project attribution"):
                batches += 1
                if batches == 2:
                    raise RuntimeError("interrupted fixture")

        with pytest.raises(RuntimeError, match="interrupted fixture"):
            normalize_pending_raw_events(conn, batch_size=2, progress=interrupt)
        assert roots(conn)["a"] == roots(conn)["b"] == str(tmp_path / "entry")
        assert roots(conn)["c"] == str(tmp_path / "later")
        assert [row[0] for row in conn.execute("SELECT session_id FROM project_repair_queue ORDER BY session_id")] == ["c", "z"]
        normalize_pending_raw_events(conn, batch_size=1)
        assert roots(conn)["c"] == str(tmp_path / "entry")
        assert conn.execute("SELECT count(*) FROM project_repair_queue").fetchone()[0] == 0


@pytest.mark.parametrize("prepare", [prepare_usage_db, prepare_sql_report_db])
def test_refresh_repairs_saved_projects_with_native_ingestion_disabled(tmp_path, prepare):
    db = tmp_path / "refresh.db"
    with closing(connect_sqlite(db)) as conn:
        previous_store(conn, tmp_path)
    prepare(db, otlp_traces=None, include_native_sessions=False)
    with closing(connect_sqlite(db)) as conn:
        assert roots(conn)["a"] == str(tmp_path / "entry")
        assert conn.execute("SELECT size_bytes,modified_ns FROM source_ingestion_state").fetchone() == (100, 42)


def test_upgrade_corrects_a_stale_commit_repository_without_moving_its_primary_project(tmp_path):
    repo = tmp_path / "secondary"
    subprocess.run(["git", "init", "-q", "--template=", str(repo)], check=True)
    git = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.test",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "commit", "--allow-empty", "-qm", "fixture"], check=True)
    sha = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    directory = repo / "subfolder"
    directory.mkdir()
    with closing(connect_sqlite(tmp_path / "retained.db")) as conn:
        previous_store(conn, tmp_path)
        add_call(conn, "z", "call2", "git commit -m fixture", result={
            "exit_code": 0, "output": f"[main {sha}] fixture",
        })
        conn.execute("UPDATE tool_calls SET input_preview_redacted=json_set(input_preview_redacted,'$.workdir',?)", (str(directory),))
        refresh_invocations(conn, {"z"})
        eid = "vcs_" + hashlib.sha256(b"z:call2").hexdigest()[:32]
        old = {"provider": "git", "operation": "commit", "state": "confirmed", "tool_call_id": "call2",
               "artifact_id": sha, "artifact_key": f"{tmp_path / 'kept'}@{sha}",
               "repository": str(tmp_path / "kept"), "observed_at": NOW}
        conn.execute("""INSERT INTO evidence(id,step_id,session_id,kind,raw_json,created_at,updated_at)
            VALUES(?,'call2','z','vcs_operation',?,?,?)""", (eid, json.dumps(old), NOW, NOW))
        conn.commit()
        assert migrate(conn) == list(range(75, LATEST_SCHEMA_VERSION + 1))
        normalize_pending_raw_events(conn)
        fixed = json.loads(conn.execute("SELECT raw_json FROM evidence WHERE id=?", (eid,)).fetchone()[0])
        assert fixed["repository"] == str(repo)
        assert fixed["artifact_key"] == f"{repo}@{sha}"
        assert roots(conn)["z"] == str(tmp_path / "kept")
