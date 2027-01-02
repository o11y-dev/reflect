/* Canonical comparison presentation shared by Sessions and Explore. */
function comparisonNumber(value){
  return value == null ? 'Unavailable' : Number(value).toLocaleString(undefined,{maximumFractionDigits:4});
}
function renderResourceComparison(data){
  const display = comparisonNumber;
  const distribution = metric => `${display(metric.median)} <small>n=${metric.sample_count}; ${metric.missing_count} unavailable<br>p25–p75 ${display(metric.p25)}–${display(metric.p75)}</small>`;
  const rows = Object.values(data.metrics).map(metric => {
    const delta = metric.absolute_delta;
    const better = delta != null && (metric.direction === 'lower' ? delta < 0 : delta > 0);
    const color = delta == null || metric.direction === 'descriptive' || delta === 0 ? 'var(--text-2)' : better ? 'var(--green)' : 'var(--red)';
    const change = delta == null ? 'Unavailable' : `${delta > 0 ? '+' : ''}${display(delta)}${metric.percent_delta == null ? '' : ` (${metric.percent_delta > 0 ? '+' : ''}${display(metric.percent_delta)}%)`}`;
    return `<tr><td>${escHtml(metric.label)} <small>${escHtml(metric.unit)}</small></td><td>${distribution(metric.reference)}</td><td>${distribution(metric.candidate)}</td><td style="color:${color}">${change}<small>${escHtml(metric.reason || '')}</small></td><td>${display(metric.reference.total)} / ${display(metric.candidate.total)}</td></tr>`;
  }).join('');
  const evidence = side => `<section class="comparison-evidence"><h4>${escHtml(side.label)} · ${side.member_count} sessions</h4><p>${Object.entries(side.counts).map(([name,count])=>`${escHtml(name.replaceAll('_',' '))}: ${count}`).join(' · ')}</p>${side.profiles.map(profile=>`<p><strong>${escHtml(profile.label)}</strong> · ${profile.member_count} members · capture ${escHtml(profile.coverage_state)}<br><code>${escHtml(profile.profile_id)}</code></p>`).join('')}${side.members.map(member=>{
    const params = new URLSearchParams(currentParams()); params.set('tab','sessions'); params.set('session',member.session_id);
    const rules = member.quality.breakdown.map(rule=>`<li>${escHtml(rule.id)} v${rule.version} · ${rule.available ? comparisonNumber(rule.earned) : 'Unavailable'} · ${escHtml(rule.summary || '')}</li>`).join('');
    return `<details><summary>${escHtml(member.session_id)} · quality ${display(member.quality.score)} · ${display(member.quality.coverage_pct)}% coverage</summary><a href="?${escHtml(params.toString())}">Inspect session</a><p>Quality rules <code>${escHtml(member.quality.rules_fingerprint)}</code></p><ul>${rules}</ul><p>${escHtml(member.quality.reason || '')}</p><p>Observed artifacts: ${escHtml(JSON.stringify(member.context.observed_counts))}; other evidence: ${escHtml(JSON.stringify(member.context.other_counts))}</p><p>${member.context.warnings.map(escHtml).join(' ')}</p><details><summary>Source coverage receipts (${member.context.coverage_offset}–${member.context.coverage_offset+member.context.coverage.length} of ${member.context.coverage_receipt_count})</summary><pre>${escHtml(JSON.stringify(member.context.coverage,null,2))}</pre></details><details><summary>Context events ${member.context_offset}–${member.context_offset+member.context_events.length} of ${member.context_event_count}</summary><pre>${escHtml(JSON.stringify(member.context_events,null,2))}</pre></details><details><summary>Usage and reliability coverage</summary><pre>${escHtml(JSON.stringify({usage:member.usage,reliability:member.reliability},null,2))}</pre></details></details>`;
  }).join('')}</section>`;
  const basis = data.grouping_basis;
  const grouping = basis?.method === 'keyword_rules' ? `<p class="comparison-caveats">Heuristic keyword grouping · rule v${escHtml(String(basis.rule_version))}. Matched terms: ${escHtml((basis.matched_terms || []).join(', ') || 'Unavailable')}. Task equivalence is unverified.</p>` : '';
  const total = Math.max(data.reference.member_count,data.candidate.member_count);
  const offset = data.reference.offset, limit = data.reference.limit;
  const moreContext = [...data.reference.members,...data.candidate.members].some(member=>member.context_event_count>member.context_offset+member.context_events.length || member.context.coverage_receipt_count>member.context.coverage_offset+member.context.coverage.length);
  const contextOffset = [...data.reference.members,...data.candidate.members][0]?.context_offset || 0;
  return `${grouping}<div class="comparison-scope"><strong>Full lifetime of selected sessions</strong><p>Date filters select session starts in a UTC half-open window. Deltas compare candidate minus reference per-session medians. Totals are separate; reasoning is an output subset.</p><small>Published generation ${escHtml(data.generation)}</small></div><div class="analysis-table-scroll"><table class="data-table comparison-table"><thead><tr><th>Metric</th><th>Reference median</th><th>Candidate median</th><th>Delta</th><th>Eligible sample totals A / B</th></tr></thead><tbody>${rows}</tbody></table></div><p class="comparison-caveats">${data.warnings.map(escHtml).join(' ')}</p><div class="comparison-paging"><button type="button" data-member-offset="${Math.max(0,offset-limit)}" ${offset===0?'disabled':''}>Previous members</button><span>Members ${offset}–${Math.min(offset+limit,total)} of ${total} per side</span><button type="button" data-member-offset="${offset+limit}" ${offset+limit>=total?'disabled':''}>Next members</button><button type="button" data-context-offset="${Math.max(0,contextOffset-50)}" ${contextOffset===0?'disabled':''}>Previous context events</button><button type="button" data-context-offset="${contextOffset+50}" ${moreContext?'':'disabled'}>Next context events</button></div><div class="comparison-evidence-grid">${evidence(data.reference)}${evidence(data.candidate)}</div>`;
}

