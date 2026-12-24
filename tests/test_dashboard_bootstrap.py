"""Exercise initial browser loading against the preparation HTTP contract."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_document_navigation_stops_new_reads_and_resumes_one_status_poll():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser loading contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    lifecycle = source[source.index("let preparationStatusPollTimer ="):
                       source.index("const PREPARATION_PHASES")]
    lifecycle += source[source.index("async function pollPreparationStatus()"):
                        source.index("async function loadDashboardData()")]
    lifecycle += source[source.index("function updateUrlParams("):
                        source.index("function reportSupportsServerFiltering(")]
    sessions = Path("src/reflect/frontend/js_sessions.js").read_text()
    reload = sessions[sessions.index("  function scheduleDashboardReload()"):
                      sessions.index("  function updateAgentPills()")]
    script = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const listeners=new Map(),timers=new Map(),calls=[],pending=[];
let timerId=0,replacements=0;
const context={URL,URLSearchParams,D:{sql_backed:true},reloadTimer:null,
  presentNavigationStatus:()=>{},publishedNavigationUrl:'same',navigationUrl:()=> 'same',
  document:{addEventListener:()=>{},dispatchEvent:()=>true},CustomEvent:class {},
  window:{location:{href:'http://localhost/?tab=sessions',search:'?tab=sessions',reload:()=>{}},
    addEventListener:(name,listener)=>listeners.set(name,listener),
    setTimeout:(fn,ms)=>{const id=++timerId;timers.set(id,{fn,ms});return id;},
    clearTimeout:id=>timers.delete(id)},
  history:{replaceState:()=>{replacements++;}},
  currentParams:()=>new URLSearchParams('tab=sessions'),
  reportSupportsServerFiltering:()=>true,showReportLoader:()=>{},
  renderPreparationStatus:()=>false,renderRawStorageStatus:()=>{},updatePreparationStatus:()=>{},
  fetch:url=>{calls.push(url);return new Promise(resolve=>pending.push(resolve));}};
context.window.history=context.history;
vm.createContext(context);vm.runInContext(input.lifecycle+'\n'+input.reload,context);
const active=()=>vm.runInContext('dashboardDocumentActive',context);
const finish=body=>pending.shift()({ok:true,json:async()=>body});
const flush=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  context.updateUrlParams(params=>params.set('session','one'));
  assert.equal(replacements,1);assert.ok(active(),'history-only selection keeps reads active');
  const refresh=context.requestDashboardRefresh();
  listeners.get('pagehide')({persisted:true});
  finish({refresh_available:true,automatic_refresh:{enabled:false},preparation:{state:'idle'}});
  await refresh;
  await context.requestDashboardRefresh();await context.pollPreparationStatus();context.startPreparationStatusPolling();
  assert.deepEqual(calls,['/api/status'],'navigation suppresses follow-up refresh and status reads');
  listeners.get('pageshow')({persisted:true});
  assert.equal(calls.length,2);
  listeners.get('pagehide')({persisted:true});
  listeners.get('pageshow')({persisted:true});
  assert.equal(calls.length,2,'restoration does not duplicate an in-flight poll');
  finish({preparation:{state:'idle'}});await flush();
  assert.equal(timers.size,1,'restored status read keeps exactly one timer chain');
  const staleTimer=[...timers.values()][0];
  listeners.get('pagehide')({persisted:true});
  assert.equal(timers.size,0);
  await staleTimer.fn();assert.equal(calls.length,2,'already queued timers cannot read after pagehide');
  listeners.get('pageshow')({persisted:true});
  finish({preparation:{state:'idle'}});await flush();
  assert.equal(calls.length,3);assert.equal(timers.size,1);
  assert.equal(context.scheduleDashboardReload(),true);
  assert.equal(active(),true,'filter updates keep the dashboard and status poller active');
  assert.equal(timers.size,2);assert.ok([...timers.values()].some(timer=>timer.ms===120));
})().then(()=>process.stdout.write('lifecycle-ok\n'))
  .catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script], input=json.dumps({"lifecycle": lifecycle, "reload": reload}),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout
    assert "lifecycle-ok" in result.stdout


@pytest.mark.parametrize("state", ["running", "failed", "unavailable"])
def test_initial_report_waits_for_preparation_and_surfaces_failure(state):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser loading contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    loader = source[source.index("function isLocalDashboard()"):
                    source.index("async function loadImprovementData(")]
    script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const calls = [], messages = [], errors = [];
let hidden = false;
const response = (status, body) => ({status, ok:status === 200, json:async () => body});
const queue = [response(503, {state:input.state === 'unavailable' ? 'unavailable' : 'preparing'})];
if (input.state !== 'unavailable') {
  queue.push(response(200, {preparation:{state:input.state, message:'Normalizing 5 events', error:'Invalid evidence'}}));
}
if (input.state === 'running') queue.push(response(200, {sessions:[{id:'ready'}]}));
const context = {
  URLSearchParams, AbortController, dashboardDocumentActive:true,
  window:{location:{search:'?report=/api/data'},
    setTimeout:(fn, ms) => ms === 2000 ? setImmediate(fn) : 0, clearTimeout:() => {}},
  showReportLoader:message => messages.push(message), hideReportLoader:() => {hidden = true;},
  renderDashboardError:(kind, message) => errors.push(message),
  reportUrlWithCurrentFilters:() => '/api/data?agents=cursor',
  formatPreparationElapsed:() => '2s elapsed',
  fetch:async url => {calls.push(url); assert.ok(queue.length, 'unexpected fetch'); return queue.shift();},
};
vm.createContext(context);
vm.runInContext(input.loader, context);
(async () => {
  if (input.state === 'running') {
    const result = await context.loadDashboardData();
    assert.equal(result.sessions[0].id, 'ready');
    assert.deepEqual(calls, ['/api/data?agents=cursor', '/api/status', '/api/data?agents=cursor']);
    assert.ok(messages.includes('Normalizing 5 events · 2s elapsed'));
    assert.equal(errors.length, 0);
  } else {
    await assert.rejects(context.loadDashboardData(),
      input.state === 'failed' ? /Invalid evidence/ : /report-fetch-failed/);
    assert.equal(errors.length, 1);
  }
  assert.ok(hidden);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    subprocess.run(
        [node, "-e", script], input=json.dumps({"state": state, "loader": loader}),
        text=True, capture_output=True, check=True,
    )


@pytest.mark.parametrize("case", ["preparing", "reading", "busy_reading", "skills_reading", "skills_busy_reading", "hung_fetch", "hung_body"])
def test_filtered_bootstrap_retries_quick_pending_responses_with_per_request_deadlines(case):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser loading contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    loader = source[source.index("function isLocalDashboard()"):
                    source.index("async function loadImprovementData(")]
    script = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const reading=input.case.endsWith('reading');
const tab=input.case.startsWith('skills_') ? 'skills' : 'sessions';
const timers=new Map(),signals=[],calls=[],messages=[],errors=[];
let now=0,nextTimer=0,reads=0,hidden=false;
const query='/api/data?tab='+tab+'&q=long-lived&range=7d';
function advance(ms){now+=ms;for(const [id,timer] of [...timers])if(timer.at<=now){timers.delete(id);timer.fn();}}
const response=(status,body)=>({status,ok:status===200,json:async()=>body});
const hung=signal=>new Promise((_resolve,reject)=>{
  signal.addEventListener('abort',()=>{const error=new Error('Fetch aborted');error.name='AbortError';reject(error);});
  setImmediate(()=>advance(30001));
});
const context={URLSearchParams,AbortController,dashboardDocumentActive:true,
  window:{location:{search:'?report=/api/data&tab='+tab+'&q=long-lived&range=7d'},
    setTimeout:(fn,ms)=>{const id=++nextTimer;timers.set(id,{at:now+ms,fn});
      if(ms===2000)setImmediate(()=>advance(ms));return id;},
    clearTimeout:id=>timers.delete(id)},
  showReportLoader:message=>messages.push(message),hideReportLoader:()=>{hidden=true;},
  renderDashboardError:(_kind,message)=>errors.push(message),
  reportUrlWithCurrentFilters:()=>query,formatPreparationElapsed:()=>'',reportSupportsServerFiltering:()=>true,
  fetch:async(url,{signal})=>{
    calls.push(url);advance(50);
    if(url==='/api/status')return response(200,{preparation:{state:reading?'failed':'running',error:'Unrelated analysis failure'}});
    assert.equal(url,query,'the exact filtered scope survives every retry');
    signals.push(signal);reads++;
    if(input.case==='hung_fetch')return hung(signal);
    if(input.case==='hung_body')return {ok:true,status:200,json:()=>hung(signal)};
    if(reads<=20)return response(503,{state:input.case.includes('busy')?'busy':'preparing',reason:reading?'reading':undefined,error:'Selected sessions are loading in the background.'});
    return response(200,{sessions:[{id:'long-lived'}]});
  }};
vm.createContext(context);vm.runInContext(input.loader,context);
(async()=>{
  if(input.case.startsWith('hung_')){
    await assert.rejects(context.loadDashboardData(),{name:'AbortError'});
    assert.equal(reads,1);assert.equal(errors.length,1);assert.ok(signals[0].aborted);
  }else if(tab==='skills'){
    const result=await context.loadDashboardData();
    assert.equal(result._unpublishedNavigation,true,'Skills can open before the scoped session read completes');
    assert.deepEqual(calls,[query]);assert.equal(errors.length,0);
  }else{
    const result=await context.loadDashboardData();
    assert.equal(result.sessions[0].id,'long-lived');assert.equal(reads,21);
    assert.ok(now>30000,'pending jobs can take longer than one request deadline');
    assert.equal(new Set(signals).size,21,'every retry owns a new deadline');
    assert.ok(signals.every(signal=>!signal.aborted));assert.equal(errors.length,0);
    if(reading){
      assert.ok(!calls.includes('/api/status'),'background reads are independent of analysis failure');
      assert.ok(messages.includes('Selected sessions are loading in the background.'));
    }
  }
  assert.ok(hidden);assert.equal(timers.size,0,'request deadlines are cleared after completion');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run([node, "-e", script], input=json.dumps({"case": case, "loader": loader}),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout


@pytest.mark.parametrize("case", ["cached", "absent", "filtered", "explore", "explore_filtered", "reading"])
def test_session_link_can_navigate_completed_cache_without_claiming_scoped_totals(case):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser loading contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    loader = source[source.index("function isLocalDashboard()"):
                    source.index("async function loadImprovementData(")]
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const params = new URLSearchParams('report=/api/data&tab=sessions&session=selected');
if (input.case === 'filtered') params.set('agents', 'codex');
if (input.case.startsWith('explore')) params.set('tab', 'explore');
if (input.case === 'explore_filtered') params.set('agents', 'cursor');
const reading = input.case === 'reading';
if (reading) params.set('range', '7d');
const calls = [];
const response = (status, body) => ({status, ok:status === 200, json:async () => body});
const cached = {focused_session_id:'', sessions:[{full_id:input.case === 'absent' ? 'other' : 'selected'}],
  measurements:{totals:{input_tokens:500}}};
const queue = [response(503, {state:'preparing', reason:reading ? 'reading' : ''})];
if (!reading) queue.push(response(200, cached));
const context = {
  URL, URLSearchParams, AbortController, dashboardDocumentActive:true,
  window:{location:{search:'?'+params, href:'http://localhost/?'+params},
    setTimeout:(fn,ms) => ms === 2000 ? setImmediate(fn) : 0, clearTimeout:()=>{}},
  showReportLoader:()=>{}, hideReportLoader:()=>{}, renderDashboardError:()=>{},
  reportSupportsServerFiltering:()=>true, reportUrlWithCurrentFilters:()=>'/api/data?session=selected',
  formatPreparationElapsed:()=>'', updateUrlParams:fn=>fn(params),
  fetch:async url=>{calls.push(url); assert.ok(queue.length); return queue.shift();},
};
vm.createContext(context); vm.runInContext(input.loader, context);
(async()=>{
  const result = await context.loadDashboardData();
  if (reading) {
    assert.equal(result._unpublishedNavigation, true);
    assert.equal(result.sessions.length, 0);
    assert.equal(params.get('session'), 'selected');
    assert.equal(params.get('range'), '7d');
    assert.deepEqual(calls, ['/api/data?session=selected']);
  } else {
    assert.equal(result, cached);
    assert.equal(result.focused_session_id, '');
    assert.equal(params.get('tab'), input.case.startsWith('explore') ? 'explore' : 'sessions');
    assert.equal(result._navigationFromCache, true);
    assert.equal(result._unfilteredNavigation, true);
    assert.equal(params.get('session'), 'selected');
    assert.deepEqual(calls, ['/api/data?session=selected', 'http://localhost/api/data']);
  }
  assert.equal(queue.length, 0);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run([node, "-e", script], input=json.dumps({"case": case, "loader": loader}),
                   text=True, capture_output=True, check=True)


def test_explore_navigation_hydrates_in_place_with_selected_scope():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser navigation checks")
    source = Path("src/reflect/frontend/js_navigation.js").read_text()
    navigation = source[source.index("function activateTab("):
                        source.index("tabButtons.forEach((button, index)")]
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const params = new URLSearchParams('tab=sessions&session=selected');
const hydrated = [];
const button = {classList:{toggle:()=>{}}, setAttribute:()=>{}, getAttribute:()=>null,dataset:{tab:'sessions'}};
const panel = {id:'tab-explore-usage', classList:{toggle:()=>{}}, hidden:true};
const context = {activeExploreView:'usage', D:{sql_backed:true, focused_session_id:''},
  tabButtons:[button], ledgerSelectionParams:[], CustomEvent:class{}, updateDashboardViewScope:()=>{},
  currentParams:()=>params, canonicalDashboardLocation:(tab,view)=>({tab,view}),
  updateUrlParams:fn=>fn(params),
  showReportLoader:()=>{throw new Error('must not block whole dashboard');},
  hydrateExploreView:view=>{hydrated.push([view,params.get('session'),params.get('tab')]);return Promise.resolve();},
  window:{location:{reload:()=>{throw new Error('must not reload');}}},
  document:{querySelector:()=>button, dispatchEvent:()=>{}, querySelectorAll:selector=>selector === '.tab-panel' ? [panel] : []},
};
vm.createContext(context); vm.runInContext(source, context);
context.activateTab('explore');
assert.deepEqual(hydrated,[['usage','selected','explore']]);
assert.equal(panel.hidden,false); assert.equal(params.get('session'),'selected');
assert.equal(params.get('tab'),'explore'); assert.equal(params.get('view'),'usage');
"""
    subprocess.run([node, "-e", script], input=json.dumps(navigation),
                   text=True, capture_output=True, check=True)


