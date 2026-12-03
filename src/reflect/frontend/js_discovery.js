const discoveryPeriods = {day:'Past day', week:'Past week', month:'Past month', all:'All time'};
const discoveryJobStates = {
  queued:'Queued', running:'Running', succeeded:'Completed', failed:'Failed', interrupted:'Interrupted',
};
const discoveryStages = {
  selecting_evidence:'Selecting captured evidence.',
  authoring:'The agent CLI is drafting from the selected evidence.',
  validating:'Validating draft citations against captured evidence.',
};
const discoveryJobActive = job => ['queued', 'running'].includes(job?.state);

function discoveryJobMarkup(job){
  if (!job) return '';
  const args = job.arguments || {};
  const result = job.result || {};
  const scope = [args.project_root, discoveryPeriods[args.period], result.agent || args.agent,
    job.created_at && fmtWorkflowDate(job.created_at)].filter(Boolean);
  const drafts = result.drafts || (result.candidate_ids || []).map((id, index) => ({
    candidate_id:id,
    skill_id:result.skill_ids?.[index],
    title:`Skill draft ${index + 1}`,
  }));
  const known = result.already_known || [];
  const reviewRows = items => items.map(item => {
    const title = item.title || 'Skill draft';
    const action = item.candidate_id
      ? `<button type="button" class="ledger-button" data-ledger-action="review-workflow" data-candidate-id="${escHtml(item.candidate_id)}" data-project-root="${escHtml(args.project_root)}" aria-label="Review ${escHtml(title)}">Review workflow</button>`
      : item.skill_id ? `<button type="button" class="ledger-button" data-ledger-action="review-skill" data-skill-id="${escHtml(item.skill_id)}" aria-label="Inspect ${escHtml(title)}">Inspect skill</button>` : '';
    return `<li><div><strong>${escHtml(title)}</strong>${item.reason ? `<p class="product-section-copy">${escHtml(item.reason)}</p>` : ''}</div>${action}</li>`;
  }).join('');
  const explanation = job.error || result.reason || (job.state === 'interrupted' ? 'Run discovery again when the backend is ready.' : '');
  const {scoped_session_count:scoped, evidence_session_count:evidence, prompt_bytes:promptBytes} = result;
  const countLabel = (count, label) => `${fmt(count)} ${label}${count === 1 ? '' : 's'}`;
  const evidenceSummary = Number.isFinite(evidence)
    ? Number.isFinite(scoped)
      ? `${fmt(evidence)} of ${countLabel(scoped, 'session')} supplied as evidence`
      : `${countLabel(evidence, 'session')} supplied as evidence`
    : Number.isFinite(scoped) ? `${countLabel(scoped, 'session')} in scope` : '';
  const usage = result.authoring_usage || {};
  const authoringSummary = [[promptBytes, 'prompt byte'], [usage.input_tokens, 'input token'],
    [usage.output_tokens, 'output token'], [usage.cached_input_tokens, 'cached input token']]
    .filter(([count]) => Number.isFinite(count)).map(([count, label]) => countLabel(count, label)).join(' · ');
  const details = `<p><strong>${escHtml(discoveryJobStates[job.state] || job.state)}</strong>${scope.length ? ` <span class="product-section-copy">${scope.map(escHtml).join(' · ')}</span>` : ''}</p>
    ${explanation ? `<p class="product-section-copy">${escHtml(explanation)}</p>` : ''}
    ${evidenceSummary ? `<p class="product-section-copy">${escHtml(evidenceSummary)}</p>` : ''}
    ${authoringSummary ? `<p class="product-section-copy">${escHtml(authoringSummary)}</p>` : ''}
    ${drafts.length ? `<h4 class="product-section-title">New drafts</h4><ul class="skill-discovery-results">${reviewRows(drafts)}</ul>` : ''}
    ${known.length ? `<h4 class="product-section-title">Previously discovered</h4><ul class="skill-discovery-results">${reviewRows(known)}</ul>` : ''}`;
  if (job.state !== 'succeeded') return details;
  const outcome = drafts.length ? `${countLabel(drafts.length, 'new suggestion')}` : 'No new suggestions';
  return `<details class="discovery-history"><summary>Last discovery <span>${escHtml(outcome)}</span></summary>${details}</details>`;
}

