"""Read-only report rendering preserves the AI boundary and escapes source/model text."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_ai_diagnosis_panel_is_read_only_lazy_and_escapes_untrusted_text():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for dashboard contracts')
    source = Path('src/reflect/frontend/js_diagnostics.js').read_text()
    script = r'''
const assert=require('node:assert/strict'),vm=require('node:vm');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const calls=[];
const item={id:'diagnostic_example',status:'completed',evidence_state:'stale',plan_hash:'hash',
 plan:{question:'<img src=x onerror=bad()>',config:{model:'test-model'}},budget:{used:1},
 result:{model_answer:{summary:'<script>bad()</script>',hypotheses:[{observed_behavior:'<bad>',
 suspected_mechanism:'unverified mechanism',prerequisites:['<script>'],supporting_execution_ids:['unit'],
 counterexample_execution_ids:[],proposed_verification:'independent check'}]},skill_decisions:[]},evidence_references:[]};
const container={isConnected:true,innerHTML:'',addEventListener:()=>{},closest:()=>({hidden:false}),querySelector:()=>({})};
const context={document:{visibilityState:'visible',addEventListener:()=>{},removeEventListener:()=>{}},
 window:{location:{search:''}},URLSearchParams,fmt:String,escHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
 isLocalDashboard:()=>true,reportSupportsServerFiltering:()=>true,isStaticDemo:()=>false,
 ledgerRequest:async path=>{calls.push(path);return path.includes('?')?{diagnostics:[item]}:item;},container};
vm.createContext(context);vm.runInContext(source,context);
(async()=>{
 const markup=vm.runInContext('diagnosticMarkup('+JSON.stringify(item)+',true)',context);
 assert.ok(!markup.includes('<script>')&&!markup.includes('<img'));
 assert.ok(markup.includes('&lt;script&gt;')&&markup.includes('unverified'));
 assert.ok(markup.includes('Price unavailable')&&markup.includes('source freshness stale'));
 const panel=vm.runInContext('new DiagnosticPanel(container)',context);
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(calls,['/api/diagnostics?limit=8']);
 const card={isConnected:true,outerHTML:''};
 const button={disabled:false,isConnected:true,dataset:{diagnosticOpen:item.id},hasAttribute:()=>false,closest:()=>card};
 await panel.act({target:{closest:()=>button}});
 assert.equal(calls[1],'/api/diagnostics/'+item.id);
 assert.ok(card.outerHTML.includes('independent verification'));
 context.document.visibilityState='hidden';await panel.load();
 assert.equal(calls.length,2);assert.ok(calls.every(path=>!path.endsWith('/run')));
 process.stdout.write('diagnostic-ui-ok\n');
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
    result = subprocess.run([node, '-e', script], input=json.dumps(source), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'diagnostic-ui-ok' in result.stdout
