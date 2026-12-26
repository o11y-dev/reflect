"""Project selection scopes canonical membership and usage before rendering."""

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_dashboard_session_filters import _browser
from test_dashboard_sql_api import _publish_report

from reflect.dashboard_queries import build_dashboard_payload
from reflect.dashboard_server import build_dashboard_app
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite


@pytest.fixture
def project_db(tmp_path):
    db = tmp_path / "projects.db"
    now = "2026-05-01T12:00:00+00:00"
    with closing(connect_sqlite(db)) as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO agents(id,name,kind,created_at,updated_at) VALUES('agent','fixture','test',?,?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO agents(id,name,kind,created_at,updated_at) VALUES('other-agent','other-fixture','test',?,?)",
            (now, now),
        )
        for project, root in [
            ("project-a", "/fixture/team-a/service"),
            ("project-b", "/fixture/team-b/service"),
        ]:
            conn.execute(
                """INSERT INTO workspaces(id,root_path,path_hash,label,source_key,created_at,updated_at)
                VALUES(?,?,?,'service','code.workspace.root',?,?)""",
                (project, root, project, now, now),
            )
        for sid, project, input_tokens, output_tokens, cache_read, cost in [
            ("a1", "project-a", 8, 2, 20, 0.125),
            ("a2", "project-a", 8, 2, 20, 0.125),
            ("b1", "project-b", 18, 4, 28, 0.25),
            ("unknown", None, 2, 3, 0, 0.0625),
        ]:
            conn.execute(
                """INSERT INTO sessions(id,agent_id,workspace_id,started_at,ended_at,status,
                token_provenance,created_at,updated_at)
                VALUES(?,'agent',?, ?,?,'completed','local_telemetry',?,?)""",
                (sid, project, now, now, now, now),
            )
            conn.execute(
                """INSERT INTO steps(id,session_id,seq,type,started_at,ended_at,status,created_at,updated_at)
                VALUES(?,?,1,'llm_call',?,?,'ok',?,?)""",
                (sid, sid, now, now, now, now),
            )
            attrs = {
                "reflect.usage.input_semantics": "uncached",
                "reflect.usage.grain": "request",
                "reflect.cost.source": "provider",
                "gen_ai.usage.input_tokens": input_tokens,
                "gen_ai.usage.output_tokens": output_tokens,
                "gen_ai.usage.cache_read.input_tokens": cache_read,
                "gen_ai.usage.cache_creation.input_tokens": 0,
            }
            conn.execute(
                """INSERT INTO llm_calls(id,step_id,session_id,input_tokens,output_tokens,
                cache_read_input_tokens,estimated_cost_usd,raw_attrs_json,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (sid, sid, sid, input_tokens, output_tokens, cache_read, cost,
                 json.dumps(attrs), now, now),
            )
            conn.execute(
                """INSERT INTO steps(id,session_id,seq,type,started_at,status,created_at,updated_at)
                VALUES(?,?,2,'tool_call',?,'ok',?,?)""",
                (f"tool-{sid}", sid, now, now, now),
            )
            conn.execute(
                """INSERT INTO tool_calls(id,step_id,session_id,tool_name,tool_type,status,created_at,updated_at)
                VALUES(?,?,?,?,'file','ok',?,?)""",
                (f"tool-{sid}", f"tool-{sid}", sid, f"tool-{sid}", now, now),
            )
        conn.commit()
        conn.execute("UPDATE sessions SET agent_id='other-agent' WHERE id='a2'")
        conn.commit()
    _publish_report(db)
    return db


@pytest.fixture
def project_client(project_db):
    return TestClient(build_dashboard_app(docs_dir=project_db.parent, db_path=project_db))


def test_project_filter_keeps_same_named_folders_separate(project_client):
    data = project_client.get("/api/data", params={"range": "all", "project": "project-a"}).json()
    assert {s["id"] for s in data["sessions"]} == {"a1", "a2"}
    assert data["session_list_total"] == 2
    assert data["measurements"]["totals"]["estimated_cost_usd"] == pytest.approx(0.25)
    assert data["measurements"]["totals"]["cache_read_tokens"] == 40
    assert {p["id"]: p["root_path"] for p in data["projects"]} == {
        "project-a": "/fixture/team-a/service", "project-b": "/fixture/team-b/service",
    }


@pytest.mark.parametrize("project,expected", [("unassigned", {"unknown"}), ("missing-project", set())])
def test_missing_project_selection_never_falls_back_to_all_projects(project_client, project, expected):
    data = project_client.get("/api/data", params={"range": "all", "project": project}).json()
    assert {s["id"] for s in data["sessions"]} == expected
    assert data["session_list_total"] == len(expected)


def test_explore_usage_respects_project_and_excludes_another_projects_session(project_client):
    response = project_client.get(
        "/api/data", params={"tab": "explore", "view": "usage", "range": "all", "project": "project-b"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["measurements"]["totals"]["estimated_cost_usd"] == pytest.approx(0.25)
    assert data["measurements"]["totals"]["cache_read_tokens"] == 28
    outside = project_client.get(
        "/api/data", params={"tab": "explore", "view": "usage", "range": "all", "project": "project-b", "session": "a1"},
    ).json()
    assert outside["measurements"]["totals"]["estimated_cost_usd"] == 0


def test_project_pagination_keeps_complete_project_totals(project_db):
    pages = [build_dashboard_payload(project_db, project_id="project-a", range_name="all",
             limit=1, offset=offset, lazy_all_tabs=True) for offset in (0, 1)]
    assert [{s["id"] for s in page["sessions"]} for page in pages] == [{"a1"}, {"a2"}]
    for page in pages:
        assert page["session_list_total"] == 2
        assert page["measurements"]["totals"]["estimated_cost_usd"] == pytest.approx(0.25)


def test_tool_inventory_uses_the_same_project_population(project_client):
    response = project_client.get("/api/explore/tools", params={"range": "all", "project": "project-b"})
    assert response.status_code == 200
    assert response.json()["tools_by_count"] == {"tool-b1": 1}


def test_project_and_agent_filters_intersect(project_client):
    data = project_client.get("/api/data", params={
        "range": "all", "project": "project-a", "agents": "fixture",
    }).json()
    assert {s["id"] for s in data["sessions"]} == {"a1"}
    assert data["measurements"]["totals"]["estimated_cost_usd"] == pytest.approx(0.125)


def test_project_control_preserves_identity_and_updates_shared_filter_url():
    _browser(r"""
vm.runInContext(input.initialize+input.persist+input.clear+
  'globalThis.state=filterState;globalThis.persist=persistFilters;})();',context);
assert.equal(context.state.project,'project-b');
assert.ok(elements.get('filter-project').children.some(option=>option.value==='project-a'));
assert.ok(elements.get('filter-project').children.some(option=>option.value==='project-b'));
context.state.project='project-a';context.persist();
assert.equal(params.get('project'),'project-a');
assert.equal(params.get('session'),null);
elements.get('filter-clear').handlers.click();
assert.equal(context.state.project,'all');
assert.equal(params.get('project'),null);
""", query="report=/api/data&tab=sessions&range=all&project=project-b&session=old", payload={
        "sql_backed": True, "range": "all", "sessions": [], "projects": [
            {"id": "project-a", "root_path": "/fixture/team-a/service", "label": "service"},
            {"id": "project-b", "root_path": "/fixture/team-b/service", "label": "service"},
        ],
    })


def test_project_only_empty_results_are_marked_as_filtered():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    render = source[source.index("  function renderSessionList("):
                    source.index("  let previousNavigationMarkup;")]
    _browser(r"""
let changed;
Object.assign(context,{
  filterState:{q:'',agents:new Set(),model:'all',project:'missing-project',status:'all',range:'all',sort:'recent'},
  filteredSessions:()=>[],filteredDashboardSessions:[],sessions:[],publishedSessionTotal:0,fmt:String,
  listHead:element('sb-list-head'),listView:{hidden:true},detailView:{hidden:true},
  publishExploreMatchingCount:()=>{},CustomEvent:class {constructor(name,options){this.detail=options.detail;}},
});
context.document.dispatchEvent=event=>{changed=event.detail;};
vm.runInContext(input.render,context);context.renderSessionList();
assert.equal(changed.filters.project,'missing-project');
assert.equal(changed.hasFilters,true,'an empty project scope must not be presented as an empty database');
""", render=render)
