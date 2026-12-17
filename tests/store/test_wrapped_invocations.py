import json

import pytest

from reflect.dashboard_sessions import load_session_detail
from reflect.execution_assessment import assess_execution
from reflect.skill_extraction import _discovery_session_leads
from reflect.store.evidence_revision import install_evidence_revision_tracking
from reflect.store.invocations import refresh_invocations
from reflect.store.migrate import load_migrations, migrate
from reflect.store.sqlite import connect_sqlite
from reflect.views.report_tabs import _top_tool_counts
from tests.schema_contract import LATEST_SCHEMA_VERSION
from tests.store.test_git_activity import add_call


def test_session_conversation_keeps_parallel_child_outcomes_and_mcp_ownership(tmp_path):
    db = tmp_path / "reflect.db"
    conn = connect_sqlite(db)
    migrate(conn)
    add_call(conn, "sample", "call1", "")
    conn.execute(
        "UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
        (json.dumps({"cell.id": "cell", "call_id": "call1"}),),
    )
    command = ('text(await Promise.all([tools.exec_command({cmd:"pytest"}),'
               'tools.exec_command({cmd:"ruff check ."}),tools.exec_command({cmd:"npm test"}),'
               'tools.mcp__example__lookup({command:"query"})]));')
    conn.execute(
        "UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=?,status='ok' WHERE id='call1'",
        (command, json.dumps([{"exit_code": 0, "output": "passed"}, {"exit_code": 2, "output": "failed"},
                              {}, {"isError": False, "content": "reply"}])),
    )
    add_call(conn, "sample", "call2", "query", result={"content": "native reply"},
             attrs={"cell.id": "cell", "runtime_tool_call_id": "child"})
    conn.execute(
        "UPDATE tool_calls SET tool_name='mcp__example__lookup',tool_type='mcp',status='ok',"
        "input_preview_redacted=? WHERE id='call2'",
        ('{"command":"query"}',),
    )
    refresh_invocations(conn, {"sample"})
    conn.commit()
    conn.close()

    payload = load_session_detail(db, "sample", evidence_id="call1:invocation:1")
    calls = [event for event in payload["conversation"] if event["type"] == "tool_call"]
    [parent] = calls
    assert parent["invocation"]["id"] == "call1"
    assert parent["invocation"]["command"] == ""
    assert parent["invocation"]["exit_code"] is None
    children = {row["id"]: row for row in parent["children"]}
    assert [(children[f"call1:invocation:{n}"]["status"], children[f"call1:invocation:{n}"]["exit_code"])
            for n in range(3)] == [("ok", 0), ("error", 2), ("unknown", None)]
    assert children["call1:invocation:0"]["command"] == "pytest"
    assert "passed" in children["call1:invocation:0"]["result"]
    assert "failed" in children["call1:invocation:1"]["result"]
    assert children["call1:invocation:2"]["result"] == ""
    assert children["call2"]["command"] == ""
    assert children["call2"]["name"] == "mcp__example__lookup"
    assert "native reply" in children["call2"]["result"]
    assert payload["focused_evidence"]["id"] == "call1:invocation:1"


@pytest.mark.parametrize(('input_missing', 'output_missing'), [(True, True), (True, False), (False, True)])
def test_unique_broker_child_retains_attributable_wrapper_evidence(tmp_path, input_missing, output_missing):
    conn = connect_sqlite(tmp_path / 'reflect.db')
    migrate(conn)
    add_call(conn, 'sample', 'call1', '')
    conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
                 (json.dumps({'cell.id': 'cell', 'call_id': 'call1'}),))
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=? WHERE id='call1'",
                 ('text(await tools.exec_command({cmd:"pytest tests"}));', '{"exit_code":0}'))
    add_call(conn, 'sample', 'call2', 'pytest tests', result={'exit_code': 1},
             attrs={'cell.id': 'cell', 'runtime_tool_call_id': 'child'})
    if input_missing:
        conn.execute("UPDATE tool_calls SET input_preview_redacted=NULL WHERE id='call2'")
    if output_missing:
        conn.execute("UPDATE tool_calls SET output_preview_redacted=NULL WHERE id='call2'")
    else:
        conn.execute("UPDATE tool_calls SET status='error' WHERE id='call2'")
    original = conn.execute("SELECT * FROM tool_calls WHERE id='call2'").fetchone()

    refresh_invocations(conn, {'sample'})
    projected = conn.execute("""
        SELECT id,source_call_id,step_id,native_call_id,input_preview_redacted,output_preview_redacted,status
        FROM tool_invocations
    """).fetchall()
    assert len(projected) == 1
    invocation_id, source, step, native, inputs, output, status = projected[0]
    assert (invocation_id, source, step, native) == ('call1:invocation:0', 'call1', 'call1', 'call2')
    assert json.loads(inputs) == {'cmd': 'pytest tests'}
    assert json.loads(output)['exit_code'] == (0 if output_missing else 1)
    assert status == ('ok' if output_missing else 'error')
    assert conn.execute("SELECT * FROM tool_calls WHERE id='call2'").fetchone() == original
    changes = conn.total_changes
    refresh_invocations(conn, {'sample'})
    assert conn.total_changes == changes
    conn.close()


