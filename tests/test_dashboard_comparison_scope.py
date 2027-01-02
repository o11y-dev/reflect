"""Canonical comparison rendering, pinned selections and async response races."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from reflect.session_comparisons import Distribution, MetricComparison


def _node(script):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is required for browser rendering checks')
    source = Path('src/reflect/frontend/js_comparisons.js').read_text().split('var dashboardComparisons =')[0]
    subprocess.run([node,'-e',script],input=json.dumps(source),text=True,capture_output=True,check=True)


def test_server_metrics_remain_lifetime_and_missing_values_are_not_zero():
    metric = MetricComparison(label='Total tokens',unit='tokens',direction='lower',
        reference=Distribution(sample_count=105,median=110,total=11550,p25=110,p75=110),
        candidate=Distribution(sample_count=3,median=90,total=270,p25=90,p75=90),absolute_delta=-20)
    payload = {'generation':'published','metrics':{'tokens':metric.model_dump()},'warnings':['Observed evidence only'],
               'reference':{'label':'Reference','member_count':105,'offset':0,'limit':25,'counts':{},'profiles':[],'members':[]},
               'candidate':{'label':'Candidate','member_count':3,'offset':0,'limit':25,'counts':{},'profiles':[],'members':[]}}
    script = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const context={escHtml:String,currentParams:()=>new URLSearchParams(),URLSearchParams}; vm.createContext(context);vm.runInContext(source,context);
const data=PAYLOAD;
const rendered=context.renderResourceComparison(data);
assert.ok(rendered.includes('Full lifetime of selected sessions'));
assert.ok(rendered.includes('candidate minus reference per-session medians'));
assert.ok(rendered.includes('n=105') && rendered.includes('n=3'));
assert.ok(rendered.includes('11,550') && rendered.includes('270'));
assert.ok(rendered.includes('var(--green)'));
data.metrics.tokens.absolute_delta=null;data.metrics.tokens.candidate.median=null;data.metrics.tokens.reason='Unknown buckets';
const missing=context.renderResourceComparison(data);
assert.ok(missing.includes('Unavailable') && missing.includes('Unknown buckets'));
assert.ok(!missing.includes('0%'));
""".replace('PAYLOAD',json.dumps(payload))
    _node(script)


def test_selected_ids_survive_pages_and_old_comparison_response_is_ignored():
    _node(r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const pending=[];const context={escHtml:String,URLSearchParams,ledgerRequest:(url,request)=>new Promise(resolve=>pending.push({resolve,request})),D:{sql_backed:true},reportSupportsServerFiltering:()=>true};
vm.createContext(context);vm.runInContext(source+'\nglobalThis.Controller=DashboardComparisons;',context);
(async()=>{
const controller=Object.create(context.Controller.prototype);
Object.assign(controller,{a:'outside-page-A',b:'B',sessionA:{},sessionB:{},sessionResult:{},options:{sessions:[{id:'new-page-session',agent:'codex'}]},tokens:{sessions:0,cohorts:0},pages:{sessions:0},contextPages:{sessions:0}});
controller.pinSessions();assert.equal(controller.sessionA.value,'outside-page-A');assert.ok(controller.sessionA.innerHTML.includes('outside this page'));
context.renderResourceComparison=data=>data.generation;
const old=controller.loadComparison('sessions');controller.a='new-A';const current=controller.loadComparison('sessions');
assert.equal(pending[0].request.body.session_a,'outside-page-A');assert.equal(pending[1].request.body.session_a,'new-A');
pending[1].resolve({generation:'new'});await current;pending[0].resolve({generation:'old'});await old;
assert.equal(controller.sessionResult.innerHTML,'new');
controller.a='';await controller.loadComparison('sessions');assert.equal(controller.sessionResult.textContent,'Select two different sessions.');
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_cohort_selection_revalidates_after_publication_changes():
    _node(r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));let requests=0,reloads=0;
const context={D:{sql_backed:true,range:'7d'},reportSupportsServerFiltering:()=>true,URLSearchParams,
 ledgerRequest:async()=>{requests++;throw Object.assign(new Error('Profile changed'),{status:404});}};
vm.createContext(context);vm.runInContext(source+'\nglobalThis.Controller=DashboardComparisons;',context);
(async()=>{
 const controller=Object.create(context.Controller.prototype);
 Object.assign(controller,{cohort:'key',ref:'a',cand:'b',cohortResult:{},filters:{},tokens:{cohorts:0},pages:{cohorts:0},contextPages:{cohorts:0},options:{generation:'old',cohorts:[{key:'key',profiles:[{profile_id:'a'}]}]}});
 controller.refreshOptions=()=>reloads++;
 await controller.loadComparison('cohorts');assert.equal(requests,0,'obsolete profile must be rediscovered before comparing');
 controller.options.cohorts[0].profiles.push({profile_id:'b'});
 await controller.loadComparison('cohorts');assert.equal(requests,1);assert.equal(reloads,1,'a publication race refreshes discovery');
 const filters=controller.membershipFilters(new URLSearchParams('agents=codex,claude&model=fixture&range=all'));
 assert.equal(filters.agent,'codex,claude');assert.equal(filters.model,'fixture');assert.ok(!filters.date_from);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")
