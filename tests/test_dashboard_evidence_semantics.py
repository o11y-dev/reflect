"""Exercise authored conversation renderers against missing and inferred evidence."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from reflect.backend_client import API_VERSION


def run_rendering(scenario):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for conversation rendering checks')
    source = Path('src/reflect/frontend/js_sessions.js').read_text()
    rendering = source[source.index('  function getEventNodeColor('):source.index('  function pickTelemetryMoments(')]
    normalization = source[source.index('  function parseEventTs('):source.index('  function telemetryMatchBeat(')]
    demo = Path('src/reflect/frontend/js_demo.js').read_text().split('function setupDemoNavigation(')[0]
    demo = demo.replace('{{ reflect_api_version }}', str(API_VERSION))
    normalization += '\n' + demo
    for name in ('roughTokenCount', 'getEstimatedSessionTokens', 'wantsReader'):
        start = source.find(f'  function {name}(')
        if start >= 0:
            normalization += source[start:source.index('\n  function ', start + 10)]
    script = """
const assert = require('node:assert/strict');
const vm = require('node:vm');
const input = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const apiVersion = String(input.apiVersion);
const context = {escHtml:String,fmt:String,fmtDur:v=>`${v}ms`,fmtRelTime:v=>`${v}ms`,fmtTokenShort:String,
  EVENT_COLORS:{prompt:'orange',response:'gray',tool_call:'orange'},
  highlightConversationText:String,conversationSearchText:event=>event.preview||''};
vm.createContext(context);
vm.runInContext(input.source,context);
""" + scenario
    result = subprocess.run([node, '-e', script], input=json.dumps({'source': rendering+'\n'+normalization, 'apiVersion': API_VERSION}),
                            text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr or result.stdout


def test_normalization_does_not_borrow_timestamps_by_array_position():
    run_rendering("""
const result = context.normalizeLoadedConversation([{type:'response',preview:'New response'}], [{type:'prompt',ts:123456}]);
assert.equal(result[0].ts,null);
assert.equal(result[0].time_provenance,'unavailable');
""")


@pytest.mark.parametrize('second', [
    {'type': 'response', 'preview': 'Second'},
    {'type': 'response', 'preview': 'Second', 'ts': 1001000, 'time_provenance': 'inferred'},
])
def test_timeline_uses_event_sequence_when_any_timestamp_is_unobserved(second):
    run_rendering("""
const events = [{type:'prompt',ts:1000000,time_provenance:'observed'}, SECOND];
const html = context.renderSessionTimelinePanel({},events);
assert.match(html,/Event 1/);
assert.match(html,/Event 2/);
assert.match(html,/Sequence/);
assert.doesNotMatch(html,/ at [0-9]+ms|data-timeline-time="[0-9]+ms"/);
""".replace('SECOND', json.dumps(second)))


def test_captured_zero_duration_is_not_treated_as_unavailable():
    run_rendering("""
const html = context.renderConversationActivity({}, {type:'tool_result',tool_name:'Read',success:true,
  ts:1000000,time_provenance:'observed',duration_ms:0},1000000);
assert.match(html,/chip-dur[^>]*>0ms/);
""")


def test_unavailable_time_has_a_compact_gutter_label_and_full_description():
    run_rendering("""
const html = context.renderConversationActivity({}, {type:'tool_call',tool_name:'Read'},0);
assert.match(html,/title="Time unavailable"[^>]*>—</);
assert.doesNotMatch(html,/>Time unavailable</);
""")


def test_changes_panel_uses_backend_evidence_instead_of_tool_name_guesses():
    run_rendering("""
const session = {conversation:[{type:'tool_call',tool_name:'Read',file_path:'ghost.py'}],
  file_activity:{items:[
    {path:'README.md',operation:'read',state:'observed',mutation_confirmed:false},
    {path:'failed.py',operation:'edit',state:'failed',mutation_confirmed:false},
    {path:'made.py',operation:'write',state:'observed',mutation_confirmed:true},
  ],truncated:true}};
const html = context.renderSessionChangesPanel(session);
assert.match(html,/Captured file activity/);
assert.match(html,/Confirmed changes/);
assert.match(html,/made.py/);
assert.doesNotMatch(html,/ghost.py/);
assert.match(html,/partial|Partial|truncated/);
assert.ok(html.indexOf('README.md') > html.indexOf('Captured file activity'));
""")


def test_browser_displays_backend_estimates_without_estimating_transcript_previews():
    run_rendering("""
const prepared = {agent:'cursor',input_tokens:1,output_tokens:1,token_provenance:'estimated_cursor_transcript'};
assert.equal(JSON.stringify(context.getEstimatedSessionTokens(prepared)),JSON.stringify({input:1,output:1}));
const preview = {agent:'cursor',conversation:[{type:'prompt',preview:'abcdef'}]};
assert.equal(context.getEstimatedSessionTokens(preview),null);
""")


def test_local_browser_requests_declare_the_api_contract_without_changing_other_sources():
    run_rendering("""
context.window = {location:{origin:'http://localhost'}};
context.fetch = (url,options)=>({url,options});
const local = context.reportReadResponse('http://localhost/api/data',{headers:{Accept:'application/json'},method:'GET'});
assert.equal(local.options.headers['X-Reflect-API-Version'],apiVersion);
assert.equal(local.options.headers.Accept,'application/json');
assert.equal(local.options.method,'GET');
const external = context.reportReadResponse('https://example.com/report.json',{headers:{Accept:'application/json'}});
assert.equal(external.options.headers['X-Reflect-API-Version'],undefined);
""")
