import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from reflect.background_agents import BackgroundAgents
from reflect.history.earlier import earlier_work
from reflect.history.models import HistoryMessage, HistorySource, PolicyChanged, StaleRevision
from reflect.history.store import HistoryStore


def test_earlier_work_exact_scope_and_chronology(tmp_path):
    store = HistoryStore(tmp_path / "absent.db")
    root = str(tmp_path)
    store.configure(root, include_content=True)
    other = tmp_path / "elsewhere"
    other.mkdir()
    store.configure(str(other), include_content=True)
    start = datetime.now(UTC) - timedelta(hours=2)

    def save(name, messages, *, workspace=root, parent="", agent="codex"):
        src = HistorySource(agent, name, tmp_path / name, workspace, parent_id=parent)
        store.publish(
            src,
            [
                HistoryMessage(
                    i, role, text, (start + timedelta(seconds=ts)).isoformat() if ts else None
                )
                for i, (ts, role, text) in enumerate(messages)
            ],
            checkpoint={},
            epoch=store.policy(workspace).epoch,
            replace=True,
        )
        return src.id

    old = [
        (1, "user", "Inspect OPS-42"),
        (2, "assistant", "First thought"),
        (3, "assistant", "Earlier proposal"),
        (4, "user", "Check the other path"),
        (5, "assistant", "Revised answer"),
        (20, "user", "Future correction"),
    ]
    past = save("prior", old, agent="claude")
    request = "Continue OPS-42"
    current = save(
        "now",
        [
            (6, "user", "Hello"),
            (7, "assistant", "How?"),
            (10, "user", request),
            (11, "assistant", "Not earlier"),
        ],
    )
    for name, q, end in [
        ("similar", "Check OPS-420", 9),
        ("duplicate", request, 9),
        ("ambiguous", "OPS-42 and OPS-55", 9),
        ("future", "Inspect OPS-42", 11),
        ("untimed", "Inspect OPS-42", None),
        ("tie", "Check OPS-42", 10),
    ]:
        save(name, [(8, "user", q), (end, "assistant", "wrong")])
    for kwargs in ({"parent": "parent"}, {"workspace": str(other)}):
        save(
            "other" + str(len(kwargs)) + next(iter(kwargs)),
            [(8, "user", "Inspect OPS-42"), (9, "assistant", "wrong")],
            **kwargs,
        )
    with store.open() as db:
        result = earlier_work(db, root, current)
        assert result["status"] == "found"
        (match,) = result["matches"]
        assert match["ticket"] == "OPS-42" and match["request_ordinal"] == 2
        assert match["session_id"] == past and match["revision"]
        assert match["reply"]["content"] == "Earlier proposal"
        assert [m["ordinal"] for m in match["followups"]] == [3, 4]
        summary = earlier_work(db, root, current, status_only=True)
        assert summary["status"] == "found" and not summary["matches"]
        assert "Future" not in str(result)
        assert not earlier_work(db, root, current, ordinal=0)["matches"]
        with pytest.raises(StaleRevision):
            earlier_work(db, root, current, revision="changed")
    save("prior", [(1, "user", "Check OPS-42")], agent="claude")
    with store.open() as db:
        assert earlier_work(db, root, current)["status"] == "no_match"
    store.configure(root, include_content=False)
    with store.open() as db:
        assert earlier_work(db, root, current)["status"] == "metadata_only"
    assert not store.db_path.exists()


def test_earlier_rechecks_retention_without_waiting_for_expiry_job(tmp_path):
    store = HistoryStore(tmp_path / "private.db")
    root = str(tmp_path)
    policy = store.configure(root, include_content=True)
    start = datetime.now(UTC) - timedelta(hours=1)
    for name, text, offset in (("old", "Inspect DEMO-22", 0), ("new", "Resume DEMO-22", 5)):
        src = HistorySource("cursor", name, tmp_path / name, root)
        store.publish(
            src,
            [
                HistoryMessage(0, "user", text, (start + timedelta(seconds=offset)).isoformat()),
                HistoryMessage(
                    1,
                    "assistant",
                    "Check settings",
                    (start + timedelta(seconds=offset + 1)).isoformat(),
                ),
            ],
            epoch=policy.epoch,
            checkpoint={},
        )
    with store.open() as db:
        (match,) = earlier_work(db, root, "cursor:new")["matches"]
        assert "history_ordinal=1" in match["dashboard_link"]
        assert match["revision"] in match["dashboard_link"]
        db.execute("UPDATE messages SET indexed_at='2000-01-01' WHERE session_id='cursor:old'")
        assert not earlier_work(db, root, "cursor:new")["matches"]
        assert earlier_work(db, root, "cursor:new", status_only=True)["status"] == "no_match"


