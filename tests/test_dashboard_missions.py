"""Mission labels and the agent popup keep evidence and scope visible."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_mission_badges_and_breakdown_preserve_unknowns_and_the_denominator():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for browser contracts')
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    script = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const context={URL, escHtml:s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;'),
  fmt:n=>String(n), pct:(n,d)=>(100*n/d).toFixed(1)+'%'};
vm.createContext(context);vm.runInContext(JSON.parse(require('node:fs').readFileSync(0,'utf8')),context);
assert.match(context.renderSessionMissionBadge({}),/Mission.*Unknown/);
assert.match(context.renderSessionMissionBadge({mission:{label:'Coding',state:'inferred',reason:'Heuristic'}}),/Coding · inferred/);
const html=context.renderAgentMissions({sessions:4,categories:[
  {label:'Coding',sessions:2,share_pct:50},{label:'Unknown',sessions:1,share_pct:25},
  {label:'Mixed',sessions:1,share_pct:25},{label:'<script>',sessions:0,share_pct:0}]});
assert.match(html,/50.0%/);assert.match(html,/25.0%/);assert.match(html,/4 sessions/);
assert.match(html,/&lt;script>/);assert.doesNotMatch(html,/<script>/);
assert.match(html,/up to 8 captured user requests/);
assert.match(context.renderAgentMissions(null),/No sessions match/);
let requested;
Object.assign(context,{window:{location:{href:'http://localhost/'}},
  currentParams:()=>new URLSearchParams('session=selected&q=search&agents=codex'),
  document:{getElementById:()=>({value:'all'})}, D:{range:'7d'},
  ledgerDialog:{open:true}, ledgerDialogBody:{innerHTML:''}, formatAgentLabel:s=>s,
  openLedgerDialog:()=>{},ledgerRequest:async url=>{requested=new URL(url);return {missions:{agents:[]}}}});
(async()=>{
  await context.openAgentMissions('claude');
  assert.equal(requested.searchParams.has('session'),false);
  assert.equal(requested.searchParams.get('agents'),'claude');
  assert.equal(requested.searchParams.get('q'),'search');
  assert.equal(requested.searchParams.get('range'),'all');
})().catch(error=>{console.error(error);process.exit(1)});
"""
    result = subprocess.run([node, '-e', script], input=json.dumps(source[:source.index('function sessionListIdentity')]),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