class DashboardComparisons {
  constructor(){
    this.sessionA = document.getElementById('cmp-a');
    this.sessionB = document.getElementById('cmp-b');
    this.sessionResult = document.getElementById('cmp-result');
    this.cohortSummary = document.getElementById('cohort-comparison-summary');
    this.cohortResult = document.getElementById('cohort-comparison-details');
    this.contextSummary = document.getElementById('cohort-baseline-agents');
    const params = currentParams();
    this.a = params.get('cmpA') || ''; this.b = params.get('cmpB') || '';
    this.cohort = params.get('cmpCohort') || ''; this.ref = params.get('cmpRef') || ''; this.cand = params.get('cmpCandidate') || '';
    this.filters = this.membershipFilters(params); this.optionOffset = 0; this.optionsToken = 0;
    this.tokens = {sessions:0,cohorts:0}; this.pages = {sessions:0,cohorts:0}; this.contextPages = {sessions:0,cohorts:0};
    this.sessionA?.addEventListener('change',()=>{this.a=this.sessionA.value;this.selectSessions();});
    this.sessionB?.addEventListener('change',()=>{this.b=this.sessionB.value;this.selectSessions();});
    document.getElementById('cmp-clear')?.addEventListener('click',()=>{this.a='';this.b='';this.selectSessions();});
    document.getElementById('cmp-options-prev')?.addEventListener('click',()=>{this.optionOffset=Math.max(0,this.optionOffset-50);this.refreshOptions(true);});
    document.getElementById('cmp-options-next')?.addEventListener('click',()=>{this.optionOffset+=50;this.refreshOptions(true);});
    for (const [mode,root] of [['sessions',this.sessionResult],['cohorts',this.cohortResult]]) root?.addEventListener('click',event=>{
      const member = event.target.closest('[data-member-offset]'), context = event.target.closest('[data-context-offset]');
      if (!member && !context) return;
      if (member) { this.pages[mode]=Number(member.dataset.memberOffset); this.contextPages[mode]=0; }
      if (context) this.contextPages[mode]=Number(context.dataset.contextOffset);
      this.loadComparison(mode);
    });
    document.addEventListener('dashboard-filters-changed',event=>{
      this.filters = this.membershipFilters(currentParams());
      this.optionOffset=0;
      this.refreshOptions(true);
      this.loadComparison('sessions');
    });
    document.addEventListener('dashboard-route-changed',()=>{
      const params=currentParams();
      this.a=params.get('cmpA') || '';this.b=params.get('cmpB') || '';
      this.cohort=params.get('cmpCohort') || '';this.ref=params.get('cmpRef') || '';this.cand=params.get('cmpCandidate') || '';
      this.filters=this.membershipFilters(params);this.optionOffset=0;
      this.pages={sessions:0,cohorts:0};this.contextPages={sessions:0,cohorts:0};
      this.pinSessions();this.refreshOptions(true);this.loadComparison('sessions');
    });
    for (const id of ['session-compare','usage-diagnostics']) document.getElementById(id)?.addEventListener('toggle',()=>{
      this.refreshOptions();
      if(id==='session-compare') this.loadComparison('sessions');
    });
    this.pinSessions();
    this.refreshOptions();
    this.loadComparison('sessions');
  }
  membershipFilters(params){
    const filters={};
    const agents=params.get('agents') || params.get('agent');if(agents) filters.agent=agents;
    const model=params.get('model');if(model && model!=='all') filters.model=model;
    const range=params.get('range') || (params.get('session') || !D.sql_backed ? 'all' : D.range || '7d');
    const days=range==='24h'?1:/^\d+d$/.test(range)?Number(range.slice(0,-1)):null;
    if(days) filters.date_from=new Date(Date.now()-days*86400000).toISOString();
    return filters;
  }
  available(){ return D.sql_backed && reportSupportsServerFiltering(); }
  pinSessions(){
    const options=this.options?.sessions || [];
    for (const [select,selected] of [[this.sessionA,this.a],[this.sessionB,this.b]]) {
      if (!select) continue;
      const choices=new Map(options.map(session=>[session.id,`${session.id} · ${session.agent} · ${session.started_at || ''}`]));
      if (selected && !choices.has(selected)) choices.set(selected,`${selected} · selected outside this page`);
      select.innerHTML='<option value="">— select —</option>'+[...choices].map(([id,label])=>`<option value="${escHtml(id)}">${escHtml(label)}</option>`).join('');
      select.value=selected;
    }
  }
  save(){
    updateUrlParams(params=>{
      for (const [key,value] of [['cmpA',this.a],['cmpB',this.b],['cmpCohort',this.cohort],['cmpRef',this.ref],['cmpCandidate',this.cand]]) {
        if (value) params.set(key,value); else params.delete(key);
      }
    });
  }
  selectSessions(){
    this.pages.sessions=0; this.contextPages.sessions=0; this.pinSessions(); this.save(); this.loadComparison('sessions');
  }
  needsOptions(){
    const params=currentParams(),tab=params.get('tab') || 'inbox';
    return tab==='sessions' && document.getElementById('session-compare')?.open
      || tab==='explore' && (params.get('view') || 'usage')==='usage'
        && (document.getElementById('usage-diagnostics')?.open || params.get('cmpCohort'));
  }
  async refreshOptions(force=false){
    if (!this.needsOptions()) return;
    if (!this.available()) {
      if (this.cohortSummary) this.cohortSummary.textContent='Connect to the local backend to compare canonical sessions and matched cohorts.';
      return;
    }
    const key=JSON.stringify([this.filters,this.optionOffset,D.snapshot_completed_at]);
    if (!force && this.optionKey===key) return;
    this.optionKey=key;
    const token=++this.optionsToken;
    ++this.tokens.cohorts;
    if (this.cohortResult) this.cohortResult.textContent='Loading matched cohort options…';
    if (this.contextSummary) this.contextSummary.textContent='Loading captured context profiles…';
    try {
      const query=new URLSearchParams({...this.filters,offset:this.optionOffset,limit:50});
      const options=await ledgerRequest('/api/session-comparison-cohorts?'+query);
      if (token!==this.optionsToken) return;
      this.options=options; this.pinSessions(); this.renderCohorts();
      const prev=document.getElementById('cmp-options-prev'), next=document.getElementById('cmp-options-next');
      if (prev) prev.disabled=this.optionOffset===0;
      if (next) next.disabled=this.optionOffset+options.sessions.length>=options.session_count;
      const caption=document.getElementById('cmp-options-caption');
      if (caption) caption.textContent=`Session choices ${this.optionOffset}–${this.optionOffset+options.sessions.length} of ${options.session_count}. Selected IDs stay pinned across pages.`;
      this.loadComparison('cohorts');
    } catch(error){
      if (token!==this.optionsToken) return;
      this.optionKey=null;
      if (this.cohortSummary) this.cohortSummary.textContent=error.message;
      if (this.cohortResult) this.cohortResult.textContent='Comparison unavailable until discovery succeeds.';
      if (this.contextSummary) this.contextSummary.textContent='Context profile options are unavailable.';
    }
  }
  renderCohorts(){
    if (!this.cohortSummary || !this.options) return;
    if (!this.cohort && this.options.cohorts.length) this.cohort=this.options.cohorts[0].key;
    const cohort=this.options.cohorts.find(item=>item.key===this.cohort);
    if (cohort && !this.ref) this.ref=cohort.profiles[0]?.profile_id || '';
    if (cohort && !this.cand) this.cand=cohort.profiles.find(profile=>profile.profile_id!==this.ref)?.profile_id || '';
    const choices=(items,value,label,key)=>items.map(item=>`<option value="${escHtml(item[key])}" ${item[key]===value?'selected':''}>${escHtml(label(item))}</option>`).join('');
    this.cohortSummary.innerHTML=`<p>Closed root sessions in heuristic groups: ${this.options.eligible_sessions}. Agent, observed model and start-date filters select membership; metrics cover each session's full lifetime. Context profiles describe captured artifacts.</p><p>Keyword rules · v${escHtml(String(this.options.grouping_basis?.rule_version || 2))}. Matched terms: ${escHtml((cohort?.grouping_basis?.matched_terms || []).join(', ') || 'Unavailable')}. Task equivalence is unverified.</p><p>Exclusions: ${escHtml(JSON.stringify(this.options.excluded_counts))}</p><div class="comparison-controls"><label>Heuristic keyword group<select id="cohort-key" class="compare-select"><option value="">— select —</option>${choices(this.options.cohorts,this.cohort,item=>`${item.label} · ${item.member_count} sessions`,'key')}</select></label><label>Reference context<select id="cohort-reference" class="compare-select"><option value="">— select —</option>${choices(cohort?.profiles || [],this.ref,item=>`${item.label} · ${item.member_count} sessions`,'profile_id')}</select></label><label>Candidate context<select id="cohort-candidate" class="compare-select"><option value="">— select —</option>${choices(cohort?.profiles || [],this.cand,item=>`${item.label} · ${item.member_count} sessions`,'profile_id')}</select></label></div>`;
    this.contextSummary.innerHTML=(cohort?.profiles || []).map(profile=>`<details><summary>${escHtml(profile.label)} · ${profile.member_count} sessions</summary><p>Exposure ${escHtml(profile.exposure)} · capture ${escHtml(profile.coverage_state)}</p><pre>${escHtml(JSON.stringify(profile.artifacts,null,2))}</pre><p>${profile.warnings.map(escHtml).join(' ')}</p></details>`).join('') || 'No eligible matched history. Exclusions explain missing evidence; no unknown profile is labelled unguided.';
    document.getElementById('cohort-key')?.addEventListener('change',event=>{this.cohort=event.target.value;this.ref='';this.cand='';this.pages.cohorts=0;this.contextPages.cohorts=0;this.renderCohorts();this.save();this.loadComparison('cohorts');});
    for (const [id,field] of [['cohort-reference','ref'],['cohort-candidate','cand']]) document.getElementById(id)?.addEventListener('change',event=>{this[field]=event.target.value;this.pages.cohorts=0;this.contextPages.cohorts=0;this.save();this.loadComparison('cohorts');});
  }
  async loadComparison(mode){
    const token=++this.tokens[mode];
    const root=mode==='sessions'?this.sessionResult:this.cohortResult;
    if (!root) return;
    const cohort=this.options?.cohorts?.find(item=>item.key===this.cohort);
    const valid=mode==='sessions'?this.a && this.b && this.a!==this.b:cohort && this.ref!==this.cand && cohort.profiles.some(p=>p.profile_id===this.ref) && cohort.profiles.some(p=>p.profile_id===this.cand);
    if (!valid) {root.textContent=mode==='sessions'?'Select two different sessions.':'Select two observed context profiles in one matched cohort. At least two profiles are needed.';return;}
    if (!this.available()) {root.textContent='Comparisons require the local backend.';return;}
    const body={mode,offset:this.pages[mode],limit:25,context_offset:this.contextPages[mode],...(mode==='sessions'?{session_a:this.a,session_b:this.b}:{cohort_key:this.cohort,reference_profile_id:this.ref,candidate_profile_id:this.cand,filters:this.filters})};
    root.textContent='Loading canonical lifetime evidence…';
    try {
      const data=await ledgerRequest('/api/session-comparisons',{method:'POST',body});
      if (token!==this.tokens[mode]) return;
      if (mode==='cohorts' && this.options && data.generation!==this.options.generation) { this.refreshOptions(true); return; }
      root.innerHTML=renderResourceComparison(data);
    } catch(error){
      if (token!==this.tokens[mode]) return;
      root.textContent=error.message;
      if (mode==='cohorts' && [404,409].includes(error.status)) this.refreshOptions(true);
    }
  }
}
var dashboardComparisons = new DashboardComparisons();
function buildCohortComparison(){ dashboardComparisons?.refreshOptions(); }
