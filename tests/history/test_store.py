"""History reads use only their private store and consent-scoped source evidence."""
import json
import sqlite3
from pathlib import Path

import pytest

from reflect.history.models import HistoryMessage, HistorySource, StaleRevision
from reflect.history.store import HistoryStore


@pytest.fixture
def history(tmp_path):
    return HistoryStore(tmp_path / "absent-analytics.db")


def source(tmp_path, name="one", workspace=None):
    return HistorySource(agent="codex", native_id=name, path=tmp_path / f"{name}.jsonl",
                         workspace=str(workspace or tmp_path))


def publish(history, src, text="Keep the parser incremental", **kw):
    epoch = history.policy(src.workspace).epoch
    return history.publish(src, [HistoryMessage(ordinal=0, role="user", content=text)],
                           epoch=epoch, checkpoint={"offset": 100}, **kw)


def test_metadata_default_and_explicit_consent(history, tmp_path):
    src = source(tmp_path)
    publish(history, src, "private prompt")
    assert not history.policy(str(tmp_path)).include_content
    assert history.sessions(str(tmp_path))["sessions"][0]["availability"] == "metadata-only"
    assert history.messages(str(tmp_path), src.id)["messages"] == []
    assert not history.search(str(tmp_path), "private")["matches"]
    history.configure(str(tmp_path), include_content=True)
    publish(history, src)
    assert history.messages(str(tmp_path), src.id)["messages"][0]["content"] == "Keep the parser incremental"
    assert not history.db_path.exists(), "History must not create or open the analytics database"
    assert history.path.stat().st_mode & 0o777 == 0o600


