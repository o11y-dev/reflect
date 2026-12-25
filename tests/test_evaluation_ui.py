"""Controlled outcomes remain distinct from before/after Impact and agent claims."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_controlled_evaluation_rendering_and_scoped_actions():
    source = Path("src/reflect/frontend/js_evaluations.js")
    assert source.is_file(), "The controlled evaluation view is missing"
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required")
    script = r"""
const vm = require('node:vm'); const assert = require('node:assert/strict');
const context = {escHtml:String,fmt:String,sessionInspectionUrl:v=>'/session/'+v.session_id};
vm.createContext(context); vm.runInContext(JSON.parse(require('node:fs').readFileSync(0,'utf8')),context);
const html = context.controlledEvaluationMarkup({id:'saved',state:'partial',report:{mode:'agent',
 requested_model:'gpt-6.1-sol', pairs:{complete:1,planned:3,both_accepted:0,baseline_only:0,guided_only:1,neither_accepted:0},
 variants:{baseline:{accepted:0,planned:3,unknown:2},guided:{accepted:1,planned:3,unknown:2}},
 setup:{planned:4,usage_known:0,total_cost_usd:null},treatment:{version_id:'v1',content_hash:'hash'}},
 trials:[{session_id:'actual',variant:'guided',delivery:'missing',completion_recorded:true,accepted:false}]});
assert.match(html,/Controlled evaluation/); assert.match(html,/partial/); assert.match(html,/gpt-6.1-sol/);
assert.match(html,/v1/); assert.match(html,/missing/); assert.match(html,/Independent acceptance: failed/);
assert.match(html,/Agent completion claim: recorded/); assert.match(html,/unavailable/);
assert.match(html,/session\/actual/); assert.doesNotMatch(html,/winner|ROI|confidence.*high/i);
const failed = {id:'saved',state:'failed',execution:{state:'failed',error:'Apply exact reviewed skill'},report:{mode:'agent',recorded_attempts:0}};
const retry = context.controlledEvaluationMarkup(failed);
assert.match(retry,/Apply exact reviewed skill/); assert.match(retry,/Retry frozen plan/);
assert.doesNotMatch(context.controlledEvaluationMarkup({...failed,report:{...failed.report,recorded_attempts:1}}),/Retry frozen plan/);
const measured = context.controlledEvaluationMarkup({id:'measured',state:'completed',report:{mode:'agent',method:'curated_guidance',
 variants:{baseline:{accepted:2,planned:2,total_seconds:{count:2,total:32.0406},total_cost_usd:0.01693215,priced:2,cost_per_accepted_usd:0.008466075},
 guided:{accepted:1,planned:2,total_seconds:{count:1,total:8},total_cost_usd:null,priced:1,cost_per_accepted_usd:null}}}});
assert.match(measured,/Curated scenario guidance/);
assert.match(measured,/\$0\.016932/); assert.match(measured,/\$0\.008466/);
assert.match(measured,/32\.0406 s/);
assert.match(measured,/task time total unavailable/i);
assert.match(measured,/priced 1\/2/);
assert.doesNotMatch(measured,/\b8 s\b/);
assert.match(context.controlledEvaluationMarkup({report:{method:'skill_mcp',variants:{baseline:{planned:1,total_seconds:{count:1,total:0},total_cost_usd:0,cost_per_accepted_usd:0}}}}),/\$0\.00/);
"""
    result = subprocess.run(
        [node, "-e", script],
        input=json.dumps(source.read_text().split("let impactEvaluationPanel;")[0]),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
