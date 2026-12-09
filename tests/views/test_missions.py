"""Work categories use captured requests, never assistant claims or page totals."""
import sqlite3

import pytest

from reflect.missions import classify_mission
from reflect.store.migrate import migrate
from reflect.store.session_missions import refresh_session_missions
from reflect.views.missions import build_missions, session_missions
from reflect.views.sessions import list_sessions


@pytest.mark.parametrize(('prompt', 'category'), [
    ('Implement pagination in the API endpoint and add unit tests.', 'coding'),
    ('Debug the Python function that crashes.', 'coding'),
    ('Review candidate fixes for the backend bug.', 'coding'),
    ('Deploy the service using Kubernetes and Terraform.', 'devops'),
    ('Draft Jira tickets and plan the sprint.', 'project_management'),
    ('Fix the SQL injection vulnerability.', 'security'),
    ('Write the README and API documentation.', 'documentation'),
    ('Research alternatives and compare competitors.', 'research'),
    ('Draft an email to the team.', 'communication'),
    ('Write a blog post for the launch.', 'content'),
    ('Prioritize the product roadmap and customer requirements.', 'product_management'),
    ('Analyze the dataset and build a SQL query.', 'data'),
    ('Respond to a customer support request.', 'customer_support'),
    ('Design a Figma wireframe and color palette.', 'design'),
    ('Review the legal contract and privacy policy.', 'legal'),
    ('Update the invoice and expense report.', 'operations'),
    ('Screen candidate resumes for the hiring pipeline.', 'recruiting'),
])
def test_categories_match_the_work_in_the_request(prompt, category):
    mission = classify_mission([prompt])
    assert mission.category == category
    assert mission.state == 'inferred'


@pytest.mark.parametrize('requests', [[], ['Continue.'], ['Add it please.'], [
    'Summarize this quote:\n> Deploy with Kubernetes\n```\nimplement a Python function\n```',
]])
def test_missing_or_quoted_work_is_unknown(requests):
    assert classify_mission(requests).category == 'unknown'


def test_distinct_requested_categories_remain_mixed():
    mission = classify_mission(['Implement the Python function.', 'Draft an email to the team.'])
    assert mission.category == 'mixed'
    assert set(mission.categories) == {'coding', 'communication'}


def _store():
    conn = sqlite3.connect(':memory:')
    migrate(conn)
    now = '2026-12-09T10:00:00Z'
    conn.execute("INSERT INTO agents(id,name,created_at,updated_at) VALUES('a','codex',?,?)", (now, now))
    for sid, parent in [('coding', None), ('tickets', None), ('child', 'coding')]:
        conn.execute('INSERT INTO sessions(id,agent_id,parent_session_id,started_at,created_at,updated_at) '
                     "VALUES(?,'a',?,?,?,?)", (sid, parent, now, now, now))
    for seq, (sid, role, request) in enumerate([('coding', 'user', 'Implement the Python function.'),
                               ('coding', 'assistant', 'Deploy Kubernetes and draft Jira tickets.'),
                               ('tickets', 'user', 'Draft Jira tickets and plan the sprint.')]):
        step = f'{sid}-{role}'
        conn.execute('INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) '
                     "VALUES(?,?,?,'conversation_event',?,?,?)", (step, sid, seq, now, now, now))
        conn.execute('INSERT INTO conversation_facts(id,step_id,session_id,kind,role,content_preview_redacted,created_at,updated_at) '
                     'VALUES(?,?,?,?,?,?,?,?)', (step, step, sid, 'prompt' if role == 'user' else 'response', role, request, now, now))
    refresh_session_missions(conn)
    return conn


def test_page_details_and_full_scope_breakdown_share_canonical_evidence():
    with _store() as conn:
        queries = []
        conn.set_trace_callback(queries.append)
        missions = session_missions(conn, {'coding', 'tickets', 'child'})
        assert missions['coding'].category == 'coding'
        assert missions['child'].category == 'unknown'  # Do not inherit the parent's mission.
        page = list_sessions(conn, limit=1)
        assert page.rows[0].mission == missions[page.rows[0].session_id]
        breakdown = build_missions(conn, session_ids={'coding', 'tickets', 'child'}).agents[0]
        assert breakdown.sessions == 3
        counts = {item.category: item.sessions for item in breakdown.categories}
        assert counts['coding'] == counts['project_management'] == counts['unknown'] == 1
        assert sum(counts.values()) == 3
        assert all('raw_attrs_json' not in query and 'conversation_facts' not in query for query in queries)
        scoped = build_missions(conn, session_ids={'tickets'}).agents[0]
        assert scoped.sessions == 1
        assert next(row for row in scoped.categories if row.category == 'project_management').share_pct == 100
        assert not build_missions(conn, session_ids=set()).agents
        conn.set_trace_callback(None)


def test_prompt_sampling_and_payload_are_bounded():
    assert classify_mission(['Implement the Python function.'] * 100).sampled_prompts == 8
    # A domain-specific task remains Security even when it requires code changes.
    assert classify_mission(['Implement a fix for the SQL injection vulnerability.']).category == 'security'


def test_instructions_and_negated_work_do_not_supply_a_mission():
    assert classify_mission(["Do not deploy. Implement the Python function."]).category == 'coding'
    assert classify_mission(['<environment_context>Deploy Kubernetes</environment_context> Continue.']).category == 'unknown'
    assert classify_mission(['<instructions>Deploy Kubernetes ' + 'x' * 3000]).category == 'unknown'


def test_mission_api_honors_filters_without_returning_session_cards(tmp_path):
    from contextlib import closing

    from fastapi.testclient import TestClient

    from reflect.dashboard_server import build_dashboard_app
    from reflect.store.snapshots import PublishedSnapshotStore
    from reflect.store.sqlite import mark_snapshot

    db = tmp_path / 'reflect.db'
    with closing(_store()) as conn, closing(sqlite3.connect(db)) as target:
        mark_snapshot(conn, ready=True)
        conn.commit()
        conn.backup(target)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='missions')
    with TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db)) as client:
        response = client.get('/api/explore/missions?agents=codex&range=all')
        assert response.status_code == 200
        assert response.json()['missions']['agents'][0]['sessions'] == 3
        assert 'sessions' not in response.json()
        focused = client.get('/api/explore/missions?session=tickets&range=all').json()
        assert focused['missions']['agents'][0]['sessions'] == 1
        assert focused['missions']['agents'][0]['categories'][0]['category'] == 'project_management'
        assert client.get('/api/explore/missions?agents=claude&range=all').json()['missions']['agents'] == []
        detail = client.get('/api/session/coding').json()
        assert detail['session']['mission']['category'] == 'coding'
        cards = client.get('/api/data?tab=sessions&session=coding&range=all').json()['sessions']
        card = next(card for card in cards if card['id'] == 'coding')
        assert card['mission'] == detail['session']['mission']