@pytest.mark.parametrize('input_missing', [True, False])
def test_ambiguous_broker_siblings_do_not_inherit_results(tmp_path, input_missing):
    conn = connect_sqlite(tmp_path / 'reflect.db')
    migrate(conn)
    add_call(conn, 'sample', 'call1', '')
    conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
                 (json.dumps({'cell.id': 'cell', 'call_id': 'call1'}),))
    second = 'ruff check src' if input_missing else 'pytest tests'
    source = f'text(await tools.exec_command({{cmd:"pytest tests"}}));text(await tools.exec_command({{cmd:"{second}"}}));'
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=? WHERE id='call1'",
                 (source, '{"exit_code":0}{"exit_code":1}'))
    add_call(conn, 'sample', 'call2', 'pytest tests', attrs={'cell.id': 'cell', 'runtime_tool_call_id': 'child'})
    conn.execute("UPDATE tool_calls SET output_preview_redacted=NULL WHERE id='call2'")
    if input_missing:
        conn.execute("UPDATE tool_calls SET input_preview_redacted=NULL WHERE id='call2'")
    refresh_invocations(conn, {'sample'})
    assert conn.execute('SELECT id,output_preview_redacted FROM tool_invocations').fetchall() == [('call2', None)]
    conn.close()


def test_repeated_exact_sibling_keeps_remaining_name_only_match_ambiguous(tmp_path):
    conn = connect_sqlite(tmp_path / 'reflect.db')
    migrate(conn)
    add_call(conn, 'sample', 'call1', '')
    conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
                 (json.dumps({'cell.id': 'cell', 'call_id': 'call1'}),))
    check = 'text(await tools.exec_command({cmd:"pytest tests"}));'
    lint = 'text(await tools.exec_command({cmd:"ruff check src"}));'
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=? WHERE id='call1'",
                 (check + check + lint, '{"exit_code":0}{"exit_code":1}{"exit_code":0}'))
    for call_id in ('call2', 'call3'):
        add_call(conn, 'sample', call_id, 'pytest tests', result={'exit_code': 0},
                 attrs={'cell.id': 'cell', 'runtime_tool_call_id': call_id})
    conn.execute("UPDATE tool_calls SET input_preview_redacted=NULL,output_preview_redacted=NULL WHERE id='call3'")
    refresh_invocations(conn, {'sample'})
    assert set(conn.execute('SELECT id,output_preview_redacted FROM tool_invocations')) == {
        ('call2', '{"exit_code": 0}'), ('call3', None),
    }
    conn.close()


def test_lead_requires_ordered_calls_within_a_wrapper(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    add_call(conn, "sample", "call1", "")
    edit = 'tools.Edit({path:"sample.py"})'
    check = 'tools.exec_command({cmd:"pytest"})'
    for source, output, expected in (
        (f'text(await Promise.all([{edit},{check}]));', '[{"isError":false},{"exit_code":0}]', []),
        (f'text(await {edit});text(await {check});', '{"isError":false}{"exit_code":0}', ["post_edit_check"]),
    ):
        conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=?",
                     (source, output))
        refresh_invocations(conn, {"sample"})
        leads = _discovery_session_leads(conn, "sample", None, None)
        assert [lead["kind"] for lead in leads] == expected
    conn.close()


def test_repeated_refresh_keeps_mixed_results_and_child_identity(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    add_call(conn, "sample", "call1", "")
    source = 'text(await Promise.all([tools.exec_command({cmd:"pytest tests"}),tools.exec_command({cmd:"ruff check src"})]));'
    conn.execute(
        "UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=?",
        (source, json.dumps([{"exit_code": 0}, {"exit_code": 1}])),
    )
    refresh_invocations(conn, {"sample"})
    changes = conn.total_changes
    refresh_invocations(conn, {"sample"})
    assert conn.total_changes == changes
    assert _top_tool_counts(conn, ["sample"]) == {"exec_command": 2}
    rows = conn.execute("SELECT * FROM tool_invocations ORDER BY wrapper_index")
    fields = [c[0] for c in rows.description]
    assessment = assess_execution(
        tools=[dict(zip(fields, r, strict=True)) for r in rows],
        edits=[],
        closed=True,
        input_identity=[],
    )
    assert assessment["verification"] == "failed"
    assert [(c["invocation_id"], c["exit_code"]) for c in assessment["checks"]] == [
        ("call1:invocation:0", 0),
        ("call1:invocation:1", 1),
    ]
    assert conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0] == 1

    # A broker child captured in the same execution cell owns its own evidence.
    conn.execute(
        "UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=?",
        (json.dumps({"cell.id": "cell", "call_id": "call1"}),),
    )
    add_call(
        conn,
        "sample",
        "call2",
        "pytest tests",
        attrs={"cell.id": "cell", "runtime_tool_call_id": "sub1"},
    )
    refresh_invocations(conn, {"sample"})
    assert set(conn.execute("SELECT id,parent_call_id FROM tool_invocations")) == {
        ("call2", "call1"),
        ("call1:invocation:1", "call1"),
    }
    changes = conn.total_changes
    refresh_invocations(conn, {"sample"})
    assert conn.total_changes == changes

    conn.close()


