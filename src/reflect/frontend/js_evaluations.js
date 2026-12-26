/* Controlled trials read the same report as CLI/MCP; ordinary Impact keeps its cohorts. */
function controlledEvaluationMarkup(item){
  const report = item.report || {}, pairs = report.pairs || {}, setup = report.setup || {};
  const value = number => number == null ? 'unavailable' : fmt(number);
  const money = number => Number.isFinite(number) && number >= 0 ? new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',minimumFractionDigits:2,maximumFractionDigits:6}).format(number) : 'unavailable';
  const method = report.mode === 'demo' ? 'Reference simulation' : report.method === 'skill_mcp' ? 'Reviewed skill via MCP' : report.method === 'curated_guidance' ? 'Curated scenario guidance' : 'Treatment unverified';
  const variants = Object.entries(report.variants || {}).map(([name, variant]) => {
    const duration = variant.total_seconds || {};
    const taskTime = duration.count === variant.planned && duration.total != null ? `${value(duration.total)} s` : 'unavailable';
    return `<div class="inbox-copy">${escHtml(name)}: ${value(variant.accepted)} / ${value(variant.planned)} accepted · ${value(variant.failed)} failed · ${value(variant.unknown)} unknown · usage ${value(variant.usage_known)}/${value(variant.planned)}<br>Task time total ${taskTime} · time coverage ${value(duration.count)}/${value(variant.planned)} · USD estimate total ${money(variant.total_cost_usd)} · estimate / accepted ${money(variant.cost_per_accepted_usd)} · priced ${value(variant.priced)}/${value(variant.planned)}</div>`;
  }).join('');
  const trials = (item.trials || []).map(trial => `<li>${escHtml(trial.variant)} · guidance: ${escHtml(trial.delivery)} · Agent completion claim: ${trial.completion_recorded ? 'recorded' : 'unavailable'} · Independent acceptance: ${trial.accepted === true ? 'passed' : trial.accepted === false ? 'failed' : 'unknown'} ${trial.session_id ? `<a class="ledger-button" href="${escHtml(sessionInspectionUrl({session_id:trial.session_id}))}">Open Session</a>` : ''}</li>`).join('');
  const retryable = ['failed','interrupted'].includes(item.state) && report.recorded_attempts === 0;
  const sources = (report.treatment?.source_session_ids || []).map(id => `<a class="ledger-button" href="${escHtml(sessionInspectionUrl({session_id:id}))}">Source Session</a>`).join(' ');
  return `<article class="skill-detail-tile"><div class="inbox-card-head"><h4>Controlled evaluation</h4><span class="ledger-pill">${escHtml(report.mode === 'demo' ? 'DEMO / SIMULATION' : item.state)}</span></div>
    <p class="inbox-copy">${escHtml(method)} · ${escHtml(report.requested_model || 'Reference simulation')} · ${value(pairs.complete)} / ${value(pairs.planned)} complete pairs. Both accepted ${value(pairs.both_accepted)} · baseline only ${value(pairs.baseline_only)} · guided only ${value(pairs.guided_only)} · neither ${value(pairs.neither_accepted)}.</p>
    ${item.execution?.error ? `<p class="inbox-copy" role="status">${escHtml(item.execution.error)}</p>` : ''}${variants}<p class="inbox-copy">Setup: ${value(setup.planned)} source/discovery invocations; usage coverage ${value(setup.usage_known)}/${value(setup.planned)}; USD estimate ${money(setup.total_cost_usd)}. Setup is separate from ongoing cost. Missing usage and prices remain unavailable.</p>
    ${report.treatment ? `<p class="ledger-status">Reviewed version ${escHtml(report.treatment.version_id)} · content ${escHtml(report.treatment.content_hash)}</p>${sources}` : ''}
    <details class="advanced-review"><summary>Delivery and independent checks</summary><ul>${trials || '<li>No trials recorded yet.</li>'}</ul><p>Delivery, agent claims and independent correctness are separate signals. Adherence is unavailable without captured evidence.</p></details>
    <div class="ledger-actions"><button class="ledger-button" type="button" data-evaluation-report="${escHtml(item.id)}">Download portable report</button>${item.state === 'planned' || retryable ? `<button class="ledger-button primary" type="button" data-evaluation-run="${escHtml(item.id)}">${retryable ? 'Retry frozen plan' : 'Run frozen plan'}</button>` : ''}</div></article>`;
}

