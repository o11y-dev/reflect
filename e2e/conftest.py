"""Run the installed dashboard against isolated synthetic publications."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from importlib.metadata import distribution
from pathlib import Path

import httpx
import pytest

from reflect.backend_client import API_VERSION
from reflect.backend_runtime import action_store_path
from reflect.store.invocations import refresh_invocations
from reflect.store.migrate import migrate
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot
from reflect.store.user_state import UserStateStore
from reflect.store.user_state_migration import UserStateMigration

SCOPE = "tab=sessions&agents=codex&range=all"
START = "2026-01-01T08:00:00+00:00"
TODAY = "2026-02-04T10:00:00+00:00"


def seed_store(db_path, codex_home):
    # Native Codex display metadata lives outside Reflect's published store.
    codex_home.mkdir()
    with closing(sqlite3.connect(codex_home / "state_5.sqlite")) as native:
        native.execute(
            "CREATE TABLE threads(id TEXT, name TEXT, agent_role TEXT, agent_nickname TEXT)"
        )
        native.execute("INSERT INTO threads VALUES ('child', NULL, 'Reviewer', 'Finch')")
        native.commit()

    with closing(connect_sqlite(db_path)) as conn:
        migrate(conn)
        conn.executemany(
            "INSERT INTO agents(id,name,created_at,updated_at) VALUES (?,?,?,?)",
            [(agent, agent, START, START) for agent in ("codex", "claude")],
        )
        rows = [
            ("resumed", "codex", "Resumed conversation", None, START),
            ("parent", "codex", "Original investigation", None, START),
            ("child", "codex", None, "parent", "2026-02-03T08:00:00+00:00"),
            ("transport-12345678", "codex", None, None, "2026-02-02T08:00:00+00:00"),
            ("other", "claude", "Other agent conversation", None, "2026-02-04T11:00:00+00:00"),
        ]
        rows.extend(
            (f"recent-{i}", "codex", f"Earlier work {i}", None, "2026-02-01T08:00:00+00:00")
            for i in range(55)
        )
        conn.executemany(
            """INSERT INTO sessions(id,agent_id,title,parent_session_id,started_at,created_at,updated_at)
               VALUES(?,?,?,?,?5,?5,?5)""",
            rows,
        )
        conn.execute(
            """INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at)
               VALUES('resumed-prompt','resumed',1,'prompt',?1,?1,?1)""", (TODAY,),
        )
        conn.execute(
            """INSERT INTO conversation_facts(id,step_id,session_id,kind,role,
                      content_preview_redacted,created_at,updated_at)
               VALUES('resumed-prompt','resumed-prompt','resumed','prompt','user',
                      'Resume the synthetic investigation',?1,?1)""", (TODAY,),
        )
        conn.execute(
            """INSERT INTO steps(id,session_id,seq,type,summary,started_at,created_at,updated_at)
                        VALUES('span','transport-12345678',1,'runtime_span','code_mode.grpc.stream',?1,?1,?1)""",
            ("2026-02-02T08:00:00+00:00",),
        )
        conn.execute(
            """INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at)
               VALUES('parallel-checks','parent',1,'tool_call',?1,?1,?1)""", (TODAY,),
        )
        conn.execute(
            """INSERT INTO tool_calls(id,step_id,session_id,logical_call_id,tool_name,status,
                    input_preview_redacted,output_preview_redacted,created_at,updated_at)
               VALUES('parallel-checks','parallel-checks','parent','parallel-checks','exec','ok',?,?,?,?)""",
            ('text(await Promise.all([tools.exec_command({cmd:"pytest"}),tools.exec_command({cmd:"ruff check ."}),'
             'tools.exec_command({cmd:"npm test"})]));',
             json.dumps([{"exit_code": 0, "output": "tests passed"}, {"exit_code": 2, "output": "lint error"}, {}]),
             TODAY, TODAY),
        )
        refresh_invocations(conn, {"parent"})
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
    UserStateMigration(db_path, UserStateStore(action_store_path(db_path))).run()
    PublishedSnapshotStore(db_path, reserve_bytes=0).publish(evidence_revision="first")


@pytest.fixture
def dashboard(tmp_path):
    # Fail if a source checkout or editable installation shadows the wheel.
    packaged_html = Path(distribution("o11y-reflect").locate_file("reflect/data/index.html"))
    assert packaged_html.is_file() and "site-packages" in packaged_html.parts
    db_path = tmp_path / "reflect.db"
    seed_store(db_path, tmp_path / ".codex")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    command = [
        sys.executable,
        "-I",
        "-m",
        "reflect.report_server",
        "--no-open-browser",
        "--db-path",
        str(db_path),
        "--port",
        str(port),
    ]
    with subprocess.Popen(
        command, cwd=tmp_path, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    ) as server:
        try:
            # Prime the real response cache for this exact scope before publishing new evidence.
            with httpx.Client(base_url=url, trust_env=False, headers={"X-Reflect-API-Version": str(API_VERSION)}) as client:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    assert server.poll() is None, f"Report server exited with {server.returncode}"
                    try:
                        if not client.cookies:
                            index = client.get("/")
                            index.raise_for_status()
                            assert index.content == packaged_html.read_bytes()
                        response = client.get(f"/api/data?{SCOPE}")
                    except httpx.ConnectError:
                        pass
                    else:
                        if response.status_code != 503:
                            response.raise_for_status()
                            assert response.json()["session_list_total"] == 59
                            break
                    time.sleep(0.1)
                else:
                    pytest.fail("The first Sessions publication did not become readable")

            with closing(connect_sqlite(db_path)) as conn:
                conn.execute("UPDATE sessions SET last_observed_at=? WHERE id='resumed'", (TODAY,))
                mark_snapshot(conn, ready=True)
            PublishedSnapshotStore(db_path, reserve_bytes=0).publish(evidence_revision="resumed")
            yield url
        finally:
            server.terminate()
            server.wait(timeout=15)