def test_migrate_repairs_legacy_version_62_and_backfills_native_lineage(tmp_path, monkeypatch):
    conn = connect_sqlite(tmp_path / "legacy.db")
    through_62 = [migration for migration in load_migrations() if migration.version <= 62]
    with monkeypatch.context() as context:
        context.setattr("reflect.store.migrate.load_migrations", lambda: through_62)
        migrate(conn)
    add_call(conn, "sample", "call1", "")
    conn.execute(
        "UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
        (json.dumps({"cell.id": "cell", "call_id": "call1"}),),
    )
    conn.execute(
        "UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=? WHERE id='call1'",
        ('text(await tools.exec_command({cmd:"pytest tests"}));', '{"exit_code":0}'),
    )
    add_call(conn, "sample", "call2", "pytest tests", result={"exit_code": 1},
             attrs={"cell.id": "cell", "runtime_tool_call_id": "child"})
    conn.execute("UPDATE tool_calls SET output_preview_redacted=NULL WHERE id='call2'")
    add_call(conn, "unrelated", "call3", "git status")
    refresh_invocations(conn, {"sample"})

    # Deployed versions recorded 62 without the native column, index, or updated view.
    conn.executescript("""
        DROP VIEW tool_invocations;
        DROP INDEX idx_wrapped_native;
        ALTER TABLE wrapped_invocations DROP COLUMN native_call_id;
        CREATE VIEW tool_invocations AS
        SELECT t.id,w.ordinal FROM tool_calls t LEFT JOIN wrapped_invocations w ON w.parent_call_id=t.id;
    """)
    install_evidence_revision_tracking(conn)
    wrappers = conn.execute("SELECT * FROM wrapped_invocations").fetchall()
    parents = conn.execute("SELECT * FROM broker_invocation_parents").fetchall()
    calls = conn.execute("SELECT * FROM tool_calls ORDER BY id").fetchall()

    assert migrate(conn) == list(range(63, LATEST_SCHEMA_VERSION + 1))
    assert conn.execute("SELECT * FROM wrapped_invocations").fetchall() == [(*wrappers[0], "call2", None)]
    assert conn.execute("SELECT * FROM broker_invocation_parents").fetchall() == parents
    assert conn.execute("SELECT * FROM tool_calls ORDER BY id").fetchall() == [(*call, None) for call in calls]
    assert conn.execute("""
        SELECT id,native_call_id FROM tool_invocations WHERE session_id='sample'
    """).fetchall() == [("call1:invocation:0", "call2")]
    assert conn.execute("""
        SELECT phase,session_id FROM pending_refresh WHERE phase='improvements'
    """).fetchall() == [("improvements", "sample"), ("improvements", "unrelated")]
    assert "idx_wrapped_native" in {row[1] for row in conn.execute("PRAGMA index_list(wrapped_invocations)")}
    assert "idx_broker_parent" in {row[1] for row in conn.execute("PRAGMA index_list(broker_invocation_parents)")}
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    revision_sql = "SELECT CAST(value AS INTEGER) FROM store_metadata WHERE key='canonical_mutation_revision'"
    revision = conn.execute(revision_sql).fetchone()[0]
    conn.execute("UPDATE wrapped_invocations SET native_call_id=NULL")
    assert conn.execute(revision_sql).fetchone()[0] == revision + 1
    assert migrate(conn) == []
    conn.close()


def test_broker_owner_lookup_keeps_cell_scope_and_rejects_ambiguous_owners(tmp_path):
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    for session, owner, child in (("one", "call1", "call2"), ("two", "call3", "call4")):
        add_call(conn, session, owner, "")
        conn.execute(
            "UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id=?",
            (json.dumps({"cell.id": "shared", "call_id": owner}), owner),
        )
        conn.execute("UPDATE tool_calls SET tool_name='exec' WHERE id=?", (owner,))
        add_call(conn, session, child, "pytest", attrs={"cell.id": "shared", "runtime_tool_call_id": child})

    refresh_invocations(conn, {"one", "two"})
    links = "SELECT child_call_id,parent_call_id FROM broker_invocation_parents ORDER BY child_call_id"
    assert conn.execute(links).fetchall() == [("call2", "call1"), ("call4", "call3")]

    add_call(conn, "one", "call5", "")
    conn.execute(
        "UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call5'",
        (json.dumps({"cell.id": "shared", "call_id": "call5"}),),
    )
    conn.execute("UPDATE tool_calls SET tool_name='exec' WHERE id='call5'")
    refresh_invocations(conn, {"one"})
    assert conn.execute(links).fetchall() == [("call4", "call3")]
    conn.close()
