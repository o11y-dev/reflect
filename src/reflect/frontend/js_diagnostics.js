/* AI output remains untrusted hypotheses. Listing and opening reports make no model calls. */
function diagnosticMarkup(item, expanded=false){
  const result=item.result||{}, usage=item.model_usage||{};
  const hypotheses=(result.model_answer?.hypotheses||[]).map(h=>`<li><strong>${escHtml(h.observed_behavior)}</strong><p>${escHtml(h.suspected_mechanism)}</p><p>Prerequisites: ${escHtml(h.prerequisites.join('; '))}</p><p>Supporting executions: ${escHtml(h.supporting_execution_ids.join(', '))}. Counterexamples: ${escHtml(h.counterexample_execution_ids.join(', ')||'unavailable')}.</p><p>Proposed verification: ${escHtml(h.proposed_verification)}</p></li>`).join('');
  const decisions=(result.skill_decisions||[]).map(d=>`<li>${escHtml(d.proposed_action)} · ${escHtml(d.disposition)} · ${escHtml(d.guard_reason)}${d.base ? ` · exact base ${escHtml(d.base.version_id)}` : ''}<p>${escHtml(d.rationale)}</p></li>`).join('');
  const sources=(item.evidence_references||[]).map(ref=>`<li>${escHtml(ref.id)} · recorded check state ${escHtml(ref.verification)} <a class="ledger-button" href="${escHtml(sessionInspectionUrl({session_id:ref.session_id}))}">Open Session</a></li>`).join('');
  const counter=value=>value==null?'unknown':fmt(value);
  return `<article class="skill-detail-tile diagnostic-card" data-diagnostic-card="${escHtml(item.id)}"><div class="inbox-card-head"><h4 class="diagnostic-question">${escHtml(item.plan.question)}</h4><span class="ledger-pill">${escHtml(item.status)} · unverified</span></div>
    <details class="advanced-review"><summary>Full question</summary><p>${escHtml(item.plan.question)}</p></details>
    <p class="inbox-copy">${escHtml(item.plan.config.model)} · request starts ${counter(item.budget.used)}/1 · source freshness ${escHtml(item.evidence_state)}</p>
    <p class="review-panel-copy">AI hypotheses and proposed skill decisions require independent verification and operator review.</p>
    ${expanded?`<p class="inbox-copy">${escHtml(result.model_answer?.summary||result.reason||'Prepared; no model response recorded.')}</p><ul>${hypotheses}</ul><h5>Proposed skill decisions</h5><ul>${decisions||'<li>No skill decisions recorded.</li>'}</ul><details class="advanced-review"><summary>Source references and usage</summary><ul>${sources}</ul><p>Input ${counter(usage.input_tokens)} · cached input ${counter(usage.cached_input_tokens)} · output ${counter(usage.output_tokens)} tokens. Price unavailable.</p><p>Frozen plan ${escHtml(item.plan_hash)}. These records do not establish a native coding trial or measured benefit.</p></details>`:''}
    <button class="ledger-button" type="button" data-diagnostic-open="${escHtml(item.id)}">${expanded?'Recheck sources':'Inspect hypotheses and sources'}</button></article>`;
}

class DiagnosticPanel {
  constructor(container){
    this.container=container;
    container.addEventListener('click',event=>this.act(event));
    this.onVisible=()=>{if(document.visibilityState!=='hidden')this.load();};
    document.addEventListener('visibilitychange',this.onVisible);
    this.load();
  }
  async load(){
    if(!this.container.isConnected){document.removeEventListener('visibilitychange',this.onVisible);return;}
    if(this.loading || document.visibilityState==='hidden' || this.container.closest('[role=tabpanel]')?.hidden)return;
    this.loading=true;
    try{
      const data=await ledgerRequest('/api/diagnostics?limit=8');
      if(!this.container.isConnected)return;
      this.container.innerHTML=`<p class="review-panel-copy">Recorded AI analyses appear here after an operator prepares a bounded run. Opening a report rechecks its sources without contacting a model.</p><div data-diagnostic-status role="status"></div>${(data.diagnostics||[]).map(item=>diagnosticMarkup(item)).join('')||'<div class="session-ledger-empty">No AI diagnoses recorded.</div>'}<button type="button" class="ledger-button" data-diagnostic-refresh>Refresh analyses</button>`;
    }catch(error){this.container.innerHTML=`<p role="status">AI diagnoses unavailable: ${escHtml(error.message)}</p><button type="button" class="ledger-button" data-diagnostic-refresh>Retry</button>`;}
    finally{this.loading=false;}
  }
  async act(event){
    const button=event.target.closest('[data-diagnostic-open],[data-diagnostic-refresh]');
    if(!button||button.disabled)return;
    if(button.hasAttribute('data-diagnostic-refresh'))return this.load();
    button.disabled=true;
    try{
      const item=await ledgerRequest(`/api/diagnostics/${encodeURIComponent(button.dataset.diagnosticOpen)}`);
      const card=button.closest('[data-diagnostic-card]');
      if(card?.isConnected)card.outerHTML=diagnosticMarkup(item,true);
    }catch(error){const status=this.container.querySelector('[data-diagnostic-status]');if(status)status.textContent=error.message;}
    finally{if(button.isConnected)button.disabled=false;}
  }
}

let diagnosticPanel;
function loadDiagnostics(){
  if(!isLocalDashboard()||!reportSupportsServerFiltering()||isStaticDemo())return;
  const container=document.getElementById('impact-ai-diagnostics');
  if(!container)return;
  if(diagnosticPanel)diagnosticPanel.load();else diagnosticPanel=new DiagnosticPanel(container);
}
document.addEventListener('dashboard-route-changed',event=>{if(event.detail.tab==='impact')loadDiagnostics();});
if(new URLSearchParams(window.location.search).get('tab')==='impact')loadDiagnostics();
