"""Open the packaged Sessions dashboard against two synthetic SQLite publications."""

import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import UTC, datetime
from importlib.metadata import distribution
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from reflect.store.migrate import migrate
from reflect.store.rollups import rebuild_rollups
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot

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
            """INSERT INTO steps(id,session_id,seq,type,summary,started_at,created_at,updated_at)
                        VALUES('span','transport-12345678',1,'runtime_span','code_mode.grpc.stream',?1,?1,?1)""",
            ("2026-02-02T08:00:00+00:00",),
        )
        rebuild_rollups(conn)
        mark_snapshot(conn, ready=True)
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
            with httpx.Client(base_url=url, trust_env=False) as client:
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


def test_installed_sessions(dashboard):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(timezone_id="UTC", locale="en-US")
        page.clock.set_fixed_time(datetime(2026, 2, 4, 12, tzinfo=UTC))
        page.route("https://**", lambda route: route.abort())
        # Observe the opening render before allowing the dashboard's first real status poll.
        held_status = []
        page.route("**/api/status", lambda route: held_status.append(route), times=1)
        with page.expect_response(
            lambda response: urlsplit(response.url).path == "/api/data"
        ) as first:
            page.goto(f"{dashboard}/?{SCOPE}")
        assert first.value.headers["x-reflect-publication"] == "stale"
        heading = page.locator("#sb-list-head")
        expect(heading).to_contain_text("cached sessions")
        ledger = page.locator("#sb-list")
        resumed = ledger.get_by_role("button", name="Resumed conversation", exact=True)
        expect(resumed).to_have_count(0)
        held_status[0].continue_()

        expect(heading).to_have_text("Showing 50 of 59 sessions", timeout=30_000)
        first_row = ledger.get_by_role("row").nth(1)
        expect(first_row.get_by_role("button", name="Resumed conversation")).to_be_visible()
        expect(first_row.get_by_role("cell", name=re.compile(r"^Today,"))).to_be_visible()
        expect(page.locator('#sb-agent-pills [data-agent="codex"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        assert parse_qs(urlsplit(page.url).query)["agents"] == ["codex"]
        expect(ledger.get_by_text("Other agent conversation")).to_have_count(0)

        parent = ledger.get_by_role("row", name=re.compile("Original investigation"))
        child = ledger.get_by_role("button", name="Reviewer · Finch")
        expect(parent).to_contain_text("Parent shown for context")
        expect(child).to_have_count(0)
        parent.get_by_role("button", name=re.compile("Show 1 child session")).click()
        expect(
            parent.locator("xpath=following-sibling::tr[1]").get_by_role(
                "button", name="Reviewer · Finch"
            )
        ).to_be_visible()
        parent.get_by_role("button", name=re.compile("Hide 1 child session")).click()
        expect(child).to_have_count(0)

        transports = ledger.locator("details").filter(has_text="Tool transport traces (1)")
        trace = transports.locator('[data-session-id="transport-12345678"]')
        expect(trace).to_be_hidden()
        transports.locator("summary").click()
        expect(trace).to_have_text("Codex tool transport · 12345678")
        expect(trace).to_be_visible()
        browser.close()
