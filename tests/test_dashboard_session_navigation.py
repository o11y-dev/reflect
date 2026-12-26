"""Run session navigation and asynchronous detail-loading contracts in Node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


def _run_browser_contract(scenario: str, **data) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser session contract checks")
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    navigation = source[source.index("function syncSessionRoute("):
                        source.index("// Pill click")]
    table_rows = source[source.index("function sessionListIdentity("):
                        source.index("function renderSessionQualityBadge(")]
    navigation = Path("src/reflect/frontend/js_demo.js").read_text() + "\n" + table_rows + navigation
    detail_start = re.search(r"(?:async )?function tryLoadFullDetail\(", source)
    assert detail_start is not None
    detail = source[detail_start.start():source.index("\n  document.addEventListener('dashboard-route-changed'")]
    script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const rendered = [], tabs = [], timersCleared = [];
const listeners = new Map();
let scroller = {scrollTop:173};
const detailElement = {querySelector:() => scroller};
const listEl={listeners:{},addEventListener:(name,fn)=>{listEl.listeners[name]=fn;},querySelector:()=>null,querySelectorAll:()=>[]};
const detailView={hidden:false,scrollIntoView:()=>{}};
const button={focus:()=>{}}, defaultElement={addEventListener:()=>{},focus:()=>{},setAttribute:()=>{}};
let reloads = 0, listRenders = 0;
const params = new URLSearchParams('agents=cursor&session=one');
const sessions = [{id:'short-one', full_id:'one'}, {id:'short-two', full_id:'two'}];
const response = (status, body) => ({status, ok:status === 200, json:async () => body});
const context = {
  refreshSessionNavigation:async()=>{},addSessionFilters:()=>{},
  sessions, selectedIdx:0, dashboardSelectedSessionId:'one', AbortController,AbortSignal,URL,dashboardDocumentActive:true,
  currentParams:()=>params,listEl,listView:{hidden:false,setAttribute:()=>{}},detailView,returnButton:defaultElement,listHead:{},
  initialSessionId:'one',readFilters:()=>({range:'7d',project:'all'}),sessionIndex:id=>sessions.findIndex(item=>item.full_id===id || item.id===id),
  searchInput:{},modelSelect:{},projectSelect:{},statusSelect:{},rangeSelect:{},sortSelect:{},updateDashboardViewScope:()=>{},
  focusedSessionId:'', sessionListScroll:null,updateDashboardHeaderRange:()=>{},
  filterState:{range:'7d'},
  D:{sessions, _navigationCompletedAt:'2026-01-01T00:00:00Z'},
  document:{addEventListener:(name, listener) => listeners.set(name, listener),
    getElementById:id => id === 'sb-detail' ? detailElement
      : id === 'tab-sessions' ? {classList:{contains:() => true}} : defaultElement},
  navigationSnapshotLabel:() => 'report completed 2026-01-01',
  window:{scrollY:0, history:{}, setTimeout:() => 42, clearTimeout:id => timersCleared.push(id),
    addEventListener:(name,listener)=>listeners.set(name,listener)},
  activateTab:tab => tabs.push(tab),
  renderSessionList:() => {listRenders += 1;},
  renderSessionDetail:session => {rendered.push(session); scroller = {scrollTop:0};},
  updateUrlParams:fn => fn(params),
  reportSupportsServerFiltering:() => true,
  scheduleDashboardReload:() => {reloads += 1;},
  normalizeLoadedConversation:events => events,
  getEstimatedSessionTokens:() => null,
};
vm.createContext(context);
vm.runInContext(input.navigation + '\n' + input.detail, context);
(async () => {
""" + scenario + r"""
})().then(() => process.stdout.write('browser-contract-ok\n'))
  .catch(error => {console.error(error); process.exitCode = 1;});
"""
    result = subprocess.run(
        [node, "-e", script],
        input=json.dumps({"navigation": navigation, "detail": detail, **data}),
        text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "browser-contract-ok" in result.stdout, "asynchronous browser contract did not finish"


def test_session_selection_opens_detail_without_reloading_dashboard():
    _run_browser_contract(r"""
context.publishedDates={};
context.publishedNavigationUrl='same';
context.navigationUrl=()=> 'same';
context.navigationState='';
listEl.listeners.click({target:{closest:()=>({dataset:{sessionId:'two'}})}});
assert.equal(context.selectedIdx, 1);
assert.equal(context.dashboardSelectedSessionId, 'two');
assert.equal(params.get('session'), 'two');
assert.equal(params.get('agents'), 'cursor');
assert.equal(params.get('range'), '7d', 'selection preserves the current window before a reload');
assert.equal(params.get('tab'), 'sessions');
assert.equal(listRenders, 1);
assert.equal(rendered.at(-1), sessions[1]);
assert.equal(reloads, 0, 'session selection must not replace the whole dashboard');
""")


def test_session_table_expands_exact_parent_branches_and_keeps_orphan_rows():
    _run_browser_contract(r"""
const rows = [
  {id:'worker', parent_session_id:'root'},
  {id:'orphan', parent_session_id:'outside-scope'},
  {id:'nested', parent_session_id:'worker'},
  {id:'root'},
  {id:'another-root'},
];
const visible = expanded => JSON.parse(JSON.stringify(context.sessionTableRows(rows, id => expanded.includes(id))
  .map(({session, depth, childCount, expanded}) => [session.id, depth, childCount, expanded])));
assert.deepEqual(visible([]), [['orphan',0,0,false], ['root',0,1,false], ['another-root',0,0,false]]);
assert.deepEqual(visible(['root']), [['orphan',0,0,false], ['root',0,1,true], ['worker',1,1,false], ['another-root',0,0,false]]);
assert.deepEqual(visible(['root','worker']), [['orphan',0,0,false], ['root',0,1,true], ['worker',1,1,true], ['nested',2,0,false], ['another-root',0,0,false]]);
context.expandedSessionGroups = new Map();
context.filteredSessions = () => rows;
let tableRenders = 0;
context.renderSessionTable = () => {tableRenders += 1;};
const toggle = {target:{closest:selector => selector === '[data-session-branch]'
  ? {dataset:{sessionBranch:'root'},getAttribute:() => 'false'} : null}};
listEl.listeners.click(toggle);
assert.equal(context.expandedSessionGroups.get('root'), true);
assert.equal(tableRenders, 1);
assert.equal(listRenders, 0, 'a disclosure should only redraw the table');
assert.equal(params.get('session'), 'one', 'expansion should not open session details');
""")


@pytest.mark.parametrize("failure", ["preparing", "not-found", "network"])
def test_detail_failure_exposes_retry_and_clears_loading(failure):
    _run_browser_contract(r"""
let resolveFetch, rejectFetch;
context.fetch = () => new Promise((resolve, reject) => {resolveFetch=resolve; rejectFetch=reject;});
const button = {disabled:false, textContent:'Retry telemetry load'};
const request = context.tryLoadFullDetail('one', button);
assert.equal(typeof request?.then, 'function', 'detail loader must return its request promise');
assert.equal(sessions[0]._loadingDetail, true);
if (input.failure === 'network') rejectFetch(new TypeError('Failed to fetch'));
else resolveFetch(response(input.failure === 'preparing' ? 503 : 404,
  input.failure === 'preparing' ? {state:'preparing', error:'The report is preparing'} : {error:'Not found'}));
await request;
assert.equal(sessions[0]._loadingDetail, false);
assert.ok(!sessions[0]._fullLoaded);
assert.equal(button.disabled, false);
assert.equal(rendered.at(-1), sessions[0]);
const message = String(sessions[0]._detailLoadError || '');
assert.ok(message, 'failed automatic loading needs a visible session error');
assert.match(message, input.failure === 'preparing' ? /refresh|prepar/i
  : input.failure === 'not-found' ? /not found/i : /retry|try again|network|fetch/i);
assert.ok(timersCleared.length > 0, 'request timeout must be cleared after failure');
""", failure=failure)


@pytest.mark.parametrize("status", [200, 503])
def test_detail_response_does_not_render_over_newer_selection(status):
    _run_browser_contract(r"""
let resolveFetch;
context.fetch = () => new Promise(resolve => {resolveFetch=resolve;});
const request = context.tryLoadFullDetail('one', null);
assert.equal(typeof request?.then, 'function');
context.selectedIdx = 1;
rendered.length = 0;
resolveFetch(response(input.status, input.status === 200
  ? {events:[{type:'response', preview:'Old session response'}], measurements:{tokens:12}}
  : {state:'preparing'}));
await request;
assert.equal(rendered.length, 0, 'an older request must not replace the selected session panel');
assert.equal(sessions[0]._loadingDetail, false);
assert.ok(!sessions[1]._fullLoaded);
if (input.status === 200) {
  assert.equal(sessions[0]._fullLoaded, true);
  assert.equal(sessions[0].conversation[0].preview, 'Old session response');
} else {
  assert.ok(sessions[0]._detailLoadError);
  assert.ok(!sessions[0]._fullLoaded);
}
""", status=status)


def test_explicit_detail_retry_clears_previous_error_and_can_succeed():
    _run_browser_contract(r"""
context.fetch = async () => response(503, {state:'preparing'});
await context.tryLoadFullDetail('one', null);
assert.ok(sessions[0]._detailLoadError);
let resolveFetch;
context.fetch = () => new Promise(resolve => {resolveFetch=resolve;});
const button = {disabled:false, textContent:'Retry telemetry load'};
const retry = context.tryLoadFullDetail('one', button);
assert.equal(typeof retry?.then, 'function');
assert.ok(!sessions[0]._detailLoadError, 'explicit retry must clear the prior failure');
assert.equal(sessions[0]._loadingDetail, true);
resolveFetch(response(200, {events:[{type:'response', preview:'Recovered'}], assessments:[]}));
await retry;
assert.equal(sessions[0]._loadingDetail, false);
assert.equal(sessions[0]._fullLoaded, true);
assert.ok(!sessions[0]._detailLoadError);
assert.equal(sessions[0].conversation[0].preview, 'Recovered');
assert.equal(rendered.at(-1), sessions[0]);
""")




def test_captured_activity_stays_available_while_analysis_refreshes():
    _run_browser_contract(r"""
sessions[0]._detailTab = 'conversation';
sessions[0].assessments = [{outcome:'success'}];
sessions[0].measurements = {tokens:999};
sessions[0].git_activity = {total_operations:9};
sessions[0].insights = [{title:'old analysis'}];
context.fetch = async () => response(200, {derived_state:'preparing', session:{id:'one',agent:'codex'},
  conversation:[{type:'tool_result',success:null,preview:'Captured output'}],
  telemetry:{spans:[{id:'observed'}]},tool_inventory:{tools:[{name:'Read',count:1}]}});
await context.tryLoadFullDetail('one', null);
assert.equal(sessions[0].agent, 'codex');
assert.equal(sessions[0]._activityLoaded, true);
assert.equal(sessions[0]._fullLoaded, false);
assert.equal(sessions[0].derived_state, 'preparing');
assert.equal(sessions[0]._detailTab, 'conversation');
assert.equal(sessions[0].conversation[0].success, null);
assert.equal(sessions[0].tool_inventory.tools[0].count, 1);
assert.equal(scroller.scrollTop, 173, 'asynchronous activity load preserves reader position');
for (const key of ['measurements','git_activity','insights','assessments']) assert.ok(!Object.hasOwn(sessions[0],key));
assert.equal(context.D._navigationFromCache, true);
context.fetch = async () => response(200, {derived_state:'ready',session:{id:'one',agent:'codex'},
  conversation:[{type:'response',preview:'Published'}],measurements:{tokens:12},assessments:[]});
let prevented = false;
listeners.get('reflect-snapshot-published')({preventDefault:()=>{prevented=true;}});
await new Promise(resolve=>setImmediate(resolve));
assert.equal(prevented, true);
assert.equal(sessions[0]._fullLoaded, true);
assert.equal(sessions[0].measurements.tokens, 12);
assert.equal(sessions[0]._detailTab, 'conversation');
assert.equal(scroller.scrollTop, 173);
assert.equal(context.D._navigationCompletedAt, '2026-01-01T00:00:00Z');
assert.equal(reloads, 0);
""")


def test_publication_during_detail_request_revalidates_after_partial_response():
    _run_browser_contract(r"""
let resolveFirst, calls = 0;
context.fetch = () => {
  calls += 1;
  return calls === 1 ? new Promise(resolve=>{resolveFirst=resolve;})
    : Promise.resolve(response(200,{derived_state:'ready',conversation:[],measurements:{tokens:7}}));
};
const first = context.tryLoadFullDetail('one', null);
listeners.get('reflect-snapshot-published')({preventDefault:()=>{}});
assert.equal(calls, 1, 'publication must not duplicate an active detail load');
resolveFirst(response(200,{derived_state:'preparing',conversation:[{type:'response',preview:'Captured'}]}));
await first;
await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls, 2);
assert.equal(sessions[0]._fullLoaded, true);
assert.deepEqual(sessions[0].conversation, []);
assert.equal(sessions[0].measurements.tokens, 7);
""")


@pytest.mark.parametrize("cancelled", [False, True])
def test_navigation_suspends_queued_detail_retry_until_bfcache_restoration(cancelled):
    _run_browser_contract(r"""
let resolveFirst, rejectFirst, calls = 0;
context.fetch = () => {
  calls += 1;
  return calls === 1 ? new Promise((resolve,reject)=>{resolveFirst=resolve;rejectFirst=reject;})
    : Promise.resolve(response(200,{derived_state:'ready',conversation:[],measurements:{tokens:8}}));
};
const first = context.tryLoadFullDetail('one', null);
listeners.get('reflect-snapshot-published')({preventDefault:()=>{}});
assert.equal(sessions[0]._refreshDetailAfterLoad, true);
context.dashboardDocumentActive = false;
if (input.cancelled) rejectFirst(Object.assign(new Error('Navigation cancelled fetch'),{name:'AbortError'}));
else resolveFirst(response(200,{derived_state:'preparing',conversation:[]}));
await first;
await context.tryLoadFullDetail('one', null);
assert.equal(calls, 1, 'old finally and direct requests must not start reads after pagehide');
assert.equal(rendered.length, 0, 'old completion must not rerender the unloading document');
assert.equal(sessions[0]._refreshDetailAfterLoad, true, 'deferred work survives BFCache');
context.dashboardDocumentActive = true;
listeners.get('pageshow')({persisted:false});
assert.equal(calls, 1, 'ordinary pageshow must not introduce a new retry');
listeners.get('pageshow')({persisted:true});
listeners.get('pageshow')({persisted:true});
await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls, 2, 'BFCache resumes the queued read exactly once');
assert.equal(sessions[0]._fullLoaded, true);
assert.equal(sessions[0].measurements.tokens, 8);
assert.ok(!sessions[0]._refreshDetailAfterLoad);
""", cancelled=cancelled)


def test_partial_detail_retains_only_previous_observed_usage():
    _run_browser_contract(r"""
context.fetch=async()=>response(200,{derived_state:'ready',usage_state:'ready',
  measurements:{tokens:41},git_activity:{total_operations:3},total_cost_usd:2,
  assessments:[{outcome:'success'}],insights:[{title:'Old assessment'}]});
await context.tryLoadFullDetail('one',null);
const loadedAt=sessions[0]._usageLoadedAt;
assert.ok(loadedAt);
context.fetch=async()=>response(200,{derived_state:'preparing',usage_state:'preparing',
  conversation:[{type:'response',preview:'New captured activity'}]});
await context.tryLoadFullDetail('one',null);
assert.equal(sessions[0]._retainedUsage,true);
assert.equal(sessions[0]._usageLoadedAt,loadedAt);
assert.equal(sessions[0].measurements.tokens,41);
assert.equal(sessions[0].git_activity.total_operations,3);
assert.equal(sessions[0].total_cost_usd,2);
assert.ok(!Object.hasOwn(sessions[0],'assessments'));
assert.ok(!Object.hasOwn(sessions[0],'insights'));
context.fetch=async()=>response(200,{derived_state:'ready',usage_state:'ready',measurements:{tokens:42}});
await context.tryLoadFullDetail('one',null);
assert.equal(sessions[0]._retainedUsage,false);
assert.equal(sessions[0].measurements.tokens,42);
assert.ok(!Object.hasOwn(sessions[0],'git_activity'),'successful response can remove prior evidence');
""")


def test_uncached_deep_link_uses_identity_only_navigation_entry():
    _run_browser_contract(r"""
context.publishedDates={};
context.publishedNavigationUrl='same';
context.navigationUrl=()=> 'same';
context.navigationState='';
params.set('session','not-in-cache');
context.syncSessionRoute();
const linked = sessions.at(-1);
assert.equal(linked.id, 'not-in-cache');
assert.equal(linked.full_id, 'not-in-cache');
assert.equal(linked._navigationOnly,true);
for (const key of ['input_tokens','output_tokens','event_count','total_cost_usd','quality_score','is_completed']) {
  assert.ok(!Object.hasOwn(linked,key), 'identity must not manufacture summary fields: '+key);
}
assert.equal(rendered.at(-1),linked);
""")


def test_pending_analysis_does_not_render_unknown_outcome_or_zero_git_activity():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    rendering = source[source.index("  function renderObservedMeasurements("):
                       source.index("  function renderSessionChangesPanel(")]
    _run_browser_contract(r"""
vm.runInContext(input.rendering,context);
const partial = {derived_state:'preparing',measurements:{metrics:{}},git_activity:{total_operations:0}};
assert.equal(context.renderObservedMeasurements(partial),'');
const git = context.renderGitActivity(partial);
assert.match(git,/refreshing/);
assert.ok(!/0 captured|No Git|unknown/.test(git));
""", rendering=rendering)


def test_identity_only_and_preparing_detail_hide_unpublished_summary_fields():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    rendering = source[source.index("  function renderSessionDetail("):
                       source.index("  function getEventNodeColor(")]
    rendering += source[source.index("  function renderQualityPanel("):
                        source.index("  function renderTelemetryCockpit(")]
    _run_browser_contract(r"""
const detail = {innerHTML:'',querySelector:()=>null,querySelectorAll:()=>[]};
Object.assign(context,{document:{getElementById:()=>detail},activeConversationPlayhead:null,
  currentParams:()=>new URLSearchParams(),colorForAgent:()=>'',formatAgentLabel:()=>'',
  sessionCostPresentation:()=>({status:'unavailable',reason:'missing',label:'Unavailable'}),
  sqlTab:()=>({}),escHtml:String,fmt:String,fmtDur:String,fmtTokenShort:String,
  renderObservedMeasurements:()=>'',renderConversationThread:()=>'',renderSessionTimelinePanel:()=>'',renderConversationCasefile:()=>''});
vm.runInContext(input.rendering,context);
for (const extra of [{_navigationOnly:true},{derived_state:'preparing'}]) {
  context.renderSessionDetail({id:'linked',full_id:'linked',_activityLoaded:true,...extra});
  assert.ok(!/Duration:|Events:|Cost:|quality-score-value|Task outcome: unknown/.test(detail.innerHTML));
  assert.match(detail.innerHTML,extra._navigationOnly ? /summary unavailable/i : /Captured activity available; analysis is refreshing/);
}
""", rendering=rendering)


def test_detail_does_not_anchor_elapsed_time_on_an_inferred_event():
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    rendering = source[source.index('  function renderSessionDetail('):source.index('  function getEventNodeColor(')]
    rendering += source[source.index('  function conversationObservedTime('):source.index('  function renderConversationMessage(')]
    start = source.index('  function parseEventTs(')
    rendering += source[start:source.index('\n  function ',start+10)]
    _run_browser_contract(r"""
const detail={innerHTML:'',querySelector:()=>null,querySelectorAll:()=>[]};
let gutter='';
Object.assign(context,{document:{getElementById:()=>detail},activeConversationPlayhead:null,
  currentParams:()=>new URLSearchParams(),colorForAgent:()=>'',formatAgentLabel:()=>'',
  sessionCostPresentation:()=>({status:'unavailable',reason:'missing',label:'Unavailable'}),
  sqlTab:()=>({}),escHtml:String,fmt:String,fmtDur:String,fmtTokenShort:String,
  fmtRelTime:value=>'elapsed '+value,renderObservedMeasurements:()=>'',
  renderConversationThread:(session,events,anchor)=>{gutter=context.conversationTimeLabel(events[1],anchor);return '';},
  renderSessionTimelinePanel:()=>'',renderConversationCasefile:()=>''});
vm.runInContext(input.rendering,context);
context.renderSessionDetail({id:'mixed',_activityLoaded:true,conversation:[
  {type:'prompt',ts:1000000,time_provenance:'inferred'},
  {type:'response',ts:1005000,time_provenance:'observed'},
]});
assert.doesNotMatch(gutter,/elapsed/,'inferred first event cannot establish an elapsed anchor');
""",rendering=rendering)


def test_unknown_tool_result_status_is_not_converted_to_pass_or_failure():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    functions = []
    for name in ("normalizeLoadedConversation", "getEventNodeColor", "sessionTimelineEventLabel"):
        start = source.index(f"  function {name}(")
        functions.append(source[start:source.index("\n  function ", start + 10)])
    _run_browser_contract(r"""
Object.assign(context,{parseEventTs:()=>1,stringifyEventContent:String,
  EVENT_COLORS:{tool_call:'observed',tool_result_ok:'passed',tool_result_fail:'failed'}});
vm.runInContext(input.functions,context);
for (const value of [undefined,null]) {
  const normalized = context.normalizeLoadedConversation([{type:'tool_result',success:value}],[])[0];
  assert.equal(normalized.success,null);
  assert.equal(context.getEventNodeColor(normalized),'observed');
  assert.match(context.sessionTimelineEventLabel(normalized),/^Result observed/);
}
""", functions="\n".join(functions))


def test_execution_discloses_each_invocations_own_evidence():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    renderer = source[source.index("  function renderConversationActivity("):
                      source.index("  function renderConversationDivider(")]
    renderer += source[source.index("  function renderSessionToolsPanel("):
                       source.index("  function renderObservedMeasurements(")]
    _run_browser_contract(r"""
Object.assign(context,{
  fmt:String,fmtDur:String,fmtRelTime:String,getEventNodeColor:()=>'orange',
  escHtml:value=>String(value).replaceAll('<','&lt;').replaceAll('>','&gt;'),
  highlightConversationText:String,
  deriveToolInventory:()=>({tools:[],skills:[],skill_attempts:[],subagents:[],mcp_tools:[]}),
});
vm.runInContext(input.renderer,context);
const shell = {type:'tool_call',tool_name:'exec_command',
  invocation:{id:'outer',name:'exec_command',command:'run-all',result:'outer only',status:'ok',exit_code:0},
  children:[
    {id:'first',name:'exec_command',command:'first-command',result:'first only',status:'error',exit_code:7},
    {id:'second',name:'exec_command',command:'second-command',result:'',status:'unknown',exit_code:null},
  ]};
const mcp = {type:'mcp_call',tool_name:'mcp__server__lookup',
  invocation:{id:'direct',name:'mcp__server__lookup',input:{key:'<literal>'},result:{found:2},status:'ok'}};
const session = {conversation:[shell,mcp,{type:'tool_result',tool_name:'exec_command'}]};
const panel = context.renderSessionToolsPanel(session);
assert.match(panel,/2 top-level calls/);
assert.match(panel,/2 child calls/);
assert.match(panel,/Wrapper succeeded/);
assert.match(panel,/Succeeded/);
assert.doesNotMatch(panel,/outer only|first only|&lt;literal&gt;/);
context.sessions[0].conversation = session.conversation;
const reveal = (index, child, wrapper) => {
  let html = '';
  const row = {open:true,dataset:{invocationEvent:index,invocationChild:child,invocationWrapper:wrapper},children:[{}],
    insertAdjacentHTML:(position,text)=>{ html = text; }};
  context.onInvocationToggle({target:row});
  return html;
};
const topLevel = reveal(0);
assert.match(topLevel,/first-command[\s\S]*second-command[\s\S]*Wrapper input and result/);
assert.doesNotMatch(topLevel,/first only|outer only/);
assert.match(reveal(0,undefined,''),/run-all[\s\S]*outer only/);
assert.match(reveal(0,0),/first only[\s\S]*Exit code 7/);
assert.match(reveal(0,1),/Result not captured[\s\S]*Exit code unknown/);
assert.match(topLevel,/Outcome unknown/);
assert.match(topLevel,/Failed/);
assert.match(reveal(1),/Arguments[\s\S]*&lt;literal&gt;[\s\S]*"found": 2/);
assert.doesNotMatch(context.renderSessionToolsPanel({conversation:[]}),/0 top-level calls/);
""", renderer=renderer)


def test_conversation_counts_mcp_companions_as_events_only():
    source = Path("src/reflect/frontend/js_sessions.js").read_text()
    renderer = source[source.index("  function isConversationCall("):
                      source.index("  function renderConversationThread(")]
    renderer += source[source.index("  function renderConversationCasefile("):
                       source.index("  function sessionTimelineEventLabel(")]
    renderer += source[source.index("  function normalizeLoadedConversation("):
                       source.index("  function telemetryMatchBeat(")]
    _run_browser_contract(r"""
Object.assign(context,{fmt:String,escHtml:String,parseEventTs:()=>1,stringifyEventContent:()=> '',
  renderConversationActivity:(_session,event)=>event.tool_name,renderConversationReaderToolbar:()=>''});
vm.runInContext(input.renderer,context);
const events = context.normalizeLoadedConversation([
  {type:'tool_call',tool_name:'lookup',invocation:{id:'owned',result:'captured'},children:[{id:'child'}]},
  {type:'mcp_call',tool_name:'companion',invocation:null},
  {type:'mcp_call',tool_name:'historical'},
],[]);
assert.equal(events[0].invocation.result,'captured');
assert.equal(events[0].children[0].id,'child');
assert.equal(events[1].invocation,null);
assert.equal(Object.hasOwn(events[2],'invocation'),false);
const group = context.renderActivityGroup({},events,0,0);
assert.match(group,/2 calls · 3 events · lookup, historical/);
assert.match(group,/companion/);
assert.match(context.renderConversationCasefile({},events,''),/>2<\/span> tool calls/);
""", renderer=renderer)


def test_inbox_distinguishes_pending_retained_and_successful_empty_data():
    source = Path("src/reflect/frontend/js_impact.js").read_text()
    renderer = source[source.index("function buildImprovementSurfaces()"):
                      source.index("\nbuildImprovementSurfaces();")]
    renderer += source[source.index("function analysisTable("):source.index("function analysisToggle(")]
    _run_browser_contract(r"""
const panels = Object.fromEntries(['inbox','workflows','skills','impact'].map(name => {
  const classes = new Set(), children = [];
  return ['tab-'+name, {classes,children,
    classList:{toggle:(value,active)=>active ? classes.add(value) : classes.delete(value)},
    querySelector:()=>children[0] || null, prepend:child=>children.unshift(child),
  }];
}));
const count = {firstChild:{textContent:'0'}}, ledger = {innerHTML:''}, loops = {innerHTML:''};
context.document = {
  getElementById:id=>panels[id] || ({'finding-count':count,'finding-ledger':ledger,'loop-ledger':loops}[id]) || null,
  createElement:()=>({hidden:false,attributes:{},setAttribute(name,value){this.attributes[name]=value;}}),
  querySelectorAll:()=>[],
};
context.sortObservedLoops=items=>items;
context.groupImpactMeasurements=items=>items.map(item=>[item]);
context.currentParams=()=>new URLSearchParams();
context.escHtml=value=>String(value);
context.fmt=value=>String(value);
const resources = Object.fromEntries(['findings','loops','workflows','skills','impact','rules'].map(name=>[name,{state:'preparing',loaded_at:null}]));
context.IMPROVEMENT_DATA={resources,observations:[]};
vm.runInContext(input.renderer,context);
context.buildImprovementSurfaces();
assert.equal(count.firstChild.textContent,'—');
assert.match(ledger.innerHTML,/Findings are updating/);
assert.ok(!ledger.innerHTML.includes('Inbox is clear'));
assert.ok(!panels['tab-inbox'].classes.has('evidence-unavailable'),'first load keeps Inbox visible');
assert.ok(panels['tab-impact'].classes.has('evidence-unavailable'),'unknown impact stays gated');
assert.match(panels['tab-inbox'].children[0].innerHTML,/retry-improvements/);

context.IMPROVEMENT_DATA.observations=[{id:'observed',title:'Retained finding',status:'new'}];
resources.findings={state:'ready',loaded_at:'2026-11-08T09:00:00Z'};
context.buildImprovementSurfaces();
assert.match(ledger.innerHTML,/Retained finding/);
assert.equal(count.firstChild.textContent,'1');
assert.match(loops.innerHTML,/Loops are updating/);
assert.ok(!panels['tab-inbox'].classes.has('evidence-unavailable'),'other unavailable surfaces do not hide findings');

resources.findings.state='preparing';
context.buildImprovementSurfaces();
assert.match(ledger.innerHTML,/Retained finding/);
assert.match(panels['tab-inbox'].children[0].innerHTML,/last loaded/);
assert.equal(count.firstChild.textContent,'1');
assert.equal(panels['tab-inbox'].children.length,1,'retries must reuse the notice');

context.IMPROVEMENT_DATA.observations=[];
resources.findings.state='ready';resources.loops.state='ready';
context.buildImprovementSurfaces();
assert.match(ledger.innerHTML,/Inbox is clear/);
assert.equal(count.firstChild.textContent,'0');
assert.equal(panels['tab-inbox'].children[0].hidden,true);
for (const name of ['workflows','impact']) {
  resources[name]={state:'preparing',loaded_at:'2026-11-08T09:00:00Z'};
}
context.buildImprovementSurfaces();
for (const name of ['workflows','impact']) {
  assert.ok(!panels['tab-'+name].classes.has('evidence-unavailable'));
  assert.match(panels['tab-'+name].children[0].innerHTML,/Historical results.*current evidence/);
}
""", renderer=renderer)


def test_cached_workflow_evidence_never_enables_a_new_review():
    source = Path("src/reflect/frontend/js_ledger.js").read_text()
    review = source[source.index("function staleEvidenceNotice("):
                    source.index("async function showObservationEvidence(")]
    review += source[source.index("async function showWorkflowReview("):
                     source.index("async function submitSessionFeedback(")]
    review += next(line for line in source.splitlines() if line.startswith("const ledgerSelectionParams"))
    impact = Path("src/reflect/frontend/js_impact.js").read_text()
    review += impact[impact.index("function workflowTableName("):impact.index("function impactOutcome(")]
    _run_browser_contract(r"""
const dialogs=[];
context.openLedgerDialog=dialog=>dialogs.push(dialog);
context.IMPROVEMENT_DATA={workflows:[{id:'workflow'}],resources:{workflows:{state:'ready'}}};
context.window.location={origin:'http://localhost'};context.URL=URL;
context.escHtml=String;
context.fmt=String;context.humanizeLedgerLabel=String;context.humanizeLedgerText=String;
context.ledgerWorkspaceName=String;context.ledgerDialog={dataset:{}};
context.workflowSourcePresentation=()=>({label:'Workflow',detail:'Recorded procedure'});
context.renderWorkflowSessionLedger=()=>'<div>Retained evidence</div>';
context.renderWorkflowSteps=()=>'<div>Recorded steps</div>';
context.ledgerRequest=async url=>url.includes('/preview')
  ? {checks:{apply_allowed:true}} : {publication:{state:'stale'},support_execution_unit_count:10};
vm.runInContext(input.review,context);
await context.showWorkflowReview('workflow');
assert.equal(dialogs.at(-1).title,'workflow');
assert.match(dialogs.at(-1).body,/Historical evidence/);
assert.match(dialogs.at(-1).body,/Recorded steps/);
assert.match(dialogs.at(-1).body,/Retained evidence/);
assert.ok(!dialogs.at(-1).actions.includes('data-ledger-action="apply"'));
assert.ok(!dialogs.at(-1).body.includes('workflow-content-editor'));
""", review=review)


def test_navigation_refresh_preserves_selection_and_discards_old_scope():
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    refresh = source[source.index('  function navigationUrl()'):source.index('  function updateAgentPills()')]
    _run_browser_contract(r'''
let url='http://localhost/api/data?agents=cursor', resolveOld, renders=0;
context.reportUrlWithCurrentFilters=()=>url;
context.hideReportLoader=()=>{};
context.renderSessionList=()=>{renders++;};
context.reportReadResponse=()=>new Promise(resolve=>{resolveOld=resolve;});
vm.runInContext(input.refresh,context);
const old=context.refreshSessionNavigation();
await Promise.resolve();
url='http://localhost/api/data?agents=codex';
context.reportReadResponse=async()=>response(200,{sessions:[{id:'short-two',full_id:'two'},{id:'short-one',full_id:'one',agent:'codex'}]});
await context.refreshSessionNavigation();
assert.equal(context.selectedIdx,1,'selection follows stable session identity');
assert.equal(context.D.sessions,sessions,'navigation retains the shared array');
resolveOld(response(200,{sessions:[{id:'wrong',full_id:'wrong'}]}));
await old;
assert.equal(sessions.length,2);assert.equal(sessions[1].agent,'codex');
assert.equal(renders,1,'late scope cannot replace the current navigation');
''', refresh=refresh)


def test_delayed_detail_resolves_identity_after_navigation_reorders_rows():
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    refresh = source[source.index('  function navigationUrl()'):source.index('  function updateAgentPills()')]
    _run_browser_contract(r'''
let resolveDetail;
context.fetch=()=>new Promise(resolve=>{resolveDetail=resolve;});
const detail=context.tryLoadFullDetail('one',null);
context.reportUrlWithCurrentFilters=()=> 'http://localhost/api/data';
context.hideReportLoader=()=>{};
context.reportReadResponse=async()=>response(200,{sessions:[{id:'short-two',full_id:'two'},{id:'short-one',full_id:'one'}]});
vm.runInContext(input.refresh,context);
await context.refreshSessionNavigation();
assert.equal(context.selectedIdx,1);
resolveDetail(response(200,{session:{id:'one',agent:'codex'},conversation:[{type:'response',preview:'Only one'}],measurements:{tokens:9}}));
await detail;
assert.equal(sessions[1].full_id,'one');assert.equal(sessions[1].conversation[0].preview,'Only one');
assert.equal(sessions[1].measurements.tokens,9);
assert.ok(!Object.hasOwn(sessions[0],'conversation'),'details cannot move to the row now occupying the old index');
assert.equal(rendered.at(-1),sessions[1]);
''', refresh=refresh)


@pytest.mark.parametrize('first_state', ['preparing', 'stale'])
def test_navigation_retries_same_revision_and_preserves_loaded_detail(first_state):
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    refresh = source[source.index('  function navigationUrl()'):source.index('  function updateAgentPills()')]
    _run_browser_contract(r'''
let calls=0;
context.reportUrlWithCurrentFilters=()=> 'http://localhost/api/data?agents=cursor';
context.hideReportLoader=()=>{};
sessions[0].conversation=[{preview:'Keep detail'}];sessions[0].telemetry={spans:[{id:'one'}]};
sessions[0]._activityLoaded=true;sessions[0]._fullLoaded=true;
const ready={sessions:[{id:'short-one',full_id:'one',conversation:[],telemetry:{spans:[]}}]};
context.reportReadResponse=async()=>{
 calls++;
 if(calls===1)return input.first_state==='preparing' ? response(503,{state:'preparing'}) : response(200,{...ready,publication:{state:'stale'}});
 return response(200,ready);
};
vm.runInContext(input.refresh,context);
await context.refreshSessionNavigation();
assert.equal(context.D._navigationRefreshPending,true);
listeners.get('reflect-status-polled')({});
await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls,2,'unchanged publication status retries incomplete navigation');
assert.equal(context.D._navigationRefreshPending,false);
assert.equal(sessions[0].conversation[0].preview,'Keep detail');
assert.equal(sessions[0].telemetry.spans[0].id,'one');
assert.equal(sessions[0]._activityLoaded,true);assert.equal(sessions[0]._fullLoaded,true);
listeners.get('reflect-status-polled')({});
await Promise.resolve();assert.equal(calls,2,'completed navigation no longer retries');
''', refresh=refresh, first_state=first_state)


def test_cached_navigation_polls_without_flashing_status():
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    refresh = source[source.index('  function navigationUrl()'):source.index('  function updateAgentPills()')]
    _run_browser_contract(r'''
context.reportUrlWithCurrentFilters=()=> 'http://localhost/api/data?agents=cursor';
const messages=[];
Object.defineProperty(defaultElement,'textContent',{set:value=>messages.push(value)});
const cached={sessions:[{id:'short-one',full_id:'one'}],publication:{state:'stale'}};
const replies=[response(200,cached),response(503,{state:'busy'}),response(200,cached),
  response(200,{...cached,publication:{state:'ready'}})];
context.reportReadResponse=async()=>replies.shift();
vm.runInContext(input.refresh,context);
await context.refreshSessionNavigation();
assert.equal(defaultElement.hidden,true);
assert.equal(context.D._navigationFromCache,true);
messages.length=0;
while(replies.length){
  assert.equal(context.D._navigationRefreshPending,true);
  await context.refreshSessionNavigation();
  assert.equal(listEl.hidden,false);
}
assert.deepEqual(messages,[],'background polls must leave the status region alone');
assert.equal(context.D._navigationFromCache,false);
assert.equal(context.D._navigationRefreshPending,false);
''', refresh=refresh)


def test_cold_session_detail_can_finish_after_thirty_seconds():
    _run_browser_contract(r"""
const timers = [];
context.window.setTimeout = (fn, ms) => { timers.push({fn, ms}); return 42; };
context.fetch = async (_url, options) => {
  for (const timer of timers) if (timer.ms <= 32086) timer.fn();
  assert.equal(options.signal.aborted, false);
  return response(200, {conversation:[{type:'prompt',text:'hello'}], derived_state:'ready'});
};
await context.tryLoadFullDetail('one', null);
assert.equal(sessions[0]._fullLoaded, true);
assert.equal(sessions[0].conversation.length, 1);
assert.ok(timers.some(t => t.ms <= 90000), 'slow requests still need a deadline');
""")


def test_first_status_poll_keeps_active_link_and_busy_read_recovers():
    _run_browser_contract(r"""
let calls = 0, resume;
context.window.setTimeout = (fn, ms) => {if (ms === 2000) resume=fn; return 42;};
context.fetch = async () => ++calls === 1
  ? response(503,{state:'busy',reason:'reading'})
  : response(200,{conversation:[{type:'response',preview:'Ready'}]});
const request = context.tryLoadFullDetail('one',null);
listeners.get('reflect-snapshot-published')({detail:{initial:true},preventDefault:()=>{}});
await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls,1);
assert.ok(!sessions[0]._refreshDetailAfterLoad);
resume();
await request;
assert.equal(calls,2);
assert.equal(sessions[0].conversation[0].preview,'Ready');
assert.equal(rendered.length,1);
""")


def test_switching_from_sidebar_keeps_one_history_entry_for_the_reader():
    _run_browser_contract(r"""
context.publishedNavigationUrl='same';
context.navigationUrl=()=> 'same';
context.navigationState='';
const history=[];
context.updateUrlParams=(fn,options)=>{fn(params);history.push(options.mode);};
context.window.matchMedia=()=>({matches:false});
context.document.querySelector=()=>null;
context.openSession('one');
context.openSession('two');
assert.deepEqual(history,['push','replace']);
assert.equal(params.get('agents'),'cursor');
assert.equal(params.get('session'),'two');
assert.equal(params.get('range'),'7d');
""")


def test_playhead_scroll_work_is_bounded_to_visible_rows():
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    playhead = source[source.index('class SessionConversationPlayhead'):source.index('(function initSessionBrowser')]
    _run_browser_contract(r"""
let observe, disconnected=false, measured=0, changed=0;
context.IntersectionObserver=class{
  constructor(callback){observe=callback;}
  observe(){}
  disconnect(){disconnected=true;}
};
const classes={add(){changed++;},remove(){changed++;}};
const rows=Array.from({length:1400},(_,i)=>({
  dataset:{conversationEventIndex:String(i)},classList:classes,
  getBoundingClientRect(){measured++;return {top:i-700,bottom:i-699,height:1};},
}));
const points=rows.map(row=>({dataset:{timelineEventIndex:row.dataset.conversationEventIndex},
  classList:classes,addEventListener(){}}));
const slider={style:{setProperty(){}},dataset:{},setAttribute(){},querySelector:()=>({}),addEventListener(){}};
const track={querySelectorAll:()=>points,addEventListener(){}};
context.panel={querySelector:key=>key.endsWith('track')?track:slider};
context.scroller={querySelectorAll:()=>rows,addEventListener(){},
  getBoundingClientRect:()=>({top:0,bottom:8,height:8})};
vm.runInContext(input.playhead+'; globalThis.reader=new SessionConversationPlayhead(panel,{scroller});',context);
assert.equal(context.reader.mount(),true);
observe(rows.slice(700,708).map(target=>({target,isIntersecting:true})));
changed=0;
context.reader.syncFromConversation();
assert.equal(measured,8);
assert.equal(changed,4);
assert.equal(context.reader.selectedPointIndex,703);
context.reader.destroy();
assert.equal(disconnected,true);
""", playhead=playhead)


def test_reader_pages_preserve_dialogue_when_switching_to_full_evidence():
    _run_browser_contract(r"""
const calls = [];
context.fetch = async url => {
  calls.push(url);
  const offset = new URL(url,'http://localhost').searchParams.get('reader_offset');
  return response(200,offset === null ? {conversation:[{type:'tool_call'}],telemetry:{spans:[1]}}
    : {reader:{offset:Number(offset),total:101,size:100},conversation:[{type:'prompt',content:offset}]});
};
const item = sessions[0];
await context.tryLoadFullDetail('one',null);
assert.equal(item._readerPage.events[0].content,'0');
assert.equal(item.telemetry,undefined);
item._readerOffset = 100;
await context.tryLoadFullDetail('one',null);
assert.equal(item._readerPage.events[0].content,'100');
item._detailTab = 'evidence';
params.set('evidence','linked');
await context.tryLoadFullDetail('one',null);
assert.equal(item.telemetry.spans.length,1);
assert.equal(item._readerPage.events[0].content,'100');
item._detailTab = 'conversation';
await context.tryLoadFullDetail('one',null);
item._conversationMode = 'full';
await context.tryLoadFullDetail('one',null);
assert.deepEqual(calls,['/api/session/one?reader_offset=0','/api/session/one?reader_offset=100',
  '/api/session/one?evidence=linked','/api/session/one?reader_offset=100','/api/session/one']);
""")