def test_search_scope_literal_substring_and_revision(history, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    src, second = source(tmp_path), source(tmp_path, "two", other)
    for item in (src, second):
        history.configure(item.workspace, include_content=True)
        publish(history, item, "The request_id parser avoids duplicate events")
    match = history.search(str(tmp_path), "parser")["matches"]
    assert len(match) == 1 and match[0]["session_id"] == src.id
    assert match[0]["ordinal"] == 0 and match[0]["revision"]
    assert len(history.search(str(tmp_path), "quest_id", mode="substring")["matches"]) == 1
    assert not history.search(str(tmp_path), "' OR 1=1 --")["matches"]
    revision = match[0]["revision"]
    publish(history, src, "Later correction", replace=True)
    with pytest.raises(StaleRevision):
        history.messages(str(tmp_path), src.id, revision=revision)
    assert not history.search(str(tmp_path), "duplicate")["matches"]
    assert history.search(str(other), "duplicate")["matches"]


def test_redaction_and_tools_are_separate_opt_ins(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True)
    epoch = history.policy(src.workspace).epoch
    history.publish(src, [
        HistoryMessage(ordinal=0, role="system", content="hidden instructions"),
        HistoryMessage(ordinal=1, role="assistant", content="reasoning", kind="reasoning"),
        HistoryMessage(ordinal=2, role="user", content='token=verysecretvalue email me at person@example.test /home/test/privateperson/project'),
        HistoryMessage(ordinal=3, role="tool", content="tool secret", tool_name="exec"),
    ], epoch=epoch, checkpoint={})
    page = history.messages(src.workspace, src.id)
    assert [m["ordinal"] for m in page["messages"]] == [2]
    serialized = json.dumps(page)
    for forbidden in ("verysecretvalue", "person@example.test", "privateperson", "hidden instructions", "reasoning", "tool secret"):
        assert forbidden not in serialized


def test_any_word_query_preserves_scope_role_and_exact_search(history, tmp_path):
    src, outside = source(tmp_path), source(tmp_path, "outside", tmp_path / "outside")
    Path(outside.workspace).mkdir()
    for item in (src, outside):
        history.configure(item.workspace, include_content=True)
        history.publish(item, [HistoryMessage(0, "assistant", "HTTPX metric recording must survive span sampling"),
                               HistoryMessage(1, "user", "HTTPX timeout")],
                        epoch=history.policy(item.workspace).epoch, checkpoint={})
    from reflect.history.models import HistoryFilters

    query = "HTTPX timeout connection exception duration histograms failed requests"
    assert not history.search(src.workspace, query)["matches"]
    page = history.search(src.workspace, query, match_mode="any_terms", filters=HistoryFilters(role="assistant"))
    assert page["query_mode"] == "lexical" and page["match_mode"] == "any_terms"
    assert [(m["session_id"], m["ordinal"]) for m in page["matches"]] == [(src.id, 0)]
    assert page["matches"][0]["revision"] and page["matches"][0]["excerpt"]
    assert not history.search(src.workspace, "unrelatedneedle", match_mode="any_terms")["matches"]


def test_revocation_purges_search_and_rejects_inflight_publish(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, include_tools=True)
    old_epoch = history.policy(src.workspace).epoch
    publish(history, src, "uniquefictionalmarker")
    assert history.search(src.workspace, "uniquefictionalmarker")["matches"]
    history.configure(src.workspace, include_content=False)
    assert not history.publish(src, [HistoryMessage(ordinal=1, role="user", content="uniquefictionalmarker")],
                               epoch=old_epoch, checkpoint={})
    assert not history.messages(src.workspace, src.id)["messages"]
    assert not history.search(src.workspace, "uniquefictionalmarker")["matches"]
    for path in (history.path, Path(str(history.path) + "-wal")):
        if path.exists():
            assert b"uniquefictionalmarker" not in path.read_bytes()
    with sqlite3.connect(history.path) as conn:
        assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_byte_bounded_pages_keep_ordinal_continuation(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True)
    history.publish(src, [HistoryMessage(ordinal=i, role="user", content="界" * 20_000) for i in range(5)],
                    epoch=history.policy(src.workspace).epoch, checkpoint={})
    page = history.messages(src.workspace, src.id, max_bytes=4096)
    assert len(json.dumps(page, ensure_ascii=False).encode()) <= 4096
    assert page["messages"] and page["messages"][0]["truncated"]
    assert page["next_ordinal"] == 1
    next_page = history.messages(src.workspace, src.id, offset=page["next_ordinal"], max_bytes=4096)
    assert next_page["messages"][0]["ordinal"] == 1


def test_replacement_stays_private_until_complete(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True)
    publish(history, src, "Previously published conversation")
    epoch = history.policy(src.workspace).epoch
    history.publish(src, [HistoryMessage(ordinal=0, role="user", content="Replacement conversation")],
                    epoch=epoch, checkpoint={"offset": 50}, replace=True, complete=False)
    assert history.messages(src.workspace, src.id)["messages"][0]["content"] == "Previously published conversation"
    assert not history.search(src.workspace, "Replacement")["matches"]
    checkpoint = history.source_state(src)
    history.publish(src, [], epoch=epoch, checkpoint=checkpoint, replace=True, complete=True)
    assert history.messages(src.workspace, src.id)["messages"][0]["content"] == "Replacement conversation"
    assert not history.search(src.workspace, "Previously")["matches"]


def test_retention_removes_content_without_discarding_source_progress(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, retention_days=90)
    # Simulate an existing indexed archive from before its retention policy changed.
    publish(history, src, "expiredfictionalcontent")
    with history.open() as db:
        db.execute("UPDATE messages SET timestamp='2000-01-01T00:00:00Z'")
        db.execute("UPDATE sessions SET updated_at='2000-01-01T00:00:00Z'")
    checkpoint = history.source_state(src)
    assert history.retain() == 1
    assert history.source_state(src) == checkpoint
    assert not history.search(src.workspace, "expiredfictionalcontent")["matches"]
    assert history.sessions(src.workspace)["sessions"][0]["availability"] == "metadata-only"
    assert history.retain() == 0


def test_expired_source_content_is_never_published(history, tmp_path):
    from dataclasses import replace

    src = replace(source(tmp_path), updated_at="2000-01-01T00:00:00Z")
    history.configure(src.workspace, include_content=True, retention_days=1)
    history.publish(src, [HistoryMessage(ordinal=0, role="user", content="expiredcontent", timestamp="2000-01-01T00:00:00Z")],
                    epoch=history.policy(src.workspace).epoch, checkpoint={"complete": True})
    assert not history.search(src.workspace, "expiredcontent")["matches"]
    assert history.source_state(src)["complete"]


def test_multiple_agent_filters_preserve_scope(history, tmp_path):
    from dataclasses import replace

    from reflect.history.models import HistoryFilters

    src = source(tmp_path)
    history.configure(src.workspace, include_content=True)
    publish(history, src)
    publish(history, replace(src, agent="claude"))
    result = history.sessions(src.workspace, filters=HistoryFilters(agent="codex,claude"))
    assert {row["agent"] for row in result["sessions"]} == {"codex", "claude"}
    assert len(history.search(src.workspace, "parser", filters=HistoryFilters(agent="codex,claude"))["matches"]) == 2


def test_search_returns_bounded_excerpt_around_the_match(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True)
    publish(history, src, "Earlier context. " * 700 + "decoder_boundary_marker" + " Later detail." * 500)
    match = history.search(src.workspace, "decoder_boundary_marker")["matches"][0]
    assert "decoder_boundary_marker" in match["content"]
    assert len(match["content"].encode()) <= 1800
    assert match["excerpt"]


def test_revoking_tools_invalidates_prior_revision(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, include_tools=True)
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='A request'),
                          HistoryMessage(ordinal=1, role='tool', kind='tool_call', tool_name='exec', content='Captured command')],
                    epoch=history.policy(src.workspace).epoch, checkpoint={})
    revision = history.messages(src.workspace, src.id)['revision']
    history.configure(src.workspace, include_content=True, include_tools=False)
    with pytest.raises(StaleRevision):
        history.messages(src.workspace, src.id, revision=revision)


