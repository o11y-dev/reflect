/* Source-backed retrieval has its own state, requests and freshness. */
class HistoryBrowser {
  constructor(status, initial) {
    this.status = status;
    this.workspace = status.workspace;
    this.initialWorkspace = status.workspace;
    this.settingsScope = null;
    this.settingsLoading = false;
    this.settingsSaving = false;
    this.rows = initial.sessions || [];
    this.nextOffset = initial.next_offset;
    this.selected = '';
    this.page = null;
    this.pane = 'conversation';
    this.flights = new Map();
    this.pageStarts = [];
    this.generation = 0;
    this.analysis = new Map();
    this.analysisGeneration = 0;
  }
  async api(resource, params = {}, {slot = resource, method = 'GET', body = null} = {}) {
    this.flights.get(slot)?.abort();
    const controller = new AbortController();
    this.flights.set(slot, controller);
    const response = await fetch('/api/history/' + resource + (method === 'GET' ? '?' + new URLSearchParams({workspace:this.workspace, ...params}) : ''), {
      method, headers:{'X-Reflect-API-Version':'{{ reflect_api_version }}', Accept:'application/json', ...(body ? {'Content-Type':'application/json'} : {})},
      body:body ? JSON.stringify(body) : null, cache:'no-store', signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
    });
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || data.detail || 'History is temporarily unavailable.');
      error.status = response.status;
      throw error;
    }
    return data;
  }
  mount() {
    this.list = document.getElementById('sb-list');
    this.detail = document.getElementById('sb-detail');
    this.listView = document.getElementById('session-table-view');
    this.detailView = document.getElementById('session-detail-view');
    this.search = document.getElementById('sb-search');
    this.search.value = currentParams().get('q') || '';
    this.search.placeholder = 'Search conversations…';
    for (const id of ['filter-model','filter-status','filter-sort']) document.getElementById(id).closest('.filter-field').hidden = true;
    document.getElementById('session-compare').hidden = true;
    const controls = document.createElement('section');
    controls.className = 'history-controls';
    controls.setAttribute('aria-label', 'History scope and settings');
    const scopes = [...new Set([this.workspace, ...(this.status.workspaces || []).map(row => row.workspace)])];
    controls.innerHTML = `<label>Workspace<select id="history-workspace" aria-label="History workspace">${scopes.map(root => `<option value="${escHtml(root)}" ${root === this.workspace ? 'selected' : ''}>${escHtml(root.split('/').filter(Boolean).pop() || root)}</option>`).join('')}</select></label>
      <label>Match<select id="history-match" aria-label="Search match"><option value="lexical">All words</option><option value="phrase">Exact phrase</option><option value="substring">Literal substring</option></select></label>
      <span class="history-freshness" id="history-status" role="status"></span>
      <details><summary>History settings</summary><form id="history-settings"><label><input name="content" type="checkbox" ${this.status.policy.include_content ? 'checked' : ''}>Index redacted conversation text</label><label><input name="tools" type="checkbox" ${this.status.policy.include_tools ? 'checked' : ''}>Include redacted tool excerpts</label><label>Keep content for <input name="retention" type="number" min="1" max="3650" value="${this.status.policy.retention_days}" style="width:70px"> days</label><p class="history-meta">Content stays on this machine. Turning content off removes its History index.</p><button class="ledger-button" type="submit">Save History settings</button></form></details>`;
    document.getElementById('tab-sessions').prepend(controls);
    this.controls = controls;
    const recent = document.createElement('details');
    recent.className = 'history-impact';
    recent.innerHTML = '<summary>Did Reflect help? <small>Recent reviews in this workspace</small></summary><div aria-live="polite"></div>';
    controls.after(recent);
    this.recent = recent;
    recent.ontoggle = () => {
      if (recent.open) this.showRecent(recent.lastElementChild);
      else recent.lastElementChild.replaceChildren();
    };
    this.mode = controls.querySelector('#history-match');
    this.mode.value = currentParams().get('history_match') || 'lexical';
    this.mode.addEventListener('change', () => {
      updateUrlParams(params => this.mode.value === 'lexical' ? params.delete('history_match') : params.set('history_match', this.mode.value));
      this.reload();
    });
    this.syncSettings();
    controls.querySelector('#history-workspace').addEventListener('change', async event => {
      this.workspace = event.target.value;
      this.recent.open = false;
      this.recent.lastElementChild.replaceChildren();
      this.selected = '';
      this.page = null;
      this.rows = []; this.nextOffset = null; this.generation++;
      this.flights.get('detail')?.abort(); this.flights.get('list')?.abort();
      this.detail.innerHTML = '';
      this.settingsScope = null; this.settingsLoading = true;
      this.updateSettingsDisabled();
      const form = this.controls.querySelector('form');
      form.elements.content.checked = false; form.elements.tools.checked = false; form.elements.retention.value = '';
      this.analysis.clear(); this.analysisGeneration++;
      updateUrlParams(params => {params.set('history_workspace', this.workspace); params.delete('history_session'); params.delete('history_ordinal'); params.delete('history_revision');});
      this.route();
      this.renderStatus();
      try {await this.refreshStatus(); await this.reload();}
      catch (error) {if (error.name !== 'AbortError') this.notice('Unable to load this workspace policy. Saving remains disabled.');}
    });
    controls.querySelector('form').addEventListener('submit', async event => {
      event.preventDefault();
      const form = event.target;
      const displayed = this.settingsScope;
      if (!displayed || displayed.workspace !== this.workspace || this.settingsLoading || this.settingsSaving) return;
      const body = {workspace:displayed.workspace, expected_epoch:displayed.epoch,
        include_content:form.elements.content.checked, include_tools:form.elements.tools.checked,
        retention_days:Number(form.elements.retention.value)};
      this.settingsSaving = true; this.updateSettingsDisabled();
      try {
        await this.api('configure', {}, {method:'POST', body});
        if (displayed.workspace !== this.workspace) return;
        await this.refreshStatus();
        await this.reload();
      } catch (error) {
        if (displayed.workspace === this.workspace) {
          try {await this.refreshStatus();} catch {this.settingsLoading = true;}
          this.notice(error.message);
        }
      } finally {this.settingsSaving = false; this.updateSettingsDisabled();}
    });
    this.list.addEventListener('click', event => {
      const match = event.target.closest('[data-history-session]');
      if (match) this.open(match.dataset.historySession, match.dataset.historyOrdinal, match.dataset.historyRevision);
      if (event.target.closest('[data-history-more]')) this.reload(true);
    });
    document.getElementById('session-navigation-list').addEventListener('click', event => {
      const button = event.target.closest('[data-history-session]');
      if (button) this.open(button.dataset.historySession);
    });
    const toggle = document.getElementById('session-navigation-toggle');
    toggle.addEventListener('click', () => {
      const open = toggle.getAttribute('aria-expanded') !== 'true';
      toggle.setAttribute('aria-expanded', String(open));
      document.getElementById('session-navigation').classList.toggle('is-open', open);
    });
    document.getElementById('session-return').addEventListener('click', () => {
      if (window.history.state?.historyOpenedFromList) window.history.back();
      else {updateUrlParams(params => {params.delete('history_session'); params.delete('history_ordinal'); params.delete('history_revision');}); this.route();}
    });
    document.getElementById('session-explore').hidden = true;
    this.detail.addEventListener('click', event => {
      const pane = event.target.closest('[data-history-pane]');
      if (pane) {this.pane = pane.dataset.historyPane; this.renderDetail(); if (this.pane !== 'conversation') this.loadAnalysis();}
      if (event.target.closest('[data-history-next]')) {
        this.pageStarts.push(this.page.messages[0]?.ordinal || 0);
        this.readMessages({offset:this.page.next_ordinal, revision:this.page.revision});
      }
      if (event.target.closest('[data-history-previous]')) this.readMessages({offset:this.pageStarts.pop() || 0, revision:this.page.revision});
      if (event.target.closest('[data-history-reload]')) {
        updateUrlParams(params => params.delete('history_revision'));
        this.readMessages({offset:this.page?.messages?.[0]?.ordinal || 0});
      }
      const parent = event.target.closest('[data-history-parent]');
      if (parent) this.open(parent.dataset.historyParent);
    });
    let searchTimer;
    this.search.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        updateUrlParams(params => {params.set('history_workspace', this.workspace); this.search.value.trim() ? params.set('q', this.search.value.trim()) : params.delete('q'); params.delete('history_session'); params.delete('history_ordinal'); params.delete('history_revision');});
        this.route();
        this.reload();
      }, 200);
    });
    document.getElementById('filter-range').value = currentParams().get('range') || 'all';
    document.getElementById('filter-range').addEventListener('change', event => {
      updateUrlParams(params => params.set('range', event.target.value)); this.reload();
    });
    document.getElementById('filter-clear').addEventListener('click', () => {
      this.search.value = '';
      this.mode.value = 'lexical';
      updateUrlParams(params => {for (const key of ['history_match','q','agents','agent','range','model','status','history_session','history_ordinal','history_revision']) params.delete(key);});
      document.getElementById('filter-range').value = 'all'; this.route(); this.reload();
    });
    document.getElementById('sb-agent-pills').addEventListener('click', event => {
      const pill = event.target.closest('[data-agent]');
      if (!pill) return;
      updateUrlParams(params => {pill.dataset.agent === 'all' ? params.delete('agents') : params.set('agents', pill.dataset.agent);});
      this.reload();
    });
    document.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && document.getElementById('tab-sessions').classList.contains('active')) {
        event.preventDefault(); this.search.focus(); this.search.select();
      }
    });
    window.addEventListener('popstate', () => {
      if ((currentParams().get('history_workspace') || this.initialWorkspace) !== this.workspace) {window.location.reload(); return;}
      this.mode.value = currentParams().get('history_match') || 'lexical';
      this.search.value = currentParams().get('q') || ''; this.route(); this.reload();
    });
    document.addEventListener('reflect-snapshot-published', () => {
      this.analysis.clear(); this.analysisGeneration++;
      if (this.page) this.page.canonical_session_id = null;
      if (this.page && this.pane !== 'conversation') this.loadAnalysis();
    });
    window.addEventListener('pagehide', () => {clearTimeout(this.timer); for (const controller of this.flights.values()) controller.abort();});
    this.renderStatus();
    this.renderList();
    this.route();
    if (this.search.value || Object.keys(this.filters()).length) this.reload();
    this.poll();
  }
  filters() {
    const params = currentParams(), result = {};
    if (params.get('agents') || params.get('agent')) result.agent = params.get('agents') || params.get('agent');
    const range = params.get('range') || 'all';
    const days = range === '24h' ? 1 : /^\d+d$/.test(range) ? Number.parseInt(range) : 0;
    if (days) result.since = new Date(Date.now() - days * 86400000).toISOString();
    return result;
  }
  async reload(more = false) {
    const generation = ++this.generation;
    const query = this.search.value.trim();
    const mode = this.mode.value || 'lexical';
    if (query && (!this.status.policy.include_content || (mode === 'substring' && [...query].length < 3))) {
      this.rows = []; this.nextOffset = null; this.matches = true;
      this.renderList();
      return;
    }
    try {
      const result = await this.api(query ? 'search' : 'sessions', {...this.filters(), ...(query ? {query, mode, limit:40} : {limit:100}), offset:more ? this.nextOffset : 0}, {slot:'list'});
      if (generation !== this.generation) return;
      const rows = result.matches || result.sessions || [];
      this.matches = Boolean(query);
      this.rows = more ? [...this.rows, ...rows] : rows;
      this.nextOffset = result.next_offset;
      this.renderList();
      const current = this.rows.find(row => row.session_id === this.selected);
      if (this.page && current && current.revision !== this.page.revision && !this.detail.querySelector('.history-reader-update')) {
        this.detail.insertAdjacentHTML('afterbegin', '<p class="history-reader-update history-meta" role="status">A newer conversation revision is available. <button class="ledger-button" type="button" data-history-reload>Reload conversation</button></p>');
      }
    } catch (error) {if (error.name !== 'AbortError') this.notice(error.message);}
  }
  title(row) { return row.title || `${formatAgentLabel(row.agent)} · ${row.native_id || row.session_id}`; }
  highlight(value) {
    const text = String(value || ''), query = this.search.value.trim();
    if (!query) return escHtml(text);
    const terms = query.split(/\s+/).filter(Boolean).slice(0, 32);
    let result = '', cursor = 0;
    for (let count = 0; cursor < text.length && count < 100; count++) {
      const candidates = terms.map(term => ({term, at:text.toLowerCase().indexOf(term.toLowerCase(), cursor)})).filter(item => item.at >= 0).sort((a,b) => a.at - b.at);
      if (!candidates.length) break;
      const {term, at} = candidates[0];
      result += escHtml(text.slice(cursor, at)) + '<mark>' + escHtml(text.slice(at, at + term.length)) + '</mark>';
      cursor = at + term.length;
    }
    return result + escHtml(text.slice(cursor));
  }
  renderList() {
    const scroll = window.scrollY;
    const empty = !this.matches ? 'No conversations in this workspace yet. History indexes available local sources automatically.'
      : !this.status.policy.include_content ? 'Metadata only. Enable redacted conversation text in History settings to search messages.'
      : this.mode.value === 'substring' && [...this.search.value.trim()].length < 3 ? 'Enter at least three characters for substring search.'
      : 'No matching messages. Try fewer words or a wider date range.';
    document.getElementById('sb-list-head').textContent = `${this.rows.length} ${this.matches ? 'matching messages' : 'sessions'}${this.nextOffset !== null ? ' · more available' : ''}`;
    this.list.innerHTML = this.rows.map(row => `<button type="button" class="history-list-row${this.matches ? ' history-search-match' : ''}" data-history-session="${escHtml(row.session_id)}" ${this.matches ? `data-history-ordinal="${row.ordinal}" data-history-revision="${escHtml(row.revision)}"` : ''}><span class="history-list-copy"><strong>${escHtml(this.title(row))}</strong><span class="history-meta">${escHtml(formatAgentLabel(row.agent))} · ${escHtml(row.updated_at || row.timestamp || (row.started_at ? 'Started ' + row.started_at : 'Time not captured'))}${this.matches ? ` · Message ${row.ordinal}` : ''}</span>${this.matches ? `<span class="history-search-preview">${this.highlight(row.content.slice(0, 700))}</span>` : ''}</span><span class="history-availability">${escHtml(row.availability || row.role || '')}</span></button>`).join('') || `<p class="history-meta">${empty}</p>`;
    if (this.nextOffset !== null) this.list.insertAdjacentHTML('beforeend', '<button class="ledger-button" type="button" data-history-more>Load more</button>');
    const unique = [...new Map(this.rows.map(row => [row.session_id, row])).values()];
    document.getElementById('session-navigation-list').innerHTML = unique.map(row => `<div class="session-navigation-row"><button class="session-navigation-item" type="button" data-history-session="${escHtml(row.session_id)}" aria-current="${this.selected === row.session_id ? 'page' : 'false'}"><span class="session-navigation-title">${escHtml(this.title(row))}</span><span class="session-navigation-meta">${escHtml(formatAgentLabel(row.agent))}</span></button></div>`).join('');
    const agents = [...new Set([...(currentParams().get('agents') || '').split(','), ...this.rows.map(row => row.agent)])].filter(Boolean);
    document.getElementById('sb-agent-pills').innerHTML = ['all', ...agents].map(agent => `<button class="sb-pill${(currentParams().get('agents') || 'all') === agent ? ' active' : ''}" type="button" data-agent="${escHtml(agent)}">${escHtml(agent === 'all' ? 'All agents' : formatAgentLabel(agent))}</button>`).join('');
    window.scrollTo({top:scroll, behavior:'instant'});
  }
  open(id, ordinal, revision) {
    const fromList = !this.listView.hidden;
    if (fromList) this.listScroll = window.scrollY;
    updateUrlParams(params => {
      params.set('tab', 'sessions'); params.set('history_workspace', this.workspace); params.set('history_session', id);
      params.delete('session'); params.delete('evidence'); params.delete('history_ordinal'); params.delete('history_revision');
      if (ordinal !== undefined) params.set('history_ordinal', ordinal);
      if (revision) params.set('history_revision', revision);
    }, fromList ? {mode:'push', state:{historyOpenedFromList:true}} : {mode:'replace'});
    document.getElementById('session-navigation').classList.remove('is-open');
    document.getElementById('session-navigation-toggle').setAttribute('aria-expanded', 'false');
    this.route();
  }
  route() {
    const params = currentParams(), id = params.get('history_session') || '';
    this.selected = id;
    this.listView.hidden = Boolean(id); this.detailView.hidden = !id;
    updateDashboardViewScope('sessions');
    if (id) {
      const anchored = params.has('history_ordinal') ? Number(params.get('history_ordinal')) : null;
      const needsWindow = anchored !== null && !this.page?.messages.some(message => message.ordinal === anchored);
      const needsRevision = params.has('history_revision') && this.page?.revision !== params.get('history_revision');
      if (this.page?.session_id !== id || needsWindow || needsRevision) {
        this.page = null; this.pane = 'conversation'; this.pageStarts = [];
        const options = {};
        if (params.has('history_ordinal')) options.around = params.get('history_ordinal');
        if (params.has('history_revision')) options.revision = params.get('history_revision');
        this.readMessages(options);
      } else this.renderDetail();
    } else {
      this.flights.get('detail')?.abort();
      if (this.listScroll !== undefined) window.scrollTo({top:this.listScroll, behavior:'instant'});
    }
    this.renderList();
  }
  async readMessages(options = {}) {
    const selected = this.selected;
    if (!this.page) this.detail.innerHTML = '<p class="history-meta">Loading conversation…</p>';
    try {
      const data = await this.api('messages', {session_id:selected, ...options}, {slot:'detail'});
      if (selected !== this.selected) return;
      this.page = data;
      this.renderDetail();
      if (options.around !== undefined) requestAnimationFrame(() => this.detail.querySelector(`[data-history-ordinal="${Number(options.around)}"]`)?.scrollIntoView({block:'center'}));
    } catch (error) {
      if (error.name === 'AbortError') return;
      const message = error.status === 409 ? 'This conversation changed. Reload to read its current revision.' : error.message;
      if (this.page) this.renderDetail();
      this.detail.insertAdjacentHTML('afterbegin', `<p class="review-warning" role="status">${escHtml(message)} <button class="ledger-button" data-history-reload type="button">Reload conversation</button></p>`);
    }
  }
  renderDetail() {
    if (!this.page) return;
    const page = this.page;
    const tabs = ['conversation','summary','execution','changes','evidence'];
    this.detail.innerHTML = `<h2 class="sb-detail-title">${escHtml(this.title(page))}</h2><p class="history-meta">${escHtml(formatAgentLabel(page.agent))} · ${escHtml(page.availability)} · Revision ${escHtml(page.revision.slice(0, 8))}</p>${page.parent_id ? `<button type="button" class="ledger-button" data-history-parent="${escHtml(page.parent_id)}">Parent session</button>` : ''}<div class="history-tabs" role="tablist" aria-label="Session details">${tabs.map(tab => `<button class="ledger-button" type="button" role="tab" aria-selected="${tab === this.pane}" data-history-pane="${tab}">${tab[0].toUpperCase() + tab.slice(1)}</button>`).join('')}</div><section id="history-conversation" ${this.pane !== 'conversation' ? 'hidden' : ''}>${!this.status.policy.include_content ? '<p class="review-warning">Conversation indexing is off for this workspace. Enable redacted content in History settings to read it.</p>' : ''}${(page.messages || []).map(message => `<article class="history-message${Number(currentParams().get('history_ordinal')) === message.ordinal && currentParams().has('history_ordinal') ? ' is-match' : ''}" data-history-ordinal="${message.ordinal}"><header><strong>${escHtml(message.role === 'tool' ? message.tool_name || 'Tool' : message.role)}</strong><span>Message ${message.ordinal}</span><time>${escHtml(message.timestamp || 'Time not captured')}</time></header><pre>${this.highlight(message.content)}</pre>${message.truncated ? '<p class="history-meta">This message was truncated to the retrieval budget.</p>' : ''}</article>`).join('') || '<p class="history-meta">No indexed messages are available in this window.</p>'}<div class="history-paging"><button type="button" class="ledger-button" data-history-previous ${this.pageStarts.length ? '' : 'disabled'}>Previous messages</button><button type="button" class="ledger-button" data-history-next ${page.next_ordinal === null ? 'disabled' : ''}>Next messages</button><span class="history-meta">${page.messages.length} messages in this page</span></div></section><section id="history-analysis" ${this.pane === 'conversation' ? 'hidden' : ''}></section>`;
    if (this.pane !== 'conversation') this.renderAnalysis();
    if (['conversation', 'summary'].includes(this.pane) && this.status.policy.include_content) {
      const earlier = document.createElement('div');
      earlier.className = 'history-earlier';
      this.detail.querySelector('.history-tabs').after(earlier);
      this.showEarlier(earlier, page);
    }
  }
  historyLink(id, revision, ordinal) {
    const params = new URLSearchParams({tab:'sessions', history_workspace:this.workspace, history_session:id});
    if (revision) params.set('history_revision', revision);
    if (ordinal !== undefined) params.set('history_ordinal', ordinal);
    return '?' + escHtml(params.toString());
  }
  async showEarlier(panel, page) {
    try {
      const result = await this.api('earlier', {session_id:page.session_id, revision:page.revision});
      if (!panel.isConnected || this.page !== page) return;
      panel.innerHTML = result.matches.map(m => {
        const link = ordinal => this.historyLink(m.session_id, m.revision, ordinal);
        const excerpt = row => escHtml(row.content)+(row.shortened?'…':'');
        const followups = m.followups.map(row => '<p><a href="'+link(row.ordinal)+'">'+
          escHtml(row.role)+'</a> · '+excerpt(row)+'</p>').join('');
        return '<article class="history-assist"><strong>Earlier work · '+escHtml(m.ticket)+'</strong>'+
          '<span class="history-meta">'+escHtml(formatAgentLabel(m.agent))+' · '+escHtml(m.reply.timestamp)+
          ' · Historical response, unverified</span><p>'+excerpt(m.reply)+'</p>'+
          (followups?'<details><summary>Check later messages for corrections</summary>'+followups+'</details>':'')+
          '<a href="'+link(m.reply.ordinal)+'">Open earlier response</a> · <a href="'+
          this.historyLink(page.session_id,page.revision,m.request_ordinal)+'">Current request</a></article>';
      }).join('');
      if (result.limited) panel.insertAdjacentHTML('beforeend','<small>Partial search. Use History search for older requests.</small>');
      if (this.pane === 'summary' && !result.matches.length) {
        const reasons = {no_ticket:'No single ticket key in the retained requests.',no_match:'No matching earlier exchange in the search window.',
          ineligible_session:'Earlier work needs a complete root conversation.'};
        panel.textContent = reasons[result.status] || 'Earlier work unavailable.';
      }
    } catch (e) {
      if (panel.isConnected && e.name !== 'AbortError') panel.textContent = 'Earlier work unavailable. Reopen the session to check.';
    }
  }
  async showRecent(panel) {
    const root = this.workspace;
    panel.textContent = 'Checking recent review tasks…';
    try {
      const data = await this.api('agents/recent');
      if (root !== this.workspace || !this.recent.open) return;
      const rows = data.items;
      const counts = [
        ['Earlier ticket match', r => r.earlier==='found'], ['Offer linked', r => r.offered],
        ['Context prepared', r => r.context_prepared], ['Reported used', r => r.disposition==='used'],
        ['Checks passed', r => r.observed_check==='passed'], ['Checks failed', r => r.observed_check==='failed']
      ];
      panel.innerHTML = (rows.length ? '<p>Latest '+rows.length+' linked review tasks · Independent benefit unverified</p>'+
        '<dl class="history-analysis-grid">'+counts.map(([label,test])=>'<div><dt>'+label+'</dt><dd>'+rows.filter(test).length+'</dd></div>').join('')+
        '</dl><p class="history-meta">Ticket matches are available history for the session. They do not establish use.</p>'+
        rows.map(r=>{
          const label=escHtml(formatAgentLabel(r.agent))+' · task '+escHtml(r.task_run_id.slice(-8));
          return '<article class="history-analysis-item">'+(r.history_id?'<a href="'+this.historyLink(r.history_id)+'">'+label+'</a>':label+' · History unavailable')+
            '<p>'+escHtml(r.disposition)+' · '+escHtml(r.gap)+'</p></article>';
        }).join('') : '<p>No linked review tasks. Check Review Agent enrollment and the selected repository.</p>')+
        '<small>'+Number(data.unlinked_tasks)+' unlinked tasks · '+Number(data.unclaimed_offers)+' pending offers'+
        (data.truncated?' · Showing the latest 20 receipts':'')+'</small>';
    } catch (e) {
      if (root===this.workspace && this.recent.open && e.name!=='AbortError') panel.textContent='Review data unavailable. Check that the report is ready.';
    }
  }
  async showBackgroundAgents(panel, sessionId) {
    panel.textContent = 'Checking task receipts…';
    try {
      const result = await this.api('agents/session', {session_id:sessionId});
      if (!panel.isConnected) return;
      panel.innerHTML = result.items.map(item => {
        const source = item.decision;
        const link = source && new URLSearchParams({tab:'sessions', history_workspace:this.workspace,
          history_session:source.session_id, history_revision:source.revision, history_ordinal:source.ordinal});
        const citation = source ? `<a href="?${escHtml(link.toString())}">${escHtml(source.target)} · message ${source.ordinal}</a><p>${escHtml(source.summary)}</p>` :
          item.context_prepared ? 'Earlier decision no longer available' : 'No reviewed decision recorded';
        const worker = item.worker ? ' · worker ' + item.worker : '';
        const label = (item.background_agent ? item.background_agent + ' agent · ' : '') + (item.agent || 'Agent') + worker + ' · task ' + item.task_run_id.slice(-8);
        const missing=(item.missing_receipts||[]).map(k=>k.replaceAll('_',' ')).join(', ');
        return `<article class="history-analysis-item"><strong>${escHtml(label)}</strong>${citation}
          <p>${item.offered?'Offer linked':'No linked offer'} · ${item.context_prepared?'Context prepared':'No context recorded'}</p>
          <p>Agent reported · ${escHtml(item.disposition)} · ${escHtml(item.reported_outcome)}</p><p>Observed check · ${escHtml(item.observed_check)}</p><p>${escHtml(item.gap)}</p><small>Missing evidence · ${escHtml(missing)}</small></article>`;
      }).join('') || 'No published Reflect task receipts for this session.';
      if (result.unclaimed_offers) panel.append(' Offers without linked context · '+Number(result.unclaimed_offers)+'. ');
      if (result.truncated) panel.append('Showing the latest 50 tasks.');
    } catch {
      panel.textContent = 'Task receipts unavailable. Reopen to retry.';
    }
  }
  renderAnalysis() {
    const target = document.getElementById('history-analysis');
    const data = this.analysis.get(`${this.selected}:${this.pane}`);
    if (!this.page.canonical_session_id) {target.textContent = 'Published analytics are not available for this session yet. Conversation history remains available.'; return;}
    if (!data) {target.textContent = 'Loading published analytics…'; return;}
    if (data.error) {target.textContent = data.error; return;}
    if (this.pane === 'summary') {
      const labels = {session_count:'Sessions', tool_call_count:'Tool calls', llm_call_count:'Model calls', input_tokens:'Input tokens', output_tokens:'Output tokens', failure_count:'Failures', estimated_cost_usd:'Estimated cost (USD)'};
      target.innerHTML = '<dl class="history-analysis-grid">' + Object.entries(labels).filter(([key]) => data[key] !== undefined && data[key] !== null).map(([key, label]) => `<div><dt>${label}</dt><dd>${escHtml(String(data[key]))}</dd></div>`).join('') + '</dl>';
      target.insertAdjacentHTML('afterbegin', '<section class="history-assist"><strong>Did Reflect help?</strong><span class="history-meta">Independent benefit unverified</span><div class="history-receipts"></div></section>');
      this.showBackgroundAgents(target.querySelector('.history-receipts'), this.page.canonical_session_id);
    } else {
      const rows = this.pane === 'execution' ? data.invocations || [] : this.pane === 'changes' ? data.items || [] : data.events || [];
      target.innerHTML = rows.map(row => `<div class="history-analysis-item"><strong>${escHtml(row.tool_name || row.operation || row.type || 'Captured evidence')}</strong><span class="history-meta">${escHtml(row.path || row.status || row.state || '')}</span>${row.content || row.input || row.result ? `<p class="history-search-preview">${escHtml(String(row.content || row.input || row.result).slice(0, 2000))}</p>` : ''}</div>`).join('') || '<p class="history-meta">No captured evidence in this section.</p>';
      if (data.truncated) target.insertAdjacentHTML('beforeend', '<p class="history-meta">Showing the first 100 captured records.</p>');
    }
  }
  async loadAnalysis() {
    if (!this.page || this.pane === 'conversation') return;
    const selected = this.selected, pane = this.pane, key = `${selected}:${pane}`, generation = this.analysisGeneration;
    if (this.analysis.has(key)) return;
    try {
      if (!this.page.canonical_session_id) {
        const link = await this.api('link', {session_id:selected}, {slot:'analytics-link'});
        if (selected !== this.selected || generation !== this.analysisGeneration || !this.page) return;
        this.page.canonical_session_id = link.canonical_session_id;
        if (!link.canonical_session_id) {this.renderAnalysis(); return;}
      }
      const response = await reportReadResponse('/api/session/' + encodeURIComponent(this.page.canonical_session_id) + '?section=' + pane, {cache:'no-store'});
      const data = await response.json();
      if (generation !== this.analysisGeneration) return;
      this.analysis.set(key, response.ok ? data.data : {error:'Published analytics are temporarily unavailable. Conversation history remains available.'});
    } catch (error) {
      if (error.name === 'AbortError' || generation !== this.analysisGeneration) return;
      this.analysis.set(key, {error:'Published analytics are temporarily unavailable. Conversation history remains available.'});
    }
    if (this.page && selected === this.selected && pane === this.pane) this.renderAnalysis();
  }
  notice(message) {
    const target = document.getElementById('session-list-status'); target.hidden = false; target.textContent = message;
  }
  renderStatus() {
    document.getElementById('history-status').textContent = this.settingsLoading ? 'History · loading workspace…' : `History · ${this.status.last_scan_at ? 'checked ' + new Date(this.status.last_scan_at).toLocaleTimeString() : 'discovering sources'}${this.status.backlog ? ' · ' + this.status.backlog + ' pending' : ''}${this.status.indexing_failures ? ' · some sources unavailable' : ''}`;
  }
  updateSettingsDisabled() {
    const disabled = this.settingsLoading || this.settingsSaving || this.settingsScope?.workspace !== this.workspace;
    this.controls?.querySelectorAll('form input, form button').forEach(input => {input.disabled = disabled;});
  }
  syncSettings() {
    const form = this.controls.querySelector('form'), policy = this.status.policy;
    form.elements.content.checked = policy.include_content;
    form.elements.tools.checked = policy.include_tools;
    form.elements.retention.value = policy.retention_days;
    this.settingsScope = {workspace:this.status.workspace, epoch:policy.epoch};
    this.settingsLoading = false;
    this.updateSettingsDisabled();
  }
  async refreshStatus() {
    const previous = this.status.policy.epoch, workspace = this.workspace;
    const status = await this.api('status');
    if (workspace !== this.workspace) return;
    this.status = status;
    if (this.settingsScope?.workspace !== workspace || this.settingsScope?.epoch !== status.policy.epoch) this.syncSettings();
    this.renderStatus();
    if (previous !== this.status.policy.epoch) {
      this.recent.open = false;
      this.recent.lastElementChild.replaceChildren();
      this.page = null;
      this.flights.get('detail')?.abort();
      this.detail.innerHTML = '';
      updateUrlParams(params => params.delete('history_revision'));
      this.route();
    }
  }
  async poll() {
    try {
      if (!document.hidden) {
        const previous = this.status;
        await this.refreshStatus();
        if (previous.workspace === this.workspace && (previous.last_sync !== this.status.last_sync
            || previous.policy.epoch !== this.status.policy.epoch || JSON.stringify(previous.sessions) !== JSON.stringify(this.status.sessions))) {
          await this.reload();
        }
      }
    } catch {this.notice('History sync status is temporarily unavailable.');}
    if (dashboardDocumentActive) this.timer = setTimeout(() => this.poll(), 5000);
  }
}
