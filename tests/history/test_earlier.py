from datetime import UTC, datetime, timedelta

import pytest

from reflect.history.earlier import earlier_work
from reflect.history.models import HistoryMessage, HistorySource, StaleRevision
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