class SkillDiscoveryPanel {
  constructor(){
    const field = name => document.getElementById(`skill-discovery-${name}`);
    this.panel = document.getElementById('skill-discovery');
    this.toggle = field('toggle');
    this.form = field('form');
    this.project = field('project');
    this.period = field('period');
    this.harness = field('harness');
    this.harnessStatus = field('harness-status');
    this.formStatus = field('form-status');
    this.jobDetails = field('job');
    this.jobStatus = field('job-status');
    this.run = field('run');

    this.toggle.addEventListener('click', () => {
      this.form.hidden = !this.form.hidden;
      this.toggle.setAttribute('aria-expanded', String(!this.form.hidden));
      this.renderVisibility();
      if (!this.form.hidden) {
        this.project.focus();
        this.loadHarnesses();
      }
    });
    this.project.addEventListener('input', () => {
      this.harnessRequest = null;
      window.clearTimeout(this.harnessTimer);
      if (this.validProject) this.chosenAgent = null;
      this.validProject = null;
      this.updateRun();
      this.formStatus.textContent = '';
      this.harnessTimer = window.setTimeout(() => this.loadHarnesses(), 350);
    });
    this.harness.addEventListener('change', () => {
      this.chosenAgent = this.harness.value;
      this.updateRun();
      if (this.validProject) this.savePreference(this.validProject, this.chosenAgent);
    });
    this.form.addEventListener('submit', event => {
      event.preventDefault();
      this.submit();
    });
    document.addEventListener('dashboard-route-changed', event => {
      this.visible = event.detail.tab === 'skills' && isLocalDashboard() && reportSupportsServerFiltering() && !isStaticDemo();
      this.toggle.hidden = !this.visible;
      if (this.visible) this.poll(true);
      else window.clearTimeout(this.pollTimer);
    });
    document.addEventListener('visibilitychange', () => {
      if (this.visible && document.visibilityState !== 'hidden') this.poll(true);
    });
  }

  renderVisibility(){
    this.panel.hidden = this.form.hidden && !this.job && !this.jobStatus.textContent;
  }

  updateRun(){
    this.run.disabled = !this.validProject || this.validProject !== this.project.value.trim()
      || !this.harness.value || this.harness.disabled || Boolean(this.submitting) || discoveryJobActive(this.job);
  }

  setHarnesses(message){
    this.harness.disabled = true;
    this.harness.innerHTML = `<option value="">${escHtml(message)}</option>`;
    this.harnessStatus.textContent = '';
    this.updateRun();
  }

  async loadHarnesses(){
    const project = this.project.value.trim();
    const request = this.harnessRequest = {};
    this.validProject = null;
    this.updateRun();
    try {
      const query = project ? '?' + new URLSearchParams({project_root:project}) : '';
      const {harnesses, preferred} = await ledgerRequest(`/api/discovery/harnesses${query}`);
      if (this.harnessRequest !== request || this.project.value.trim() !== project) return;
      const available = harnesses.filter(item => item.available);
      const selected = available.find(item => item.id === this.chosenAgent)
        || available.find(item => item.id === preferred) || (available.length === 1 ? available[0] : null);
      this.validProject = project;
      const placeholder = available.length ? 'Select an agent CLI' : 'No agent CLI available';
      this.harness.innerHTML = (selected ? '' : `<option value="" disabled>${placeholder}</option>`)
        + harnesses.map(item => `<option value="${escHtml(item.id)}"${item.available ? '' : ' disabled'}>${escHtml(item.label)}</option>`).join('');
      this.harness.value = selected?.id || '';
      this.harnessStatus.textContent = harnesses.filter(item => item.reason)
        .map(item => `${item.label} — ${item.reason}`).join(' ');
      this.harness.disabled = !available.length;
      if (project && this.chosenAgent && selected?.id === this.chosenAgent && preferred !== this.chosenAgent) {
        this.savePreference(project, this.chosenAgent);
      }
    } catch (error) {
      if (this.harnessRequest !== request || this.project.value.trim() !== project) return;
      if (error.status === 422 && project) {
        this.formStatus.textContent = 'Enter an existing project folder to run discovery.';
      } else {
        this.setHarnesses('Agent CLIs unavailable');
        this.harnessStatus.textContent = error.status === 404
          ? 'This dashboard requires a newer Reflect backend to list agents. Update and restart the local service.'
          : error.message;
      }
    }
    this.updateRun();
  }

