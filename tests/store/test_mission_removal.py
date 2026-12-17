"""Withdraw derived mission guesses without changing captured session evidence."""
import json
import sqlite3
from unittest.mock import patch

import pytest

from reflect.store.migrate import load_migrations, migrate
from tests.schema_contract import LATEST_SCHEMA_VERSION


@pytest.mark.parametrize('last_version', [67, 68])
def test_mission_removal_upgrades_both_previous_schemas(last_version):
    conn = sqlite3.connect(':memory:')
    try:
        with patch('reflect.store.migrate.load_migrations', return_value=[m for m in load_migrations() if m.version <= last_version]):
            migrate(conn)
        now = '2026-12-09T12:00:00Z'
        conn.execute("INSERT INTO sessions(id,title,started_at,created_at,updated_at) VALUES('s','Real session',?1,?1,?1)", (now,))
        conn.execute("INSERT INTO steps(id,session_id,seq,type,raw_attrs_json,started_at,created_at,updated_at) "
                     "VALUES('request','s',1,'conversation_event',?,?2,?2,?2)", (json.dumps({'gen_ai.client.prompt': 'Review the actual request.'}), now))
        if last_version == 68:
            conn.execute("INSERT INTO session_missions VALUES('s',?,?)", (json.dumps({'category':'coding'}), now))
        before = conn.execute('SELECT * FROM sessions').fetchall(), conn.execute('SELECT * FROM steps').fetchall()
        assert migrate(conn) == list(range(last_version + 1, LATEST_SCHEMA_VERSION + 1))
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_missions'").fetchone()
        assert (conn.execute('SELECT * FROM sessions').fetchall(), conn.execute('SELECT * FROM steps').fetchall()) == before
        assert migrate(conn) == []
    finally:
        conn.close()
