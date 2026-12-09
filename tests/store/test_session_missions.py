"""Native requests, upgrades and subsequent corrections prepare the same labels."""
import json
from contextlib import closing
from unittest.mock import patch

import pytest

from reflect.store.ingest import ingest_native_session_file
from reflect.store.migrate import load_migrations, migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.pending_refresh import PendingRefreshState
from reflect.store.session_missions import refresh_session_missions
from reflect.store.sqlite import connect_sqlite
from reflect.views.missions import session_missions

NOW = '2026-12-09T10:00:00Z'


@pytest.mark.parametrize('agent', ['codex', 'claude'])
def test_native_user_requests_prepare_categories_without_hook_only_facts(tmp_path, agent):
    prompt = 'Implement the Python function and unit tests.'
    if agent == 'codex':
        rows = [
            {'type': 'session_meta', 'timestamp': NOW, 'payload': {'id': 'native-mission', 'cwd': str(tmp_path), 'source': 'cli'}},
            {'type': 'response_item', 'timestamp': NOW, 'payload': {
                'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': prompt}]}},
        ]
    else:
        rows = [{'sessionId': 'native-mission', 'uuid': 'prompt', 'type': 'user', 'timestamp': NOW,
                 'cwd': str(tmp_path), 'message': {'role': 'user', 'content': prompt}}]
    source = tmp_path / 'native.jsonl'
    source.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        ingest_native_session_file(conn, file_path=source, agent=agent)
        assert normalize_pending_raw_events(conn)['failed'] == 0
        assert conn.execute("SELECT COUNT(*) FROM conversation_facts WHERE kind='prompt'").fetchone()[0] == 0
        mission = session_missions(conn, {'native-mission'})['native-mission']
        assert mission.category == 'coding'
        assert mission.sampled_prompts == 1


def test_upgrade_backfills_requests_and_scoped_refresh_retracts_old_categories(tmp_path):
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        with patch('reflect.store.migrate.load_migrations', return_value=[m for m in load_migrations() if m.version <= 67]):
            migrate(conn)
        for sid in ('old', 'other'):
            conn.execute('INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES(?,?,?,?)', (sid, NOW, NOW, NOW))
            conn.execute("INSERT INTO steps(id,session_id,seq,type,raw_attrs_json,started_at,created_at,updated_at) "
                         "VALUES(?,?,1,'conversation_event',?,?,?,?)", (sid, sid, json.dumps({'gen_ai.client.prompt': 'Implement the Python function.'}), NOW, NOW, NOW))
        conn.commit()
        assert migrate(conn) == [68]
        assert session_missions(conn, {'old'})['old'].category == 'coding'
        other = conn.execute("SELECT mission_json,updated_at FROM session_missions WHERE session_id='other'").fetchone()
        conn.execute("UPDATE steps SET raw_attrs_json=? WHERE id='old'", (json.dumps({'gen_ai.client.prompt': 'Draft Jira tickets for the sprint.'}),))
        PendingRefreshState(conn).mark({'old'}, phases=('canonical',))
        conn.commit()
        assert normalize_pending_raw_events(conn)['failed'] == 0
        assert session_missions(conn, {'old'})['old'].category == 'project_management'
        assert conn.execute("SELECT mission_json,updated_at FROM session_missions WHERE session_id='other'").fetchone() == other
        conn.execute("UPDATE steps SET raw_attrs_json='{}' WHERE id='old'")
        refresh_session_missions(conn, {'old'})
        assert session_missions(conn, {'old'})['old'].category == 'unknown'
        assert migrate(conn) == []