def test_read_snapshot_is_read_only_and_discards_results_on_policy_change(tmp_path):
    store = HistoryStore(tmp_path / "test.db")
    root = str(tmp_path)
    store.configure(root, include_content=True)
    with pytest.raises(PolicyChanged), store.read_snapshot(root) as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM sources")
        store.configure(root, include_content=True, retention_days=120)


def test_ticket_lookup_batches_candidates_and_orders_by_reply(tmp_path):
    store = HistoryStore(tmp_path / "absent.db")
    root = str(tmp_path)
    policy = store.configure(root, include_content=True)
    start = datetime.now(UTC) - timedelta(hours=1)
    for i in range(65):
        src = HistorySource("codex", f"s{i}", tmp_path / str(i), root)
        request = (start + timedelta(seconds=i)).isoformat()
        reply = (start + timedelta(seconds=135 - i)).isoformat()
        if i == 64:
            request = (start + timedelta(seconds=200)).isoformat()
        store.publish(
            src,
            [
                HistoryMessage(0, "user", f"Check OPS-12 step {i}", request),
                HistoryMessage(1, "assistant", "Answer", reply),
            ],
            checkpoint={},
            epoch=policy.epoch,
        )
    with store.read_snapshot(root) as db:
        queries = []
        db.set_trace_callback(queries.append)
        (match,) = earlier_work(db, root, src.id)["matches"]
        assert match["session_id"] == "codex:s0"
        assert sum(q.lstrip().upper().startswith("SELECT") for q in queries) <= 6


def test_large_conversation_can_target_a_request_outside_the_recent_window(tmp_path):
    store = HistoryStore(tmp_path / "absent.db")
    root = str(tmp_path)
    policy = store.configure(root, include_content=True)
    start = datetime.now(UTC) - timedelta(hours=1)

    def publish(name, turns, offset):
        src = HistorySource("codex", name, tmp_path / name, root)
        store.publish(
            src,
            [
                HistoryMessage(i, role, text, (start + timedelta(seconds=offset + i)).isoformat())
                for i, (role, text) in enumerate(turns)
            ],
            checkpoint={},
            epoch=policy.epoch,
        )
        return src.id

    reply = "This is the earlier response. " * 32
    publish("prior", [("user", "Investigate DEMO-12"), ("assistant", reply)], 0)
    current = publish("large", [("user", "Resume DEMO-12")] + [("user", "Continue")] * 256, 5)
    with store.open() as db:
        recent = earlier_work(db, root, current)
        assert recent["limited"] and not recent["matches"]
        targeted = earlier_work(db, root, current, ordinal=0)
        assert not targeted["limited"]
        (match,) = targeted["matches"]
        assert match["reply"]["shortened"] and match["reply"]["content"] == reply[:800]


@pytest.mark.parametrize("disable", [False, True])
def test_recent_does_not_serialize_hook_lookup(tmp_path, monkeypatch, disable):
    from reflect.history import earlier

    store = HistoryStore(tmp_path / "absent.db")
    agents = BackgroundAgents(store)
    root = str(tmp_path)
    policy = store.configure(root, include_content=True)
    agents.configure(root, True)
    store.publish(
        HistorySource("codex", "one", tmp_path / "one", root),
        [HistoryMessage(0, "user", "Review DEMO-1", datetime.now(UTC).isoformat())],
        epoch=policy.epoch,
        checkpoint={},
    )
    with store.open() as db:
        db.execute(
            """INSERT INTO agent_receipts(task_id,workspace,agent,session_id,actor,name)
               VALUES('task',?,'codex','one','','review')""",
            (root,),
        )
    reading, resume = Event(), Event()

    def paused(*args, **kwargs):
        reading.set()
        assert resume.wait(5)
        return earlier_work(*args, **kwargs)

    def recent():
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.executescript("""
                CREATE TABLE mcp_task_runs(id, workspace_path, runtime_agent, outcome, status,
                    runtime_session_id, execution_unit_id, runtime_identity_conflict);
                CREATE TABLE execution_units(id, verification_passed, session_id, source, workspace_id);
                CREATE TABLE workspaces(id, root_path);
            """)
            conn.execute(
                "INSERT INTO mcp_task_runs VALUES('task',?,'codex','ok','closed','one',NULL,NULL)",
                (root,),
            )
            return agents.recent(conn, root)

    monkeypatch.setattr(earlier, "earlier_work", paused)
    with ThreadPoolExecutor(max_workers=2) as workers:
        report = workers.submit(recent)
        assert reading.wait(5)
        try:
            hook = workers.submit(agents.match, root, "codex", "test", {"review": "team/service"})
            assert hook.result(timeout=2) is None
            if disable:
                agents.configure(root, False)
        finally:
            resume.set()
        if disable:
            with pytest.raises(PolicyChanged):
                report.result()
        else:
            assert report.result()["items"][0]["earlier"] == "no_match"