  savePreference(project, agent){
    // Save rapid changes in selection order. The current run uses the selection directly.
    this.preferenceWrite = Promise.resolve(this.preferenceWrite).then(() =>
      ledgerRequest('/api/discovery/harnesses/preference', {method:'PUT',body:{project_root:project,agent}})
    ).catch(error => {
      if (this.project.value.trim() === project && this.harness.value === agent) {
        this.formStatus.textContent = `Could not save the agent preference. ${error.message}`;
      }
    });
  }

  async submit(){
    if (this.run.disabled) return;
    this.submitting = true;
    this.formStatus.textContent = 'Submitting discovery…';
    this.updateRun();
    try {
      const body = {project_root:this.project.value.trim(), period:this.period.value, agent:this.harness.value};
      const job = await ledgerRequest('/api/skills/discover', {method:'POST',body});
      this.formStatus.textContent = '';
      this.form.hidden = true;
      this.toggle.setAttribute('aria-expanded','false');
      this.toggle.focus();
      this.renderJob(job);
      this.schedulePoll();
    } catch (error) {
      this.formStatus.textContent = `Could not start discovery. ${error.message}`;
    } finally {
      this.submitting = false;
      this.updateRun();
    }
  }

  schedulePoll(){
    window.clearTimeout(this.pollTimer);
    if (this.visible && dashboardDocumentActive && document.visibilityState !== 'hidden') {
      this.pollTimer = window.setTimeout(() => this.poll(), discoveryJobActive(this.job) ? 1500 : 10000);
    }
  }

  async poll(checkList = false){
    if (this.polling || this.submitting || !dashboardDocumentActive || document.visibilityState === 'hidden') return;
    const previousJob = this.job;
    this.polling = true;
    try {
      let job;
      if (!checkList && discoveryJobActive(previousJob)) {
        job = await ledgerRequest(`/api/jobs/${encodeURIComponent(previousJob.job_id)}`);
      } else {
        const {jobs} = await ledgerRequest('/api/jobs?kind=skill_discovery');
        job = jobs.find(item => item.state === 'running') || jobs.find(discoveryJobActive) || jobs[0];
      }
      if (this.job !== previousJob || this.submitting) return;
      this.renderJob(job);
      if (discoveryJobActive(previousJob) && job?.state === 'succeeded' && job.job_id === previousJob.job_id) {
        invalidateImprovementData();
        refreshImprovementSurfaces().catch(() => {});
      }
    } catch (error) {
      if (this.job !== previousJob || this.submitting) return;
      this.jobStatus.textContent = `Discovery status is temporarily unavailable. ${error.message}`;
      this.renderVisibility();
    } finally {
      this.polling = false;
      this.schedulePoll();
    }
  }

  renderJob(job){
    this.job = job;
    if (job?.arguments?.project_root && !this.project.value.trim() && this.form.hidden) {
      this.project.value = job.arguments.project_root;
      this.period.value = job.arguments.period || 'week';
    }
    const markup = discoveryJobMarkup(job);
    if (markup !== this.jobMarkup) {
      this.jobMarkup = markup;
      this.jobDetails.innerHTML = markup;
    }
    const status = {
      queued:'Waiting for the discovery worker.',
      running:discoveryStages[job?.progress?.stage] || 'The agent CLI is analyzing captured sessions.',
    }[job?.state] || '';
    if (this.jobStatus.textContent !== status) this.jobStatus.textContent = status;
    this.updateRun();
    this.renderVisibility();
  }
}

const skillDiscovery = new SkillDiscoveryPanel();