class ControlledEvaluationPanel {
  constructor(container, {skillId = '', versions = []} = {}){
    this.container = container;
    this.skillId = skillId;
    this.versions = versions;
    this.onVisibility = () => { if (document.visibilityState !== 'hidden') this.load(); };
    document.addEventListener('visibilitychange', this.onVisibility);
    container.addEventListener('click', event => this.act(event));
    this.load();
  }
  async load(){
    window.clearTimeout(this.timer);
    if (!this.container.isConnected){ document.removeEventListener('visibilitychange', this.onVisibility); return; }
    if (document.visibilityState === 'hidden' || this.container.closest('[role=tabpanel]')?.hidden || this.container.closest('dialog')?.open === false) return;
    if (this.loading) return;
    this.loading = true;
    try {
      const query = this.skillId ? `&skill_id=${encodeURIComponent(this.skillId)}` : '';
      const [data, pilotData] = await Promise.all([
        ledgerRequest(`/api/evaluations?limit=10${query}`),
        this.skillId ? ledgerRequest('/api/evaluation-pilots?limit=20') : Promise.resolve({pilots:[]}),
      ]);
      if (!this.container.isConnected) return;
      const plans = (pilotData.pilots || []).flatMap(pilot => this.versions
        .filter(version => (pilot.candidate_ids || []).includes(version.workflow_candidate_id) && pilot.stage === 'review_ready')
        .map(version => ({pilot,version})));
      this.plans = plans;
      const options = plans.map(({pilot,version}, index) => `<option value="${index}">Version ${escHtml(version.version)} · ${escHtml(pilot.model)} · ${pilot.max_invocations - pilot.used_invocations} starts remaining</option>`).join('');
      this.container.innerHTML = `<p class="review-panel-copy">Each frozen plan names its added guidance. Compare accepted outcomes and resources for the selected cases. Before/after workflow comparisons keep their own eligibility requirements.</p>
        ${options ? `<label>Reviewed version and held-out pilot pack <select data-evaluation-choice>${options}</select></label><button type="button" class="ledger-button primary" data-evaluation-plan>Evaluate: freeze plan</button><p class="ledger-status">Freezing makes zero agent calls. Run the saved plan to start its bounded live trials.</p>` : this.skillId ? '<p class="ledger-status">No compatible reviewed pilot is ready. Prepare a scoped pilot with <code>reflect evaluate pilot prepare</code>, collect sessions, then review its discovered skill.</p>' : ''}
        <div data-evaluation-status role="status"></div>${(data.evaluations || []).map(controlledEvaluationMarkup).join('') || '<div class="session-ledger-empty"><strong>No controlled tests recorded yet.</strong><p>Choose a repeated task and a reviewed skill. Prepare a compatible pilot, then use the skill’s Evaluate action to freeze the comparison.</p><p>Preparing a plan makes no model calls. A live test records independent checks, time, available priced usage and setup overhead.</p></div>'}`;
      this.timer = window.setTimeout(() => this.load(), 5000);
    } catch (error){
      this.container.innerHTML = `<p class="inbox-copy" role="status">Controlled evaluations unavailable: ${escHtml(error.message)}</p><button type="button" class="ledger-button" data-evaluation-retry>Retry</button>`;
    } finally { this.loading = false; }
  }
  async act(event){
    const button = event.target.closest('[data-evaluation-run],[data-evaluation-plan],[data-evaluation-retry],[data-evaluation-report]');
    if (!button || button.disabled) return;
    if (button.hasAttribute('data-evaluation-retry')) return this.load();
    button.disabled = true;
    const status = this.container.querySelector('[data-evaluation-status]');
    try {
      if (button.hasAttribute('data-evaluation-report')){
        const response = await reportReadResponse(`/api/evaluations/${encodeURIComponent(button.dataset.evaluationReport)}/report?format=html`);
        if (!response.ok) throw new Error('The portable report is unavailable.');
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url; link.download = 'reflect-evaluation.html'; link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        return;
      }
      if (button.hasAttribute('data-evaluation-plan')){
        const choice = this.plans[Number(this.container.querySelector('[data-evaluation-choice]').value)];
        await ledgerRequest(`/api/evaluation-pilots/${encodeURIComponent(choice.pilot.id)}/plan`, {method:'POST',body:{version_id:choice.version.id}});
      } else {
        const job = await ledgerRequest(`/api/evaluations/${encodeURIComponent(button.dataset.evaluationRun)}/run`, {method:'POST'});
        if (status) status.textContent = `Trial job ${job.state}. Results refresh while this view is open.`;
      }
      await this.load();
    } catch (error){ if (status) status.textContent = error.message; }
    finally { if (button.isConnected) button.disabled = false; }
  }
}

function loadControlledEvaluations(container, options){
  if (!container || !isLocalDashboard() || !reportSupportsServerFiltering() || isStaticDemo()) return;
  return new ControlledEvaluationPanel(container, options);
}

let impactEvaluationPanel;
document.addEventListener('dashboard-route-changed', event => {
  if (event.detail.tab === 'impact' && !impactEvaluationPanel) {
    impactEvaluationPanel = loadControlledEvaluations(document.getElementById('impact-controlled-evaluations'));
  } else if (event.detail.tab === 'impact') {
    impactEvaluationPanel?.load();
  } else if (impactEvaluationPanel) {
    window.clearTimeout(impactEvaluationPanel.timer);
  }
});
if (new URLSearchParams(window.location.search).get('tab') === 'impact') {
  impactEvaluationPanel = loadControlledEvaluations(document.getElementById('impact-controlled-evaluations'));
}