def test_retention_ages_untimed_messages_from_indexing_time(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, retention_days=1)
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='Old untimed request'),
                          HistoryMessage(ordinal=1, role='assistant', content='New untimed response')],
                    epoch=history.policy(src.workspace).epoch, checkpoint={})
    with history.open() as db:
        db.execute("UPDATE messages SET indexed_at='2000-01-01T00:00:00+00:00' WHERE ordinal=0")
    assert history.retain() == 1
    assert [m['ordinal'] for m in history.messages(src.workspace, src.id)['messages']] == [1]
    assert history.messages(src.workspace, src.id)['messages'][0]['timestamp'] is None


def test_shortening_retention_purges_content_before_configure_returns(history, tmp_path):
    from datetime import UTC, datetime, timedelta

    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, retention_days=90)
    old = (datetime.now(UTC) - timedelta(days=20)).isoformat()
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='Expired decision', timestamp=old)],
                    epoch=history.policy(src.workspace).epoch, checkpoint={})
    assert history.search(src.workspace, 'Expired')['matches']
    history.configure(src.workspace, include_content=True, retention_days=1)
    assert not history.search(src.workspace, 'Expired')['matches']
    assert not history.messages(src.workspace, src.id)['messages']


def test_populated_initial_schema_upgrades_without_replay(history, tmp_path):
    from importlib.resources import files

    with sqlite3.connect(history.path) as db:
        db.executescript(files('reflect.history').joinpath('migrations/001_history.sql').read_text() + '\nPRAGMA user_version=1;')
        db.execute("INSERT INTO scopes VALUES(?,1,0,90,'consent')", (str(tmp_path),))
        db.execute("INSERT INTO sessions VALUES('codex:one',?,'codex','one','','Saved request',NULL,NULL,'edition','revision','native')", (str(tmp_path),))
        db.execute("INSERT INTO messages(session_id,edition,ordinal,role,kind,content,tool_name,tool_use_id) VALUES('codex:one','edition',0,'user','prompt','Saved request','','')")
        db.execute("INSERT INTO sources VALUES('source','codex:one',?,'native.jsonl','{\"complete\":true}',NULL,NULL)", (str(tmp_path),))
    page = history.messages(str(tmp_path), 'codex:one')
    assert page['revision'] == 'revision'
    assert page['messages'][0]['content'] == 'Saved request'
    assert page['messages'][0]['timestamp'] is None
    assert history.search(str(tmp_path), 'Saved')['matches']
    with history.open() as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 7
        assert db.execute('SELECT indexed_at FROM messages').fetchone()[0]
        assert json.loads(db.execute('SELECT checkpoint FROM sources').fetchone()[0]) == {'complete': True}


def test_recent_receipt_upgrade_preserves_history_and_uses_index(history, tmp_path):
    from reflect.background_agents import BackgroundAgents

    root = str(tmp_path)
    history.configure(root, include_content=True)
    publish(history, source(tmp_path))
    BackgroundAgents(history).configure(root, True)
    with history.open() as db:
        db.execute("DROP INDEX recent_agent_receipts")
        db.execute("PRAGMA user_version=6")
        db.executemany(
            """INSERT INTO agent_receipts(task_id, workspace, agent, session_id, actor, created, name)
               VALUES(?, ?, 'codex', 'one', '', ?, 'review')""",
            ((str(i), root, i // 10) for i in range(10_000)),
        )
        checkpoints = db.execute("SELECT * FROM sources").fetchall()
        assert checkpoints

    for _ in range(2):
        with HistoryStore(history.db_path).open() as db:
            query = BackgroundAgents._recent_tasks
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query, (root,))]
            assert any("recent_agent_receipts" in step for step in plan)
            assert not any("TEMP B-TREE" in step for step in plan)
            assert [int(r[0]) for r in db.execute(query, (root,))] == list(range(9999, 9978, -1))
            assert db.execute("SELECT count(*) FROM agent_receipts").fetchone()[0] == 10_000
            assert db.execute("SELECT * FROM sources").fetchall() == checkpoints
            assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_adversarial_punctuation_cannot_stall_redaction():
    import subprocess
    import sys

    # Archived/tool text is untrusted. Bound worst-case processing before it can
    # monopolize the backend's Python thread, independently of message count.
    code = "from reflect.history.store import redact; text='.'*100000; assert redact(text)==text; assert redact('-----BEGIN '*10000); assert 'redacted' in redact('TOKEN'*20000).lower()"
    subprocess.run([sys.executable, '-c', code], check=True, timeout=5, capture_output=True)


