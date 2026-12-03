"""Browser contracts for persisted discovery and reviewed draft actions."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_discovery_restores_job_and_runs_selected_project_harness():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for discovery browser contracts")
    source = Path("src/reflect/frontend/js_discovery.js")
    assert source.is_file(), "The Skills tab needs an authored discovery browser controller"
    script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const element = () => ({hidden:true,value:'',innerHTML:'',textContent:'',
  addEventListener(event,handler){this[event]=handler;},setAttribute(){},focus(){}});
const nodes = new Map();
const document = {visibilityState:'visible',addEventListener(){},getElementById(id){
  if (!nodes.has(id)) nodes.set(id,element());
  return nodes.get(id);
}};
const job = {job_id:'discovery-1',state:'running',arguments:{
  project_root:'/work/repo',period:'month',agent:'claude'
},created_at:'2026-11-24T09:00:00Z'};
const calls = [];
let severalChoices = false;
const context = {
  document, window:{setTimeout(){},clearTimeout(){}}, dashboardDocumentActive:true,
  reportSupportsServerFiltering:()=>true, isStaticDemo:()=>false, escHtml:value=>String(value || '').replaceAll('<','&lt;'),
  fmtWorkflowDate:value=>value, fmt:value=>value.toLocaleString('en-US'), URLSearchParams,
  invalidateImprovementData(){},refreshImprovementSurfaces:async()=>{},
  ledgerRequest:async(url,options)=>{
    calls.push([url,options]);
    if (url.startsWith('/api/jobs?')) return {jobs:[job]};
    if (url === '/api/jobs/discovery-1') return {...job,state:'succeeded',result:{
      candidate_ids:['new-1'],drafts:[{candidate_id:'new-1',title:'Review <headers>'}],
      already_known:[{candidate_id:'existing-1',title:'Previously staged',reason:'Matches a saved draft'}],
      scoped_session_count:12,evidence_session_count:4,prompt_bytes:1024,
      authoring_usage:{input_tokens:234,output_tokens:0,cached_input_tokens:null},
    }};
    if (url === '/api/discovery/harnesses' || url.startsWith('/api/discovery/harnesses?')) return {
      harnesses:[{id:'codex',label:'Codex',available:severalChoices,reason:severalChoices ? null : 'CLI unavailable'},
        {id:'claude',label:'Claude Code',available:true}],
      preferred:severalChoices ? null : 'claude',
    };
    if (url === '/api/discovery/harnesses/preference') return {};
    if (url === '/api/skills/discover') return {...job,job_id:'discovery-2',state:'queued'};
    throw new Error(url);
  }
};
vm.createContext(context);
vm.runInContext(source,context);
(async()=>{
  const panel = vm.runInContext('skillDiscovery',context);
  await panel.poll(true);
  assert.match(panel.jobDetails.innerHTML,/Running/);
  assert.equal(panel.project.value,'/work/repo');
  assert.equal(panel.period.value,'month');
  await panel.poll();
  assert.match(panel.jobDetails.innerHTML,/Review &lt;headers>/);
  assert.match(panel.jobDetails.innerHTML,/data-candidate-id="new-1"/);
  assert.match(panel.jobDetails.innerHTML,/Previously staged/);
  assert.match(panel.jobDetails.innerHTML,/Matches a saved draft/);
  assert.match(panel.jobDetails.innerHTML,/4 of 12 sessions supplied as evidence/);
  assert.match(panel.jobDetails.innerHTML,/1,024 prompt bytes/);
  assert.match(panel.jobDetails.innerHTML,/234 input tokens/);
  assert.match(panel.jobDetails.innerHTML,/0 output tokens/);
  assert.doesNotMatch(panel.jobDetails.innerHTML,/cached input tokens/);
  const cached = context.discoveryJobMarkup({state:'succeeded',result:{authoring_usage:{cached_input_tokens:21}}});
  assert.match(cached,/21 cached input tokens/);
  assert.doesNotMatch(cached,/\b0 (?:input|output) tokens/);
  const unknown = context.discoveryJobMarkup({state:'succeeded',result:{scoped_session_count:null,authoring_usage:{}}});
  assert.doesNotMatch(unknown,/sessions|prompt bytes|tokens/);
  await panel.loadHarnesses();
  assert.match(panel.harness.innerHTML,/disabled[^>]*>Codex/);
  assert.match(panel.harnessStatus.textContent,/CLI unavailable/);
  assert.equal(panel.harness.value,'claude');
  severalChoices = true;
  await panel.loadHarnesses();
  assert.match(panel.harness.innerHTML,/Select an agent CLI/);
  assert.equal(panel.harness.value,'');
  assert.equal(panel.run.disabled,true);
  await panel.submit();
  assert.match(calls.at(-1)[0],/harnesses\?/);
  panel.project.value = '';
  await panel.loadHarnesses();
  assert.equal(calls.at(-1)[0],'/api/discovery/harnesses');
  assert.equal(panel.harness.disabled,false);
  panel.harness.value = 'claude';
  panel.harness.change();
  assert.equal(panel.run.disabled,true);
  panel.project.value = '/work/repo';
  await panel.loadHarnesses();
  assert.equal(panel.harness.value,'claude');
  await panel.submit();
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-2))), ['/api/discovery/harnesses/preference',{
    method:'PUT',body:{project_root:'/work/repo',agent:'claude'}
  }]);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))), ['/api/skills/discover',{
    method:'POST',body:{project_root:'/work/repo',period:'month',agent:'claude'}
  }]);
  assert.match(panel.jobDetails.innerHTML,/Queued/);
  context.ledgerRequest = async () => { throw Object.assign(new Error('Not found'), {status:404}); };
  await panel.loadHarnesses();
  assert.equal(panel.harness.disabled,true);
  assert.match(panel.harnessStatus.textContent,/newer Reflect backend/);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script], input=json.dumps(source.read_text()), text=True,
        capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_discovery_review_links_exact_invocation_check_and_source_graph():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for discovery browser contracts")
    ledger = Path("src/reflect/frontend/js_ledger.js").read_text()
    source = ledger[ledger.index("function sessionInspectionUrl("):
                    ledger.index("function renderWorkflowSessionLedger(")]
    source += ledger[ledger.index("function renderDiscoveryEvidence("):
                     ledger.index("function beginLedgerRead(")]
    script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const context = {URL,window:{location:{href:'http://localhost/?tab=skills&workflow=old&agents=codex&range=7d'}},
  escHtml:String,compactLedgerId:String,humanizeLedgerLabel:String,ledgerSelectionParams:['workflow']};
vm.createContext(context);
vm.runInContext(source,context);
const origin = {rule_id:'discovered_reusable_workflow'};
const review = evidence => context.renderDiscoveryEvidence({source:origin,evidence});
const lead = review({session_ids:['evidence'],invocations:[{id:'exact-tool',tool:'shell',status:'ok'}],
  invocation_check_result:'passed'});
assert.match(lead,/Why this was suggested/);
assert.match(lead,/Captured check result · passed/);
assert.match(lead,/tab=sessions[^"]+session=evidence&evidence=exact-tool/);
assert.match(lead,/tab=explore[^"]+range=all&session=evidence&view=graph/);
assert.doesNotMatch(lead.match(/href="[^"]+">Open session graph/)[0],/agents=codex/);

const procedure = review({session_ids:['evidence'],examples:[{session_id:'evidence',execution_unit_id:'unit',
  verification:'passed',checks:[{invocation_id:'exact-check',step_id:'wrapper'},{step_id:'check-step'}]}]});
assert.match(procedure,/evidence=exact-check/);
assert.match(procedure,/evidence=check-step/);
assert.doesNotMatch(procedure,/evidence=wrapper/);
assert.equal(context.renderDiscoveryEvidence({source:{kind:'manual'}}),'');
"""
    result = subprocess.run(
        [node, "-e", script], input=json.dumps(source), text=True,
        capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_session_focus_resolves_exact_wrapped_invocation_inside_requested_session(tmp_path):
    from contextlib import closing

    from fastapi.testclient import TestClient
    from test_dashboard_sql_api import _publish_report, _seed_sql_report_db

    from reflect.dashboard_server import build_dashboard_app
    from reflect.store.sqlite import connect_sqlite

    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    with closing(connect_sqlite(db)) as conn:
        conn.execute("""INSERT INTO tool_calls(id,step_id,session_id,tool_name,created_at,updated_at)
            SELECT 'native-check',step_id,session_id,'second',created_at,updated_at FROM tool_calls WHERE id='tool-sql'""")
        conn.executemany(
            """INSERT INTO wrapped_invocations(
                   parent_call_id,ordinal,tool_name,status,attrs,input_hash,input_preview,output_preview,native_call_id)
               VALUES ('tool-sql',?,?,?,'{}',?,?,?,?)""",
            [(0, "first", "error", "a", "first command", "failed", None),
             (1, "second", "ok", "b", "second command", "verified", "native-check")],
        )
        conn.commit()
    _publish_report(db)
    with TestClient(build_dashboard_app(docs_dir=tmp_path, db_path=db)) as client:
        route = "/api/session/sess-sql"
        evidence = client.get(route, params={"evidence": "tool-sql:invocation:1"}).json()["focused_evidence"]
        assert evidence == {
            "id": "tool-sql:invocation:1", "kind": "invocation", "step_id": "tool-step-sql",
            "label": "second", "status": "ok", "wrapper_index": 1,
            "input": "second command", "result": "verified",
        }
        assert client.get(route, params={"evidence": "native-check"}).json()["focused_evidence"] == evidence
        step = client.get(route, params={"evidence": "tool-step-sql"}).json()["focused_evidence"]
        assert step["kind"] == "step"
        assert step["id"] == "tool-step-sql"
        assert client.get(route, params={"evidence": "not-in-session"}).json()["focused_evidence"] is None
        assert "focused_evidence" not in client.get(route).json()