@pytest.mark.parametrize("handled", [True, False])
def test_publication_revalidates_active_reader_without_forcing_reload(handled):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for publication contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    renderer = source[source.index("function renderPreparationStatus("):
                      source.index("async function pollPreparationStatus(")]
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const storage = new Map(), events = [], scheduled = [], notices = [];
const context = {PREPARATION_PHASES:{complete:5},PREPARATION_PHASE_LABELS:[],
  suspendDashboardReads:()=>{},
  updatePreparationStatus:notice=>notices.push(notice),formatNextRefresh:()=>'',
  CustomEvent:class {constructor(type,options){this.type=type;Object.assign(this,options);}},
  document:{dispatchEvent:event=>{events.push(event);return !input.handled;}},
  window:{sessionStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},
    setTimeout:(fn,delay)=>scheduled.push(delay),location:{reload:()=>{}}}};
vm.createContext(context);vm.runInContext(input.renderer,context);
context.renderPreparationStatus({state:'complete',finished_at:'2026-02-01'},{});
context.renderPreparationStatus({state:'complete',finished_at:'2026-02-01'},{});
assert.equal(events.length,0,'status rendering does not independently publish or reload');
assert.deepEqual(scheduled,[]);
context.D={_unpublishedNavigation:true};
assert.equal(context.renderPreparationStatus({state:'idle'},{}),false);
assert.equal(notices.at(-1).kicker,'Report not loaded');
assert.match(notices.at(-1).message,/Published report is not loaded.*Captured session activity is available/);
assert.ok(!/ready|refreshing|waiting/i.test(notices.at(-1).message));
context.D={};
context.renderPreparationStatus({state:'idle'},{});
assert.equal(notices.at(-1).kicker,'Telemetry ready');
"""
    subprocess.run([node, "-e", script], input=json.dumps({"renderer": renderer, "handled": handled}),
                   text=True, capture_output=True, check=True)


def _run_complete_bootstrap_contract(initial_tab):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for complete dashboard initialization")
    frontend = Path("src/reflect/frontend")
    bundle = "\n".join((frontend / name).read_text() for name in (
        "js_demo.js", "js_bootstrap.js", "js_ledger.js", "js_evaluations.js", "js_skill_usage.js", "js_navigation.js", "js_sessions.js",
        "js_comparisons.js", "js_impact.js", "js_explore.js", "js_graphs.js",
    ))
    # Surface initialization errors instead of the packaged top-level catch.
    bundle = bundle[:bundle.rindex("initApp().catch(")] + "globalThis.appReady = initApp();"
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const bundle = input.bundle, sample = input.initial_tab.startsWith('static');
const independent = !sample && input.initial_tab !== 'session_detail';
const empty = input.initial_tab === 'skills_empty', initialTab = empty ? 'skills' : input.initial_tab;
const elements = new Map(), listeners = new Map(), requests = [];
class Element {
  constructor(id='') {
    this.id=id;this.isConnected=true;this.children=[];this.dataset={};this.style={setProperty:()=>{}};
    this.hidden=false;this.value='all';this.options=[{textContent:'All'}];this.selectedIndex=0;
    this.clientWidth=800;this.scrollLeft=0;this.scrollTop=0;this.attributes={};
    this.firstChild={textContent:'0'};
    const classes = new Set();
    this.classList={contains:name=>classes.has(name),add:name=>classes.add(name),
      remove:name=>classes.delete(name),toggle:(name,on)=>on ? classes.add(name) : classes.delete(name)};
  }
  set innerHTML(value){this.html=value;this.children=[];}
  get innerHTML(){return this.html || '';}
  set textContent(value){this.text=value;this.children=[];}
  get textContent(){return this.text || '';}
  setAttribute(name,value){this.attributes[name]=value;}
  getAttribute(name){return this.attributes[name] ?? null;}
  removeAttribute(name){delete this.attributes[name];}
  appendChild(child){child.parentElement=this;this.children.push(child);}
  append(...children){children.forEach(child=>this.appendChild(child));}
  replaceChildren(...children){this.children=[];this.append(...children);}
  prepend(child){child.parentElement=this;this.children.unshift(child);}
  after(...siblings){
    if(!this.parentElement)return;
    const parent=this.parentElement,index=parent.children.indexOf(this);
    siblings.forEach(sibling=>sibling.parentElement=parent);
    parent.children.splice(index+1,0,...siblings);
  }
  remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(child=>child!==this);}
  showModal(){this.open=true;}
  close(){this.open=false;}
  focus(){}
  getContext(){return {canvas:this};}
  addEventListener(name,fn){(this.listeners ||= {})[name]=fn;}
  querySelector(selector){return this.children.find(child=>selector === '.'+child.className) || null;}
  querySelectorAll(){return [];}
  getBoundingClientRect(){return {left:0,width:100,top:0,bottom:100,height:100};}
  closest(){return null;}
}
function element(id){
  if(!elements.has(id)){
    const item=new Element(id);elements.set(id,item);
    if(id.endsWith('Chart') || id==='sb-list-head')new Element().appendChild(item);
  }
  return elements.get(id);
}
const names=['sessions','inbox','workflows','skills','impact','explore'];
const tabs=names.map(name=>{const item=element('button-'+name);item.dataset.tab=name;return item;});
const demoSteps=['evidence','reviewed-skill','later-tasks'].map(step=>{const item=element('demo-step-'+step);item.dataset.demoStep=step;return item;});
const panels=names.filter(name=>name!=='explore').map(name=>element('tab-'+name));
for(const view of ['usage','tools','graph','context']) {
  const panel=element('tab-explore-'+view);panels.push(panel);
  panel.appendChild(element(view+'-view-status'));panel.appendChild(element(view+'-content'));
}
const location={href:'http://localhost:4000/?report=/api/data&session=first&tab=explore&view=usage',
  search:'?report=/api/data&session=first&tab=explore&view=usage',hostname:'localhost',
  origin:'http://localhost:4000',pathname:'/',reload:()=>{throw new Error('unexpected reload');}};
if(independent){
 const url=new URL(location.href);url.search='?report=/api/data'+(empty ? '' : '&session=first')+'&tab='+initialTab+'&range=all&agents=codex&q=needle&model=model-a&status=completed&sort=cost';
 location.href=url.href;location.search=url.search;
}
if(sample){
  const url=new URL('http://localhost:4000/report.html?report=reports/showcase.json');
  if(input.initial_tab==='static_session'){
    url.searchParams.set('tab','sessions');url.searchParams.set('session',input.demo.demo.scenarios[0].session_id);
  }
  Object.assign(location,{href:url.href,search:url.search,pathname:url.pathname,protocol:url.protocol});
}
const response=(status,body)=>({status,ok:status===200,json:async()=>body});
const captured={session:{id:'first',agent:'codex'},derived_state:'preparing',
  conversation:[{type:'response',preview:'Captured activity before first publication',ts:1}],
  telemetry:{spans:[]},tool_inventory:{tools:[]}};
const context={URL,URLSearchParams,AbortController,AbortSignal,console,navigator:{language:'en-US'},
  CustomEvent:class{constructor(type,opts={}){this.type=type;Object.assign(this,opts);}preventDefault(){this.defaultPrevented=true;}},
  Chart:class{static defaults={};static getChart(){return undefined;}constructor(){if(!sample)throw new Error('unpublished aggregates must not create charts');}},
  document:{body:element('body'),head:element('head'),getElementById:element,createElement:()=>new Element(),
    activeElement:element('body'),
    querySelector:selector=>selector==='.tab.active' ? tabs.find(tab=>tab.classList.contains('active')) : selector.startsWith('.tab[data-tab=') ? tabs.find(tab=>selector.includes('"'+tab.dataset.tab+'"')) : null,
    querySelectorAll:selector=>selector==='.tab' ? tabs : selector==='.tab-panel' ? panels : selector==='[data-demo-step]' ? demoSteps : [],
    removeEventListener:()=>{},
    addEventListener:(name,fn)=>{if(!listeners.has(name))listeners.set(name,[]);listeners.get(name).push(fn);},
    dispatchEvent:event=>{for(const fn of listeners.get(event.type)||[])fn(event);return !event.defaultPrevented;}},
  window:{location,innerWidth:1200,setTimeout:()=>1,setInterval:()=>1,clearTimeout:()=>{},addEventListener:()=>{},
    matchMedia:()=>({matches:false}),sessionStorage:{getItem:()=>null,setItem:()=>{}},
    history:{replaceState(state,_,url){const parsed=new URL(url,location.href);location.href=parsed.href;location.search=parsed.search;this.state=state;},
      pushState(state,title,url){this.replaceState(state,title,url);}}},
  requestAnimationFrame:fn=>fn(),
  fetch:async url=>{const path=new URL(url,location.href).pathname;requests.push(path);
    if(sample){assert.equal(path,'/reports/showcase.json','static report must not fetch an API');return response(200,input.demo);}
    if(independent && ['/api/skills','/api/workflows','/api/impact','/api/findings','/api/loops'].includes(path))return response(200,{skills:[],workflows:[],impact_checks:[],findings:[],loops:[]});
    if(path==='/api/session/first'){
      assert.equal(new URL(url,location.href).searchParams.get('reader_offset'),'0');
      return response(200,captured);
    }
    if(path==='/api/status')return response(200,{preparation:{state:'running',stage:'refreshing_improvements'}});
    return response(503,{state:'preparing'});}};
vm.createContext(context);vm.runInContext(bundle,context);
(async()=>{
  await context.appReady;await new Promise(resolve=>setImmediate(resolve));
  const data=vm.runInContext('D',context);
  if(sample){
    assert.equal(context.isStaticDemo(),true);
    assert.ok(element('body').classList.contains('synthetic-demo'));
    assert.equal(element('demo-badge').textContent,'Illustrative sample');
    assert.equal(element('demo-story').hidden,false);
    assert.equal(element('demo-title').textContent,input.demo.demo.scenarios[0].title);
    assert.equal(data.sessions.length,input.demo.sessions.length);
    for(const button of demoSteps){
      button.listeners.click();
      assert.equal(new URL(element('demo-session').href).searchParams.get('step'),button.dataset.demoStep,
        'opening a source session preserves the selected example step');
    }
    assert.equal(element('head').children.length,0,'localhost must not load public analytics');
    assert.ok(element('button-'+(input.initial_tab==='static_session'?'sessions':'inbox')).classList.contains('active'));
    const action=async(name,data)=>{
      const trigger={dataset:{ledgerAction:name,...data},disabled:false};
      for(const handler of listeners.get('click') || [])await handler({target:{closest:selector=>selector==='[data-ledger-action]'?trigger:null}});
      await new Promise(resolve=>setImmediate(resolve));
    };
    for(const scenario of input.demo.demo.scenarios){
      for(const [name,ids] of [
        ['evidence',{observationId:scenario.finding_id}],
        ['review-workflow',{candidateId:scenario.workflow_id}],
        ['review-skill',{skillId:scenario.skill_id}],
        ['review-impact-sessions',{measurementId:scenario.impact_id}],
      ]){
        await action(name,ids);
        assert.ok(element('ledger-dialog').open,`${scenario.id}: ${name} opens supporting records`);
        assert.ok(!/unavailable/i.test(element('ledger-dialog-title').textContent),
          `${scenario.id}: ${name}: ${element('ledger-dialog-body').innerHTML}`);
        assert.ok(!/data-ledger-action="(?:apply|rollback|reject|save-edit)"/.test(element('ledger-dialog-actions').innerHTML));
        if(name==='review-workflow'){
          assert.match(element('ledger-dialog-body').innerHTML,/Illustrative reviewed change/);
          assert.match(element('ledger-dialog-body').innerHTML,/2. Review file changes/);
          assert.ok(!/id="workflow-(?:content-editor|project-root|name)"/.test(element('ledger-dialog-body').innerHTML));
        }
      }
    }
    element('button-explore').listeners.click();await new Promise(resolve=>setImmediate(resolve));
    assert.equal(element('section-filters').hidden,true,'fixed sample Usage has no misleading aggregate filters');
    assert.deepEqual(requests,['/reports/showcase.json'],'all detail and inventory reads use the bundle');
    return;
  }
  assert.equal(data._unpublishedNavigation,true);
  if(independent){
    const params=new URLSearchParams(location.search);
    assert.equal(params.get('tab'),initialTab);
    for(const [key,value] of Object.entries({session:empty ? null : 'first',range:'all',agents:'codex',q:'needle',model:'model-a',status:'completed',sort:'cost'}))assert.equal(params.get(key),value);
    assert.equal(requests.filter(path=>path==='/api/data').length,1);
    assert.ok(element('button-'+initialTab).classList.contains('active'));
    const inventories=requests.filter(path=>['/api/workflows','/api/impact','/api/skills','/api/findings','/api/loops','/api/rules'].includes(path));
    const expected={workflows:['/api/impact','/api/workflows'],impact:['/api/impact','/api/workflows'],
      skills:['/api/skills'],inbox:['/api/findings','/api/loops']};
    assert.deepEqual(inventories.sort(),expected[initialTab]);
    element('button-impact').listeners.click();
    assert.equal(new URLSearchParams(location.search).get('tab'),'impact');
    const event=new context.CustomEvent('reflect-snapshot-published',{cancelable:true,detail:{completion:'2026-11-09T12:00:00Z'}});
    assert.equal(context.document.dispatchEvent(event),false,'first publication refreshes active analysis in place');
    assert.equal(new URLSearchParams(location.search).get('session'),empty ? null : 'first');
    if(empty){assert.match(element('sb-list').innerHTML,/Session navigation is updating/);assert.ok(!element('sb-list').innerHTML.includes('No sessions match'));}
    element('button-sessions').listeners.click();
    const sessionEvent=new context.CustomEvent('reflect-snapshot-published',{cancelable:true,detail:{completion:'2026-11-09T12:00:01Z'}});
    context.document.dispatchEvent(sessionEvent); // Session navigation refreshes in place without a document reload.
    return;
  }
  assert.ok(!data._navigationFromCache,'no completed report exists to call cached');
  assert.equal(data.sessions.length,1);assert.equal(data.sessions[0].agent,'codex');
  assert.equal(new URLSearchParams(location.search).get('tab'),'explore','bootstrap preserves the requested view');
  element('button-sessions').listeners.click();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(data.sessions[0]._activityLoaded,true);assert.equal(data.sessions[0]._fullLoaded,false);
  assert.ok(!Object.hasOwn(data,'measurements'));assert.ok(!Object.hasOwn(data,'git_activity'));
  assert.ok(!Object.hasOwn(data.sqlite,'overview'));assert.deepEqual(Object.keys(data.sqlite.tabs),[]);
  assert.equal(requests.filter(path=>path==='/api/session/first').length,1,'reuse bootstrap detail in existing session loader');
  assert.equal(new URLSearchParams(location.search).get('tab'),'sessions');
  assert.match(element('sb-detail').innerHTML,/Captured activity available; analysis is refreshing/);
  assert.ok(!/Duration:|Events:|Cost:|quality-score-value/.test(element('sb-detail').innerHTML));
  assert.match(element('sb-list-head').textContent,/Session list is preparing/);
  const listHead=element('sb-list-head'), siblings=listHead.parentElement.children;
  const historyLink=siblings[siblings.indexOf(listHead)+1];
  assert.equal(historyLink.textContent,'Browse workspace History');
  const historyUrl=new URL(historyLink.href,location.href);
  assert.equal(historyUrl.searchParams.get('tab'),'sessions');
  assert.ok(historyUrl.searchParams.has('history_workspace'));
  for(const view of ['usage','tools','graph','context']) {
    assert.equal(element(view+'-content').hidden,view!=='graph');
    assert.match(element(view+'-view-status').textContent,/Loading .*This view updates automatically/);
  }
  for(const name of ['workflows','impact']) {
    assert.equal(element('tab-'+name).classList.contains('evidence-unavailable'),true);
  }
  assert.equal(element('tab-inbox').classList.contains('evidence-unavailable'),false);
  assert.equal(element('tab-skills').classList.contains('evidence-unavailable'),false);
  assert.match(element('finding-ledger').innerHTML,/Findings are updating/);
})().then(()=>process.stdout.write('bootstrap-contract-ok\n')).catch(error=>{console.error(error);process.exitCode=1;});
"""
    demo = json.loads(Path("docs/reports/showcase.json").read_text()) if initial_tab.startswith("static") else None
    result = subprocess.run([node, "-e", script], input=json.dumps({"bundle": bundle, "initial_tab": initial_tab, "demo": demo}),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout
    assert "bootstrap-contract-ok" in result.stdout


@pytest.mark.parametrize("initial_tab", ["session_detail", "skills", "skills_empty", "workflows", "impact", "inbox"])
def test_complete_bootstrap_opens_captured_session_before_first_published_report(initial_tab):
    _run_complete_bootstrap_contract(initial_tab)


@pytest.mark.parametrize("initial_tab", ["static_demo", "static_session"])
def test_static_demo_bootstrap_and_all_scenario_evidence_stay_read_only(initial_tab):
    _run_complete_bootstrap_contract(initial_tab)


def test_one_status_poller_publishes_only_material_revisions_without_reload():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node required')
    source = Path('src/reflect/frontend/js_bootstrap.js').read_text()
    lifecycle = source[source.index('let preparationStatusPollTimer ='):source.index('const PREPARATION_PHASES')]
    lifecycle += source[source.index('async function pollPreparationStatus()'):source.index('async function loadDashboardData()')]
    script = r'''
const assert=require('node:assert/strict'),vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const events=[],timers=[]; let calls=0;
let payload={publication:{generation:'one',completed_at:'first'},user_state_revision:1,preparation:{state:'running'}};
const context={D:{sql_backed:true},CustomEvent:class {constructor(type,options){this.type=type;Object.assign(this,options);}},
 document:{dispatchEvent:event=>{events.push(event);return true;}},
 window:{addEventListener:()=>{},setTimeout:(fn,ms)=>{timers.push(ms);return timers.length;},clearTimeout:()=>{},location:{reload:()=>assert.fail('must not reload')}},
 renderPreparationStatus:value=>value.state==='running',renderRawStorageStatus:()=>{},updatePreparationStatus:()=>{},
 reportSupportsServerFiltering:()=>true,
 fetch:async()=>{calls++;return {ok:true,json:async()=>payload};}};
vm.createContext(context);vm.runInContext(source,context);
(async()=>{
 await Promise.all([context.pollPreparationStatus(),context.pollPreparationStatus()]);
 assert.equal(calls,1);assert.equal(timers.at(-1),1000);
 await context.pollPreparationStatus();
 assert.equal(events.filter(e=>e.type==='reflect-snapshot-published').length,1);
 payload={...payload,user_state_revision:2};await context.pollPreparationStatus();
 payload={...payload,publication:{generation:'two',completed_at:'second'},preparation:{state:'complete'}};
 await context.pollPreparationStatus();
 assert.equal(events.filter(e=>e.type==='reflect-snapshot-published').length,3);
 assert.equal(timers.at(-1),10000);
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
    result = subprocess.run([node, '-e', script], input=json.dumps(lifecycle), text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_local_dashboard_root_defaults_to_live_data_and_keeps_explicit_sources():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for browser loading contract checks")
    source = Path("src/reflect/frontend/js_bootstrap.js").read_text()
    source = source[source.index("function isLocalDashboard()"):
                    source.index("async function loadDashboardData()")]
    script = r"""
const assert=require('node:assert/strict'), vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const context={URLSearchParams,window:{location:{pathname:'/',hostname:'127.0.0.1',search:''}}};
vm.createContext(context);vm.runInContext(source,context);
assert.equal(context.dashboardReportSource(),'/api/data');
context.window.location.search='?tab=explore&view=graph';
assert.equal(context.dashboardReportSource(),'/api/data');
context.window.location.search='?report=api%2Fdata&range=7d';
assert.equal(context.dashboardReportSource(),'api/data');
context.window.location.search='?data=embedded';
assert.equal(context.dashboardReportSource(),'');
context.window.location.pathname='/report.html';
context.window.location.search='?report=reports%2Fshowcase.json';
assert.equal(context.dashboardReportSource(),'reports/showcase.json');
context.window.location.search='';
assert.equal(context.dashboardReportSource(),'');
"""
    result = subprocess.run([node, "-e", script], input=json.dumps(source),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