def test_future_native_clock_cannot_extend_content_retention(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, retention_days=1)
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='Future dated content', timestamp='9999-01-01T00:00:00Z')],
                    epoch=history.policy(src.workspace).epoch, checkpoint={})
    with history.open() as db:
        db.execute("UPDATE messages SET indexed_at='2000-01-01T00:00:00+00:00'")
    assert history.retain() == 1
    assert not history.search(src.workspace, 'Future')['matches']


@pytest.mark.parametrize('complete', [True, False])
def test_no_retained_messages_means_no_content_title(history, tmp_path, complete):
    from dataclasses import replace

    src = replace(source(tmp_path), title='Fictional old session title')
    history.configure(src.workspace, include_content=True, retention_days=1)
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='Expired request', timestamp='2000-01-01T00:00:00Z')],
                    epoch=history.policy(src.workspace).epoch, checkpoint={}, replace=True, complete=complete)
    assert history.sessions(src.workspace)['sessions'][0]['title'] == ''


def test_revocation_still_works_after_workspace_folder_disappears(history, tmp_path):
    root = tmp_path / 'project'
    root.mkdir()
    src = source(tmp_path, workspace=root)
    history.configure(str(root), include_content=True)
    publish(history, src, 'Previously indexed private decision')
    root.rmdir()
    history.configure(str(root), include_content=False)
    assert not history.messages(str(root), src.id)['messages']
    assert not history.search(str(root), 'private')['matches']
    with history.open() as db:
        assert db.execute('SELECT count(*) FROM retention_keys').fetchone()[0] == 0


def test_populated_schema_three_seeds_expiry_tombstones_before_replay(history, tmp_path):
    from importlib.resources import files

    with sqlite3.connect(history.path) as db:
        for number in ('001_history.sql', '002_message_retention.sql', '003_recent_sessions.sql'):
            db.executescript(files('reflect.history').joinpath('migrations', number).read_text())
        db.execute('PRAGMA user_version=3')
        db.execute("INSERT INTO scopes VALUES(?,1,0,90,'consent')", (str(tmp_path),))
        db.execute("INSERT INTO sessions VALUES('codex:one',?,'codex','one','','Old decision',NULL,NULL,'edition','revision','native')", (str(tmp_path),))
        db.execute("INSERT INTO messages(session_id,edition,ordinal,role,kind,content,tool_name,tool_use_id,indexed_at) VALUES('codex:one','edition',0,'user','prompt','Old decision','','','2000-01-01T00:00:00+00:00')")
    assert history.retain() == 1
    src = source(tmp_path)
    history.publish(src, [HistoryMessage(ordinal=0, role='user', kind='prompt', content='Old decision')],
                    epoch='consent', checkpoint={}, replace=True)
    assert not history.messages(str(tmp_path), src.id)['messages']


def test_recent_identical_untimed_append_keeps_its_own_clock_on_replay(history, tmp_path):
    src = source(tmp_path)
    history.configure(src.workspace, include_content=True, retention_days=1)
    publish(history, src, 'Repeated request')
    with history.open() as db:
        db.execute("UPDATE messages SET indexed_at='2000-01-01T00:00:00+00:00'")
        db.execute("UPDATE retention_keys SET first_seen_at='2000-01-01T00:00:00+00:00'")
    history.retain()
    recent = HistoryMessage(ordinal=1, role='user', content='Repeated request')
    history.publish(src, [recent], epoch=history.policy(src.workspace).epoch, checkpoint={})
    history.publish(src, [HistoryMessage(ordinal=0, role='user', content='Repeated request'), recent],
                    epoch=history.policy(src.workspace).epoch, checkpoint={}, replace=True)
    assert [row['ordinal'] for row in history.messages(src.workspace, src.id)['messages']] == [1]


def test_unclaimed_offer_expiry_uses_creation_time_index(history):
    with history.open() as db:
        plan = db.execute("""EXPLAIN QUERY PLAN DELETE FROM review_offers
                           WHERE task_id IS NULL AND created<=unixepoch()-86400""").fetchall()
        assert any("pending_offer_expiry" in row[3] for row in plan)
