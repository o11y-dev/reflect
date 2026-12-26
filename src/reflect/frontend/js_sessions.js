/* ════════════════════ SESSION BROWSER ════════════════════ */
function sessionListIdentity(session){
  const label = [session.native_title, session.title, session.first_prompt]
    .map(value => String(value || '').trim().replace(/\s+/g, ' '))
    .find(Boolean);
  if (label) return {title:label.slice(0, 80) + (label.length > 80 ? '…' : ''), missingPrompt:false};
  if (session.runtime_only) return {title:'Codex tool transport', missingPrompt:false};
  const project = String(session.project_root || session.repo || '').trim();
  const started = session.started_at || session.created_at;
  const title = [project || 'Untitled session', started && fmtWorkflowDate(started)].filter(Boolean).join(' · ');
  return {title, missingPrompt:true};
}

function sessionActivityLabel(session, now = new Date()){
  const timestamp = session.last_active_at || session.ended_at || session.created_at;
  const active = new Date(timestamp);
  if (active.toDateString() === now.toDateString()) {
    return 'Today, ' + active.toLocaleTimeString(undefined, {hour:'numeric', minute:'2-digit'});
  }
  return fmtWorkflowDate(timestamp);
}

function sessionTableRows(sessions, isExpanded){
  const sessionId = session => session.full_id || session.id;
  const ids = new Set(sessions.map(sessionId));
  const children = new Map();
  const roots = [];
  for (const session of sessions) {
    const parent = session.parent_session_id;
    if (parent && parent !== sessionId(session) && ids.has(parent)) {
      if (!children.has(parent)) children.set(parent, []);
      children.get(parent).push(session);
    } else {
      roots.push(session);
    }
  }

  const rows = [];
  const visited = new Set();
  function visit(session, depth, visible){
    const id = sessionId(session);
    if (visited.has(id)) return;
    visited.add(id);
    const branch = (children.get(id) || []).filter(child => !visited.has(sessionId(child)));
    const expanded = branch.length > 0 && isExpanded(id);
    if (visible) rows.push({session, depth, childCount:branch.length, expanded});
    for (const child of branch) visit(child, depth + 1, visible && expanded);
  }
  for (const root of roots) visit(root, 0, true);
  // Keep sessions reachable if older evidence contains a parent cycle.
  for (const session of sessions) visit(session, 0, true);
  return rows;
}

function renderSessionQualityBadge(session){
  const score = session.quality_score;
  if (!session.quality_available || score == null || !Number.isFinite(Number(score))) {
    return '<div class="sb-card-badge" style="color:var(--text-3)">No score</div>';
  }
  const coverage = session.quality_coverage_pct;
  const coverageLabel = coverage != null && Number.isFinite(Number(coverage))
    ? `${Number(coverage).toFixed(0)}% evidence coverage` : 'Evidence coverage unavailable';
  const label = `Heuristic ${Number(score).toFixed(0)}/100`;
  return `<div class="sb-card-badge" title="${escHtml(coverageLabel)} · task success is assessed separately" aria-label="${escHtml(label + ' · ' + coverageLabel + ' · task success is assessed separately')}">${label}</div>`;
}

class SessionConversationPlayhead {
  constructor(panel, options = {}) {
    this.panel = panel;
    this.track = panel?.querySelector('.session-timeline-track') || null;
    this.playhead = panel?.querySelector('.session-timeline-playhead') || null;
    this.scroller = options.scroller || null;
    this.onSelectionChange = options.onSelectionChange || (() => {});
    this.onRequireConversation = options.onRequireConversation || (() => {});
    this.restorePosition = options.restorePosition !== false;
    this.initialConversationIndex = Number.isInteger(options.initialConversationIndex)
      ? options.initialConversationIndex
      : null;
    this.points = this.track
      ? [...this.track.querySelectorAll('[data-timeline-event-index]')].map(element => ({
          element,
          conversationIndex: Number(element.dataset.timelineEventIndex),
          position: Number(element.dataset.timelinePosition || 0),
          label: element.dataset.timelineLabel || 'Event',
          summary: element.dataset.timelineSummary || '',
          time: element.dataset.timelineTime || 'Time unavailable',
        }))
      : [];
    this.rows = this.scroller
      ? [...this.scroller.querySelectorAll('[data-conversation-event-index]')]
      : [];
    this.rowByIndex = new Map(this.rows.map(row => [Number(row.dataset.conversationEventIndex), row]));
    this.pointByConversationIndex = new Map(this.points.map((point, index) => [point.conversationIndex, index]));
    this.abortController = new AbortController();
    this.selectedPointIndex = 0;
    this.dragging = false;
    this.scrollFrame = 0;
    this.programmaticScrollUntil = 0;
    this.reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches || false;
  }

  mount() {
    if (!this.panel || !this.track || !this.playhead || !this.points.length) return false;
    const signal = this.abortController.signal;
    this.track.addEventListener('pointerdown', event => this.startDrag(event), {signal});
    this.track.addEventListener('pointermove', event => this.moveDrag(event), {signal});
    this.track.addEventListener('pointerup', event => this.finishDrag(event), {signal});
    this.track.addEventListener('pointercancel', event => this.finishDrag(event), {signal});
    this.playhead.addEventListener('keydown', event => this.handleKeydown(event), {signal});
    this.points.forEach((point, index) => {
      point.element.addEventListener('click', event => {
        if (event.detail !== 0) return;
        this.selectPoint(index, {scroll: true, behavior: 'smooth'});
        this.openConversationIfNeeded();
      }, {signal});
    });
    if (this.scroller && this.rows.length) {
      // Observe visibility once instead of measuring every event on each scroll frame.
      if (typeof IntersectionObserver !== 'undefined') {
        this.visibleRows = new Set();
        this.observer = new IntersectionObserver(entries => {
          if (signal.aborted) return;
          for (const entry of entries) {
            if (entry.isIntersecting) this.visibleRows.add(entry.target);
            else this.visibleRows.delete(entry.target);
          }
        });
        for (const row of this.rows) this.observer.observe(row);
      }
      this.scroller.addEventListener('scroll', () => this.scheduleConversationSync(), {passive: true, signal});
      window.addEventListener('scroll', () => this.scheduleConversationSync(), {passive: true, signal});
    }
    const initialPoint = this.initialConversationIndex === null
      ? 0
      : (this.pointByConversationIndex.get(this.initialConversationIndex) ?? 0);
    this.selectPoint(initialPoint, {scroll: false});
    if (this.restorePosition && this.initialConversationIndex !== null && this.rows.length) {
      this.initialFrame = requestAnimationFrame(() => this.selectPoint(initialPoint, {scroll: true, behavior: 'auto'}));
    }
    return true;
  }

  destroy() {
    this.abortController.abort();
    this.observer?.disconnect();
    if (this.initialFrame) cancelAnimationFrame(this.initialFrame);
    if (this.scrollFrame) cancelAnimationFrame(this.scrollFrame);
  }

  pointIndexAt(clientX) {
    const bounds = this.track.getBoundingClientRect();
    const percent = bounds.width > 0
      ? Math.max(0, Math.min(100, ((clientX - bounds.left) / bounds.width) * 100))
      : 0;
    let nearest = 0;
    let distance = Number.POSITIVE_INFINITY;
    this.points.forEach((point, index) => {
      const nextDistance = Math.abs(point.position - percent);
      if (nextDistance < distance) {
        distance = nextDistance;
        nearest = index;
      }
    });
    return nearest;
  }

  startDrag(event) {
    if (event.button !== 0) return;
    event.preventDefault();
    this.dragging = true;
    this.panel.classList.add('is-scrubbing');
    this.track.setPointerCapture?.(event.pointerId);
    const eventButton = event.target.closest?.('[data-timeline-event-index]');
    const directIndex = eventButton
      ? this.points.findIndex(point => point.element === eventButton)
      : -1;
    this.selectPoint(directIndex >= 0 ? directIndex : this.pointIndexAt(event.clientX), {scroll: true, behavior: 'auto'});
  }

  moveDrag(event) {
    if (!this.dragging) return;
    event.preventDefault();
    this.selectPoint(this.pointIndexAt(event.clientX), {scroll: true, behavior: 'auto'});
  }

  finishDrag(event) {
    if (!this.dragging) return;
    this.dragging = false;
    this.panel.classList.remove('is-scrubbing');
    if (this.track.hasPointerCapture?.(event.pointerId)) this.track.releasePointerCapture(event.pointerId);
    this.selectPoint(this.selectedPointIndex, {scroll: true, behavior: 'smooth'});
    this.openConversationIfNeeded();
  }

  handleKeydown(event) {
    const key = event.key;
    let next = this.selectedPointIndex;
    if (key === 'ArrowLeft' || key === 'ArrowUp') next -= 1;
    else if (key === 'ArrowRight' || key === 'ArrowDown') next += 1;
    else if (key === 'PageUp') next -= 5;
    else if (key === 'PageDown') next += 5;
    else if (key === 'Home') next = 0;
    else if (key === 'End') next = this.points.length - 1;
    else return;
    event.preventDefault();
    this.selectPoint(Math.max(0, Math.min(this.points.length - 1, next)), {scroll: true, behavior: 'smooth'});
    this.openConversationIfNeeded();
  }

  openConversationIfNeeded() {
    if (this.rows.length) return;
    const point = this.points[this.selectedPointIndex];
    if (point) this.onRequireConversation(point.conversationIndex);
  }

  selectPoint(index, options = {}) {
    const point = this.points[index];
    if (!point) return;
    // Explicit navigation wins over a pending tab restoration.
    if (options.scroll && this.initialFrame) {
      cancelAnimationFrame(this.initialFrame);
      this.initialFrame = null;
    }
    const previous = this.points[this.selectedPointIndex];
    previous?.element.classList.remove('is-active');
    this.rowByIndex.get(previous?.conversationIndex)?.classList.remove('is-playhead-active');
    point.element.classList.add('is-active');
    this.rowByIndex.get(point.conversationIndex)?.classList.add('is-playhead-active');
    this.selectedPointIndex = index;
    this.playhead.style.setProperty('--playhead-left', `${point.position}%`);
    this.playhead.dataset.edge = point.position < 12 ? 'left' : (point.position > 88 ? 'right' : 'center');
    this.playhead.setAttribute('aria-valuenow', String(index + 1));
    this.playhead.setAttribute('aria-valuetext', `${point.time} · ${point.label}${point.summary ? ` · ${point.summary}` : ''}`);
    this.playhead.querySelector('.session-playhead-time').textContent = point.time;
    this.playhead.querySelector('.session-playhead-label').textContent = point.label;
    const summary = this.playhead.querySelector('.session-playhead-summary');
    summary.textContent = point.summary;
    summary.hidden = !point.summary;
    this.onSelectionChange(point.conversationIndex);
    if (options.scroll) this.scrollToConversationEvent(point.conversationIndex, options.behavior || 'auto');
  }

  usesPageScrolling() {
    return window.matchMedia?.('(max-width:720px)').matches || false;
  }

  scrollToConversationEvent(conversationIndex, behavior) {
    if (!this.scroller) return;
    const row = this.rowByIndex.get(conversationIndex);
    if (!row) return;
    const group = row.closest('details');
    if (group && !group.open) group.open = true;
    const finalBehavior = this.reducedMotion ? 'auto' : behavior;
    this.programmaticScrollUntil = performance.now() + (finalBehavior === 'smooth' ? 520 : 100);
    if (this.usesPageScrolling()) {
      row.scrollIntoView({block:'center', behavior:finalBehavior});
      return;
    }
    const scrollerBounds = this.scroller.getBoundingClientRect();
    const rowBounds = row.getBoundingClientRect();
    const targetTop = this.scroller.scrollTop
      + rowBounds.top
      - scrollerBounds.top
      - Math.max(0, (this.scroller.clientHeight - rowBounds.height) / 2);
    this.scroller.scrollTo({top: Math.max(0, targetTop), behavior: finalBehavior});
  }

  scheduleConversationSync() {
    if (this.dragging || performance.now() < this.programmaticScrollUntil || this.scrollFrame) return;
    this.scrollFrame = requestAnimationFrame(() => {
      this.scrollFrame = 0;
      this.syncFromConversation();
    });
  }

  syncFromConversation() {
    if (!this.scroller || !this.rows.length) return;
    const scrollerBounds = this.usesPageScrolling()
      ? {top:0, bottom:window.innerHeight, height:window.innerHeight}
      : this.scroller.getBoundingClientRect();
    const center = scrollerBounds.top + scrollerBounds.height / 2;
    let nearestPoint = null;
    let nearestDistance = Number.POSITIVE_INFINITY;
    (this.visibleRows || this.rows).forEach(row => {
      const conversationIndex = Number(row.dataset.conversationEventIndex);
      const pointIndex = this.pointByConversationIndex.get(conversationIndex);
      if (pointIndex === undefined) return;
      const bounds = row.getBoundingClientRect();
      if (!bounds.height || bounds.bottom < scrollerBounds.top || bounds.top > scrollerBounds.bottom) return;
      const distance = Math.abs((bounds.top + bounds.height / 2) - center);
      if (distance < nearestDistance) {
        nearestDistance = distance;
        nearestPoint = pointIndex;
      }
    });
    if (nearestPoint !== null && nearestPoint !== this.selectedPointIndex) {
      this.selectPoint(nearestPoint, {scroll: false});
    }
  }
}

(function initSessionBrowser(){
  if (D.history_mode) {
    const browser = new HistoryBrowser(D.history_status, D.history_sessions);
    browser.mount();
    return;
  }
  const sessions = D.sessions || (D.sessions = []);
  const params = currentParams();
  const initialSessionId = params.get('session');
  const sessionIndex = id => sessions.findIndex(item => item.full_id === id || item.id === id);
  if (['stale','recorded'].includes(D.publication?.state)) {
    D._navigationFromCache = true;
    D._navigationRefreshPending = true;
  }
  D._navigationCompletedAt = D.snapshot_completed_at || D._navigationCompletedAt || '';
  D._navigationLoadedAt = D._navigationLoadedAt || new Date().toISOString();
  function navigationSnapshotLabel(){
    if (D._unpublishedNavigation) return 'published navigation not loaded';
    return D._navigationCompletedAt
      ? `report completed ${new Date(D._navigationCompletedAt).toLocaleString()}`
      : `report loaded ${new Date(D._navigationLoadedAt).toLocaleString()}`;
  }
  let selectedIdx = null;
  let focusedSessionId = '';
  let sessionListScroll = null;
  const expandedSessionGroups = new Map();
  const listView = document.getElementById('session-table-view');
  const detailView = document.getElementById('session-detail-view');
  const listEl = document.getElementById('sb-list');
  const returnButton = document.getElementById('session-return');
  let activeConversationPlayhead = null;

  function conversationSearchText(event){
    return [
      event?.preview,
      event?.tool_name,
      event?.server,
      event?.model,
      event?.type,
      event?.subagent_type,
    ].filter(Boolean).join('\n');
  }

  function conversationMatchIndexes(conversation, query){
    const needle = String(query || '').trim().toLocaleLowerCase();
    if (!needle) return [];
    const matches = [];
    (conversation || []).forEach((event, index) => {
      if (conversationSearchText(event).toLocaleLowerCase().includes(needle)) matches.push(index);
    });
    return matches;
  }

  function highlightConversationText(value, query){
    const text = String(value || '');
    const needle = String(query || '').trim();
    if (!text || !needle) return escHtml(text);
    const lowerText = text.toLocaleLowerCase();
    const lowerNeedle = needle.toLocaleLowerCase();
    let cursor = 0;
    let output = '';
    let matches = 0;
    while (cursor < text.length && matches < 100) {
      const index = lowerText.indexOf(lowerNeedle, cursor);
      if (index < 0) break;
      output += escHtml(text.slice(cursor, index));
      output += `<mark class="conversation-mark">${escHtml(text.slice(index, index + needle.length))}</mark>`;
      cursor = index + needle.length;
      matches += 1;
    }
    return output + escHtml(text.slice(cursor));
  }

  function selectConversationEvent(session, conversationIndex, behavior = 'smooth'){
    if (!Number.isInteger(conversationIndex) || conversationIndex < 0) return;
    session._playheadEventIndex = conversationIndex;
    const playhead = activeConversationPlayhead;
    if (playhead?.rowByIndex.has(conversationIndex) && playhead.pointByConversationIndex.has(conversationIndex)) {
      playhead.selectPoint(playhead.pointByConversationIndex.get(conversationIndex), {scroll:true, behavior});
      const count = document.querySelector('#sb-detail .conversation-search-count');
      const matches = conversationMatchIndexes(session.conversation, session._conversationQuery);
      const match = matches.indexOf(conversationIndex);
      if (count && match >= 0) count.textContent = `${match + 1} / ${matches.length}`;
      return;
    }
    session._detailTab = 'conversation';
    renderSessionDetail(session);
    requestAnimationFrame(() => {
      if (sessions[selectedIdx] !== session) return;
      const pointIndex = activeConversationPlayhead?.pointByConversationIndex?.get(conversationIndex);
      if (pointIndex !== undefined) {
        activeConversationPlayhead.selectPoint(pointIndex, {scroll:true, behavior});
      }
    });
  }

  function renderConversationReaderToolbar(session, conversation){
    const query = String(session._conversationQuery || '');
    const matches = conversationMatchIndexes(conversation, query);
    const mode = session._conversationMode === 'full' ? 'full' : 'focused';
    const activeCursor = matches.indexOf(session._playheadEventIndex);
    const storedCursor = Number(session._conversationMatchCursor || 0);
    const cursor = activeCursor >= 0
      ? activeCursor
      : (matches.length ? Math.max(0, Math.min(matches.length - 1, storedCursor)) : 0);
    session._conversationMatchCursor = cursor;
    const resultLabel = query
      ? (activeCursor >= 0 ? `${activeCursor + 1} / ${matches.length}` : `${matches.length} ${matches.length === 1 ? 'match' : 'matches'}`)
      : 'Find';
    const hasFailures = conversation.some(event => event.type === 'tool_result' && event.success === false);
    return `<div class="conversation-reader-toolbar" role="region" aria-label="Conversation controls">
      <div class="conversation-mode-switch" role="group" aria-label="Conversation detail">
        <button type="button" class="conversation-mode-button${mode === 'focused' ? ' is-active' : ''}" data-conversation-mode="focused" aria-pressed="${mode === 'focused'}">Readable</button>
        <button type="button" class="conversation-mode-button${mode === 'full' ? ' is-active' : ''}" data-conversation-mode="full" aria-pressed="${mode === 'full'}">Full activity</button>
      </div>
      <div class="conversation-search-wrap">
        <input class="conversation-search" type="search" value="${escHtml(query)}" placeholder="${mode === 'focused' && session._readerPage ? 'Search these messages…' : 'Search prompts, responses, tools…'}" aria-label="Search this conversation" aria-keyshortcuts="Meta+f Control+f /" autocomplete="off" spellcheck="false">
        <span class="conversation-search-count" aria-live="polite">${resultLabel}</span>
        <button type="button" class="conversation-nav-button" data-conversation-search-nav="previous" aria-label="Previous conversation match" ${matches.length ? '' : 'disabled'}>↑</button>
        <button type="button" class="conversation-nav-button" data-conversation-search-nav="next" aria-label="Next conversation match" ${matches.length ? '' : 'disabled'}>↓</button>
        ${query ? '<button type="button" class="conversation-nav-button" data-conversation-search-clear aria-label="Clear conversation search">Clear</button>' : ''}
      </div>
      ${hasFailures ? '<button type="button" class="conversation-nav-button" data-conversation-failure>Next failure</button>' : ''}
    </div>`;
  }
  const defaultRange = initialSessionId || !D.sql_backed ? 'all' : (D.range || '7d');
  const readFilters = values => ({
    q:(values.get('q') || '').trim(),
    agents:new Set((values.get('agents') || values.get('agent') || '').split(',').filter(Boolean)),
    model:values.get('model') || 'all',
    project:values.get('project') || 'all',
    status:values.get('status') || 'all',
    range:values.get('range') || defaultRange,
    sort:values.get('sort') || 'recent',
  });
  const filterState = readFilters(params);

  document.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLocaleLowerCase() === 'k'
      && !document.getElementById('dashboard-scope').hidden && !document.querySelector('dialog[open]')) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
      return;
    }
    const session = selectedIdx === null ? null : sessions[selectedIdx];
    if (detailView.hidden || !document.getElementById('tab-sessions').classList.contains('active') || !session || (session._detailTab || 'conversation') !== 'conversation') return;
    const target = event.target;
    const isEditable = target instanceof HTMLInputElement
      || target instanceof HTMLTextAreaElement
      || target?.isContentEditable;
    const findShortcut = (event.metaKey || event.ctrlKey) && event.key.toLocaleLowerCase() === 'f';
    const slashShortcut = event.key === '/' && !isEditable && !event.metaKey && !event.ctrlKey && !event.altKey;
    if (!findShortcut && !slashShortcut) return;
    event.preventDefault();
    document.querySelector('#sb-detail .conversation-search')?.focus({preventScroll:true});
  });

  // Detect which agents exist
  const agentTab = sqlTab('agents');
  const agentSet = new Set([
    ...filterState.agents,
    ...(agentTab.agent_comparison || []).map(a => a.name).filter(Boolean),
    ...Object.keys(agentTab.agents || {}),
  ]);
  const pillContainer = document.getElementById('sb-agent-pills');
  const listHead = document.getElementById('sb-list-head');
  if (isLocalDashboard() && reportSupportsServerFiltering() && !isStaticDemo()) {
    const historyLink = document.createElement('a');
    historyLink.href = '?tab=sessions&history_workspace=';
    historyLink.textContent = 'Browse workspace History';
    historyLink.className = 'ledger-button';
    listHead.after(historyLink);
  }
  const chipsEl = document.getElementById('filter-chips');
  const clearBtn = document.getElementById('filter-clear');
  const searchInput = document.getElementById('sb-search');
  const modelSelect = document.getElementById('filter-model');
  const projectSelect = document.getElementById('filter-project');
  const statusSelect = document.getElementById('filter-status');
  const rangeSelect = document.getElementById('filter-range');
  const sortSelect = document.getElementById('filter-sort');
  let reloadTimer = null;
  const knownAgents = new Set();
  const knownModels = new Set();
  const knownProjects = new Map();
  function addSessionFilters(rows, agents = [], models = [], projects = D.projects || []){
    for (const project of projects) {
      let option = knownProjects.get(project.id);
      if (!option) {
        option = document.createElement('option');
        option.value = project.id;
        knownProjects.set(project.id,option);
        projectSelect.appendChild(option);
      }
      option.textContent = project.root_path;
      option.title = project.root_path;
    }
    if (filterState.project !== 'all' && filterState.project !== 'unassigned' && !knownProjects.has(filterState.project)) {
      const option = document.createElement('option');
      option.value = filterState.project;
      option.textContent = 'Project unavailable';
      knownProjects.set(filterState.project,option);
      projectSelect.appendChild(option);
    }
    const availableModels = new Set([...models, ...rows.map(row => row.primary_model).filter(Boolean)]);
    const availableAgents = new Set([...agents, ...rows.map(row => row.agent).filter(Boolean)]);
    for (const model of [...availableModels].sort()) {
      if (knownModels.has(model)) continue;
      knownModels.add(model);
      const opt = document.createElement('option');
      opt.value = model;
      opt.textContent = model;
      modelSelect.appendChild(opt);
    }
    for (const agent of [...availableAgents].sort()) {
      if (knownAgents.has(agent)) continue;
      knownAgents.add(agent);
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = 'sb-pill';
      pill.dataset.agent = agent;
      pill.innerHTML = `<span class="sb-agent-icon">${agentIconSvg(agent)}</span><span>${escHtml(formatAgentLabel(agent))}</span>`;
      pillContainer.appendChild(pill);
    }
  }
  addSessionFilters(sessions, agentSet, [
    ...(filterState.model === 'all' ? [] : [filterState.model]),
    ...Object.keys(sqlTab('models').models_by_count || {}),
  ]);

  function sessionTimeMs(session){
    const value = Date.parse(session.last_active_at || session.ended_at || session.created_at || '');
    return Number.isFinite(value) ? value : 0;
  }

  function persistFilters(){
    dashboardSelectedSessionId = '';
    updateUrlParams(urlParams => {
      if (filterState.q) urlParams.set('q', filterState.q);
      else urlParams.delete('q');
      urlParams.delete('agent');
      if (filterState.agents.size) urlParams.set('agents', [...filterState.agents].join(','));
      else urlParams.delete('agents');
      if (filterState.model !== 'all') urlParams.set('model', filterState.model);
      else urlParams.delete('model');
      if (filterState.project && filterState.project !== 'all') urlParams.set('project', filterState.project);
      else urlParams.delete('project');
      if (filterState.status !== 'all') urlParams.set('status', filterState.status);
      else urlParams.delete('status');
      urlParams.set('range', filterState.range);
      if (filterState.sort !== 'recent') urlParams.set('sort', filterState.sort);
      else urlParams.delete('sort');
      urlParams.delete('session');
      urlParams.delete('evidence');
    });
    const activeTab = document.querySelector('.tab[aria-selected=true]')?.dataset.tab;
    if (activeTab === 'explore') publishExploreMatchingCount();
    if (activeTab) updateDashboardViewScope(activeTab);
    if (activeTab === 'sessions' && !detailView.hidden) syncSessionRoute({refreshNavigation:false});
    updateAgentPills();
    renderFilterChips();
  }

  function navigationUrl(){
    const url = new URL(reportUrlWithCurrentFilters());
    url.searchParams.set('tab', 'sessions');
    url.searchParams.delete('view');
    url.searchParams.delete('session');
    url.searchParams.set('range', filterState.range);
    url.searchParams.sort();
    return url.toString();
  }

  function snapshotDates({measurements, first_event_ts, last_event_ts}){
    return {measurements, first_event_ts, last_event_ts};
  }
  let publishedDates = snapshotDates(D);
  let publishedNavigationUrl = D._unfilteredNavigation || D._unpublishedNavigation || initialSessionId ? '' : navigationUrl();
  let publishedSessionTotal = D.session_list_total;
  function publishExploreMatchingCount(){
    const exact = publishedNavigationUrl === navigationUrl() && !D._unpublishedNavigation;
    exploreMatchingSessionCount = exact && publishedSessionTotal != null ? Number(publishedSessionTotal) : null;
    if (document.getElementById('report-shell').dataset.view === 'explore') updateExploreScope();
  }

  let sessionNavigationFlight = null;
  let navigationState = '';
  function presentNavigationStatus(state, message = ''){
    navigationState = state;
    const busy = state === 'loading';
    listView.setAttribute('aria-busy', String(busy));
    for (const status of [document.getElementById('session-list-status'), document.getElementById('session-navigation-status')].filter(Boolean)) {
      status.hidden = !state;
      status.textContent = message;
      if (state === 'error') {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'ledger-button';
        retry.textContent = 'Retry';
        retry.addEventListener('click', refreshSessionNavigation);
        status.append(' ', retry);
      }
    }
  }

  async function refreshSessionNavigation(){
    if (!reportSupportsServerFiltering()) return;
    const url = navigationUrl();
    const revision = D._sessionScopeRevision || 0;
    if (sessionNavigationFlight?.url === url && sessionNavigationFlight.revision === revision) return;
    sessionNavigationFlight?.controller.abort();
    const controller = new AbortController();
    const request = {url, revision, controller};
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]);
    sessionNavigationFlight = request;
    const current = () => dashboardDocumentActive && sessionNavigationFlight === request
      && revision === (D._sessionScopeRevision || 0) && url === navigationUrl();
    D._navigationRefreshPending = false;
    const background = publishedNavigationUrl === url && !D._unpublishedNavigation;
    if (!background) presentNavigationStatus('loading', 'Loading matching sessions…');
    listEl.hidden = !background && !D._unfilteredNavigation;
    try {
      const response = await reportReadResponse(url, {headers:{Accept:'application/json'}, cache:'no-store', signal});
      if (!current()) return;
      const unavailable = response.status === 503 ? await response.json() : null;
      if (unavailable?.state === 'preparing' || unavailable?.state === 'busy') {
        if (!current()) return;
        D._navigationRefreshPending = true;
        if (!background) presentNavigationStatus('loading', 'The session list is preparing. It will update automatically.');
        return;
      }
      if (!response.ok) throw new Error('Could not load matching sessions.');
      const payload = await response.json();
      if (!current()) return;
      addSessionFilters(payload.sessions || [], [], [], payload.projects || []);
      D.projects = payload.projects || D.projects || [];
      const selected = selectedIdx === null ? null : sessions[selectedIdx];
      const missingSummary = selected?._navigationOnly;
      const retained = new Map(sessions.map(item => [item.full_id || item.id, item]));
      const detailKeys = ['conversation','telemetry','tool_inventory','measurements','git_activity',
        'pricing_coverage','cost_scope','total_cost_usd','insights','assessments','derived_state','usage_state'];
      const next = (payload.sessions || []).map(item => {
        const existing = retained.get(item.full_id || item.id);
        if (!existing) return item;
        const summary = {...item};
        if (existing._activityLoaded || existing._fullLoaded || existing._loadingDetail || existing.conversation?.length) {
          for (const key of detailKeys) delete summary[key];
        }
        delete existing._navigationOnly;
        delete existing.navigation_context;
        return Object.assign(existing, summary);
      });
      if (selected && !next.some(item => (item.full_id || item.id) === (selected.full_id || selected.id))) {
        selected._navigationOnly = true;
        next.push(selected);
      }
      const pending = ['stale','recorded'].includes(payload.publication?.state);
      sessions.splice(0, sessions.length, ...next);
      const index = selected ? sessionIndex(selected.full_id || selected.id) : -1;
      selectedIdx = index >= 0 ? index : null;
      publishedNavigationUrl = url;
      publishedDates = snapshotDates(payload);
      publishedSessionTotal = payload.session_list_total;
      Object.assign(D, {
        session_list_total:payload.session_list_total,
        _unpublishedNavigation:false, _unfilteredNavigation:false,
        _navigationFromCache:pending, _navigationRefreshPending:pending,
        _navigationCompletedAt:payload.snapshot_completed_at || '',
        _navigationLoadedAt:background && pending && D._navigationFromCache && D._navigationLoadedAt
          ? D._navigationLoadedAt : new Date().toISOString(),
      });
      listEl.hidden = false;
      // The session count already includes the cached snapshot timestamp.
      if (navigationState) presentNavigationStatus('');
      if (document.getElementById('tab-sessions').classList.contains('active')) updateDashboardHeaderRange(publishedDates);
      renderSessionList();
      if (missingSummary && !selected._navigationOnly && selected._activityLoaded) renderLoadedSession(index);
    } catch (error) {
      if (current()) presentNavigationStatus('error', error.name === 'TimeoutError'
        ? 'The session list took too long to load.' : error.message || 'Could not load matching sessions.');
    } finally {
      if (sessionNavigationFlight === request) sessionNavigationFlight = null;
    }
  }

  function scheduleDashboardReload(){
    if (!reportSupportsServerFiltering()) return false;
    if (reloadTimer) window.clearTimeout(reloadTimer);
    D._sessionScopeRevision = (D._sessionScopeRevision || 0) + 1;
    presentNavigationStatus('loading', 'Loading matching sessions…');
    if (publishedNavigationUrl !== navigationUrl()) {
      listEl.hidden = true;
      updateDashboardHeaderRange({});
    }
    if (currentParams().get('tab') === 'explore' && activeExploreView === 'graph'
      && exploreViewScopes.get('graph')?.scope !== exploreViewUrl('graph').url.toString()) {
      setExploreViewState('graph', 'loading');
    }
    reloadTimer = window.setTimeout(() => {
      refreshSessionNavigation();
      if (document.querySelector('.tab[data-tab="explore"][aria-selected="true"]')) hydrateExploreView(activeExploreView).catch(() => {});
    }, 120);
    return true;
  }

  document.addEventListener('reflect-status-polled', () => {
    if (dashboardDocumentActive && D._navigationRefreshPending) refreshSessionNavigation();
  });

  function updateAgentPills(){
    pillContainer.querySelectorAll('.sb-pill').forEach(p => {
      const isActive = p.dataset.agent === 'all'
        ? filterState.agents.size === 0
        : filterState.agents.has(p.dataset.agent);
      p.classList.toggle('active', isActive);
      p.setAttribute('aria-pressed', isActive ? 'true' : 'false');
    });
  }

  function syncSessionRoute({restoreFocus = false, refreshNavigation = true} = {}){
    const route = currentParams();
    const onSessions = document.getElementById('tab-sessions').classList.contains('active');
    const id = route.get('session') || '';
    if (id) focusedSessionId = id;
    dashboardSelectedSessionId = id;
    const filters = readFilters(route);
    Object.assign(filterState, filters);
    addSessionFilters([], filters.agents, filters.model && filters.model !== 'all' ? [filters.model] : []);
    searchInput.value = filters.q;
    modelSelect.value = filters.model;
    projectSelect.value = filters.project;
    statusSelect.value = filters.status;
    rangeSelect.value = filters.range;
    sortSelect.value = filters.sort;
    if (!onSessions) {
      renderFilterChips();
      updateAgentPills();
      if (route.get('tab') === 'explore') {
        publishExploreMatchingCount();
        if (activeExploreView !== 'context' && !id && reportSupportsServerFiltering()
          && publishedNavigationUrl !== navigationUrl()) refreshSessionNavigation();
      }
      return;
    }
    const wasOpen = !detailView.hidden;
    let index = id ? sessionIndex(id) : -1;
    if (id && index < 0) {
      index = sessions.push({id, full_id:id, _navigationOnly:true}) - 1;
    }
    selectedIdx = index >= 0 ? index : null;
    listView.hidden = document.getElementById('session-compare').hidden = Boolean(id);
    detailView.hidden = !id;
    renderSessionList();
    renderSessionDetail(selectedIdx === null ? null : sessions[selectedIdx]);
    if (!id) updateDashboardHeaderRange(!reportSupportsServerFiltering() || publishedNavigationUrl === navigationUrl() ? publishedDates : {});
    if (refreshNavigation && reportSupportsServerFiltering()) {
      if (publishedNavigationUrl !== navigationUrl()) refreshSessionNavigation();
      else if (navigationState && !D._navigationRefreshPending) {
        listEl.hidden = false;
        presentNavigationStatus('');
      }
    }
    if (!id && (wasOpen || restoreFocus)) {
      const opener = [...listEl.querySelectorAll('[data-session-id]')].find(button => button.dataset.sessionId === focusedSessionId);
      (opener || document.getElementById('session-table-heading')).focus({preventScroll:true});
      if (sessionListScroll) {
        window.scrollTo({top:sessionListScroll.page, behavior:'instant'});
        listEl.querySelector('.analysis-table-scroll')?.scrollTo({left:sessionListScroll.table, behavior:'instant'});
      }
    }
  }

  listEl.addEventListener('click', event => {
    const toggle = event.target.closest('[data-session-branch]');
    if (toggle?.dataset.sessionBranch) {
      expandedSessionGroups.set(toggle.dataset.sessionBranch, toggle.getAttribute('aria-expanded') !== 'true');
      renderSessionTable(filteredSessions());
      return;
    }
    const button = event.target.closest('[data-session-id]');
    if (!button) return;
    openSession(button.dataset.sessionId);
  });

  function openSession(id){
    const fromList = !listView.hidden;
    focusedSessionId = id;
    if (fromList) sessionListScroll = {page:window.scrollY, table:listEl.querySelector('.analysis-table-scroll')?.scrollLeft || 0};
    updateUrlParams(values => {
      values.set('tab', 'sessions');
      values.set('range', filterState.range);
      values.set('session', focusedSessionId);
      values.delete('evidence');
    }, fromList ? {mode:'push', state:{sessionOpenedFromList:true}} : {mode:'replace'});
    updateDashboardViewScope('sessions');
    syncSessionRoute();
    detailView.scrollIntoView({block:'start', behavior:'instant'});
    if (fromList) returnButton.focus({preventScroll:true});
    else if (window.matchMedia('(max-width:1100px)').matches) document.querySelector('.session-navigation-toggle')?.focus({preventScroll:true});
    else document.querySelector('#session-navigation-list [aria-current="page"]')?.focus({preventScroll:true});
  }


  document.getElementById('session-explore').hidden = isStaticDemo() || !D.sql_backed;
  document.getElementById('session-explore').addEventListener('click', () => activateTab('explore', {view:'usage', focusButton:true}));

  returnButton.addEventListener('click', () => {
    if (window.history.state?.sessionOpenedFromList) {
      window.history.back();
      return;
    }
    updateUrlParams(values => {
      values.delete('session');
      values.delete('evidence');
    });
    updateDashboardViewScope('sessions');
    syncSessionRoute({restoreFocus:true});
  });

  // Pill click
  pillContainer.addEventListener('click', e => {
    const pill = e.target.closest('.sb-pill');
    if (!pill) return;
    const agent = pill.dataset.agent;
    if (agent === 'all') filterState.agents.clear();
    else if (filterState.agents.has(agent)) filterState.agents.delete(agent);
    else filterState.agents.add(agent);
    persistFilters();
    if (scheduleDashboardReload()) return;
    renderSessionList();
  });

  // Search
  searchInput.value = filterState.q;
  searchInput.addEventListener('input', () => {
    filterState.q = searchInput.value.trim();
    persistFilters();
    if (scheduleDashboardReload()) return;
    renderSessionList();
  });
  modelSelect.value = knownModels.has(filterState.model) ? filterState.model : 'all';
  projectSelect.value = filterState.project;
  statusSelect.value = filterState.status;
  if (![...rangeSelect.options].some(option => option.value === filterState.range)) {
    const option = document.createElement('option');
    option.value = filterState.range;
    option.textContent = `Last ${parseInt(filterState.range, 10)} days`;
    rangeSelect.appendChild(option);
  }
  rangeSelect.value = filterState.range;
  sortSelect.value = filterState.sort;
  modelSelect.addEventListener('change', () => { filterState.model = modelSelect.value; persistFilters(); if (scheduleDashboardReload()) return; renderSessionList(); });
  projectSelect.addEventListener('change', () => { filterState.project = projectSelect.value; persistFilters(); if (scheduleDashboardReload()) return; renderSessionList(); });
  statusSelect.addEventListener('change', () => { filterState.status = statusSelect.value; persistFilters(); if (scheduleDashboardReload()) return; renderSessionList(); });
  rangeSelect.addEventListener('change', () => { filterState.range = rangeSelect.value; persistFilters(); if (scheduleDashboardReload()) return; renderSessionList(); });
  sortSelect.addEventListener('change', () => { filterState.sort = sortSelect.value; persistFilters(); if (scheduleDashboardReload()) return; renderSessionList(); });
  clearBtn.addEventListener('click', () => {
    filterState.q = '';
    filterState.agents.clear();
    filterState.model = 'all';
    filterState.project = 'all';
    filterState.status = 'all';
    filterState.range = D.sql_backed ? '7d' : 'all';
    filterState.sort = 'recent';
    searchInput.value = '';
    modelSelect.value = 'all';
    projectSelect.value = 'all';
    statusSelect.value = 'all';
    rangeSelect.value = filterState.range;
    sortSelect.value = 'recent';
    persistFilters();
    if (scheduleDashboardReload()) return;
    renderSessionList();
  });
  function removeFilterChip(kind, value){
    if (kind === 'q') filterState.q = '';
    if (kind === 'agent') filterState.agents.delete(value);
    if (kind === 'model') filterState.model = 'all';
    if (kind === 'project') filterState.project = 'all';
    if (kind === 'status') filterState.status = 'all';
    if (kind === 'range') filterState.range = 'all';
    if (kind === 'sort') filterState.sort = 'recent';
    searchInput.value = filterState.q;
    modelSelect.value = filterState.model;
    projectSelect.value = filterState.project;
    statusSelect.value = filterState.status;
    rangeSelect.value = filterState.range;
    sortSelect.value = filterState.sort;
    persistFilters();
    if (scheduleDashboardReload()) return;
    renderSessionList();
  }

  function renderFilterChips(){
    const chips = [];
    if (filterState.q) chips.push({kind:'q', value:'', label:`Search: ${filterState.q}`});
    [...filterState.agents].forEach(agent => chips.push({kind:'agent', value:agent, label:`Agent: ${agent}`}));
    if (filterState.model !== 'all') chips.push({kind:'model', value:'', label:`Model: ${filterState.model}`});
    if (filterState.project && filterState.project !== 'all') chips.push({kind:'project', value:'', label:`Project: ${filterState.project === 'unassigned' ? 'Unassigned' : knownProjects.get(filterState.project)?.textContent || 'Unavailable'}`});
    if (filterState.status !== 'all') chips.push({kind:'status', value:'', label:`Status: ${statusSelect.options[statusSelect.selectedIndex]?.textContent || filterState.status}`});
    if (filterState.range !== 'all') chips.push({kind:'range', value:'', label:`Range: ${rangeSelect.options[rangeSelect.selectedIndex]?.textContent || filterState.range}`});
    if (!document.getElementById('session-sort-field').hidden && filterState.sort !== 'recent') chips.push({kind:'sort', value:'', label:`Sort: ${sortSelect.options[sortSelect.selectedIndex]?.textContent || filterState.sort}`});
    const counter = document.getElementById('scope-filter-count');
    const extra = document.getElementById('report-shell').dataset.view === 'explore'
      ? chips.filter(chip => chip.kind !== 'range' && chip.kind !== 'agent').length : chips.length;
    counter.hidden = !extra;
    counter.textContent = extra ? String(extra) : '';
    counter.setAttribute('aria-label', `${extra} active filter${extra === 1 ? '' : 's'}`);
    chipsEl.innerHTML = chips.map(chip => `
      <span class="filter-chip">${escHtml(chip.label)}<button type="button" data-kind="${chip.kind}" data-value="${escHtml(chip.value)}" aria-label="Remove ${escHtml(chip.label)}">×</button></span>
    `).join('');
    chipsEl.querySelectorAll('button').forEach(btn => {
      btn.addEventListener('click', () => removeFilterChip(btn.dataset.kind, btn.dataset.value || ''));
    });
  }

  const sessionNavigation = document.getElementById('session-navigation');
  const searchShortcut = document.querySelector('.session-search-field kbd');
  if (searchShortcut && /Mac|iPhone|iPad/.test(navigator.platform)) searchShortcut.textContent = '⌘ K';
  const navigationToggle = document.getElementById('session-navigation-toggle');
  navigationToggle.addEventListener('click', () => {
    const open = navigationToggle.getAttribute('aria-expanded') !== 'true';
    sessionNavigation.classList.toggle('is-open', open);
    navigationToggle.setAttribute('aria-expanded', String(open));
  });
  document.getElementById('session-navigation-list').addEventListener('click', event => {
    const branch = event.target.closest('[data-session-branch]');
    if (branch) {
      expandedSessionGroups.set(branch.dataset.sessionBranch, branch.getAttribute('aria-expanded') !== 'true');
      renderSessionList();
      return;
    }
    const session = event.target.closest('[data-session-nav-id]');
    if (!session) return;
    sessionNavigation.classList.remove('is-open');
    navigationToggle.setAttribute('aria-expanded', 'false');
    openSession(session.dataset.sessionNavId);
  });


  function filteredSessions(){
    const serverFiltered = D.sql_backed && reportSupportsServerFiltering() && !D._unfilteredNavigation;
    const searchText = filterState.q.toLowerCase();
    const reportNow = Math.max(...sessions.map(sessionTimeMs).filter(Boolean), reportClockNow());
    const rangeMs = filterState.range === '24h' ? 24 * 60 * 60 * 1000
      : filterState.range === '7d' ? 7 * 24 * 60 * 60 * 1000
      : filterState.range === '30d' ? 30 * 24 * 60 * 60 * 1000
      : 0;
    const filtered = sessions.map((s,i) => ({...s, _idx:i})).filter(s => {
      if (s._navigationOnly) return false;
      if (serverFiltered) return true;
      if (filterState.agents.size && !filterState.agents.has(s.agent || '')) return false;
      if (filterState.model !== 'all' && (s.primary_model || '') !== filterState.model) return false;
      if (filterState.project && filterState.project !== 'all' && (s.project_id || 'unassigned') !== filterState.project) return false;
      if (filterState.status === 'completed' && !s.is_completed) return false;
      if (filterState.status === 'active' && s.is_completed) return false;
      if (filterState.status === 'recovered' && !(Number(s.recovered_failures || 0) > 0)) return false;
      if (filterState.status === 'failing' && !(Number(s.failure_count || 0) > 0)) return false;
      if (rangeMs > 0) {
        const createdMs = sessionTimeMs(s);
        if (!createdMs || (reportNow - createdMs) > rangeMs) return false;
      }
      if (searchText) {
        const haystack = [
          s.native_title || '',
          s.title || '',
          s.first_prompt || '',
          s.id || '',
          s.full_id || '',
          s.primary_model || '',
          s.agent || '',
        ].join(' ').toLowerCase();
        if (!haystack.includes(searchText)) return false;
      }
      return true;
    });
    const sorters = {
      recent: (a,b) => sessionTimeMs(b) - sessionTimeMs(a),
      quality: (a,b) => Number(b.quality_score || 0) - Number(a.quality_score || 0),
      tokens: (a,b) => (Number(b.input_tokens || 0) + Number(b.output_tokens || 0)) - (Number(a.input_tokens || 0) + Number(a.output_tokens || 0)),
      cost: (a,b) => Number(b.total_cost_usd || b.total_cost || 0) - Number(a.total_cost_usd || a.total_cost || 0),
      duration: (a,b) => Number(b.duration_ms || 0) - Number(a.duration_ms || 0),
      events: (a,b) => Number(b.event_count || 0) - Number(a.event_count || 0),
    };
    filtered.sort(sorters[filterState.sort] || sorters.recent);
    return filtered;
  }

  function renderSessionList(){
    const filtered = filteredSessions();
    filteredDashboardSessions = filtered.filter(s => !s.navigation_context).map(s => sessions[s._idx]);
    const matchingCount = filteredDashboardSessions.length;
    updateAgentPills();
    renderFilterChips();
    const hasFilters = Boolean(filterState.q || filterState.agents.size || filterState.model !== 'all' || (filterState.project && filterState.project !== 'all') || filterState.status !== 'all' || filterState.range !== 'all' || filterState.sort !== 'recent');
    const totalSessions = Number(publishedSessionTotal ?? matchingCount);
    listHead.textContent = D._unpublishedNavigation
      ? 'Session list is preparing'
      : D._navigationFromCache
      ? `${fmt(matchingCount)} cached session${matchingCount === 1 ? '' : 's'} · ${navigationSnapshotLabel()}`
      : matchingCount < totalSessions && reportSupportsServerFiltering()
      ? `Showing ${fmt(matchingCount)} of ${fmt(totalSessions)} sessions`
      : `${fmt(matchingCount)} session${matchingCount === 1 ? '' : 's'} in view`;
    publishExploreMatchingCount();
    document.dispatchEvent(new CustomEvent('dashboard-filters-changed', {
      detail: { sessions: filteredDashboardSessions.slice(), hasFilters, selectedSessionId: dashboardSelectedSessionId, filters: {...filterState, agents:[...filterState.agents]} }
    }));
    if (!listView.hidden) renderSessionTable(filtered, hasFilters);
    if (!detailView.hidden) renderSessionNavigation(filtered);
  }

  let previousNavigationMarkup;
  function renderSessionNavigation(filtered){
    const list = document.getElementById('session-navigation-list');
    if (!list) return;
    const activeId = document.activeElement?.dataset?.sessionNavId;
    const count = document.getElementById('session-navigation-count');
    if (count.textContent !== listHead.textContent) count.textContent = listHead.textContent;
    const byId = new Map(filtered.map(session => [session.full_id || session.id, session]));
    const ancestors = new Set();
    let parent = byId.get(dashboardSelectedSessionId)?.parent_session_id;
    while (parent && !ancestors.has(parent)) {
      ancestors.add(parent);
      parent = byId.get(parent)?.parent_session_id;
    }
    const rows = sessionTableRows(filtered, id => expandedSessionGroups.get(id) ?? ancestors.has(id));
    const navigationName = session => [sessionListIdentity(session).title, formatAgentLabel(session.agent), session.repo, sessionActivityLabel(session)].filter(Boolean).join(', ');
    const nameCounts = new Map();
    for (const {session} of rows) {
      const name = navigationName(session);
      nameCounts.set(name, (nameCounts.get(name) || 0) + 1);
    }
    const markup = rows.filter(row => !row.session.runtime_only).map(({session, depth, childCount, expanded}) => {
      const id = session.full_id || session.id;
      const title = sessionListIdentity(session).title;
      const name = navigationName(session);
      const accessibleName = nameCounts.get(name) > 1 ? `${name}, Session ${id}` : name;
      const context = session.conversation_availability==='telemetry_only' ? 'Telemetry only' : session.navigation_context ? 'Parent shown for context' : session.parent_session_id ? 'Child session' : '';
      return `<div class="session-navigation-row" style="--session-depth:${Math.min(depth, 6)}">
        <button type="button" class="session-navigation-item" data-session-nav-id="${escHtml(id)}" aria-label="${escHtml(accessibleName)}"${id === dashboardSelectedSessionId ? ' aria-current="page"' : ''}>
          <span class="session-navigation-title">${escHtml(title)}</span>
          <span class="session-navigation-meta"><span>${escHtml(formatAgentLabel(session.agent))}</span><time>${escHtml(sessionActivityLabel(session))}</time></span>
          ${session.project_root || session.repo ? `<span class="session-navigation-project">${escHtml(session.project_root || session.repo)}</span>` : ''}
          ${context ? `<span class="session-navigation-project">${escHtml(context)}</span>` : ''}
        </button>
        ${childCount ? `<button type="button" class="session-branch-toggle" data-session-branch="${escHtml(id)}" aria-expanded="${expanded}" aria-label="${expanded ? 'Hide' : 'Show'} ${childCount} child sessions for ${escHtml(title)}">${childCount} child session${childCount === 1 ? '' : 's'}</button>` : ''}
      </div>`;
    }).join('') || (D._unpublishedNavigation ? '' : '<p class="session-ledger-empty">No matching conversations are loaded.</p>');
    if (markup === previousNavigationMarkup) return;
    list.innerHTML = markup;
    previousNavigationMarkup = markup;
    if (activeId) [...list.querySelectorAll('[data-session-nav-id]')]
      .find(item => item.dataset.sessionNavId === activeId)?.focus({preventScroll:true});
  }

  function renderSessionTable(filtered, hasFilters){
    const scrollLeft = listEl.querySelector('.analysis-table-scroll')?.scrollLeft || 0;
    const active = document.activeElement.closest('#sb-list [data-session-id], #sb-list [data-session-branch]');
    const rows = sessionTableRows(filtered, id => expandedSessionGroups.get(id) ?? Boolean(filterState.q));
    const transportOpen = listEl.querySelector('.session-transport')?.open ?? Boolean(filterState.q);
    const transportRows = rows.filter(row => row.session.runtime_only && !row.depth && !row.childCount);
    const transport = new Set(transportRows);
    const table = entries => analysisTable(
      ['Session', 'Agent', 'Last active', 'Events', 'Tokens', 'Cost', 'Quality'],
      entries.map(({session, depth, childCount, expanded}) => {
        const id = session.full_id || session.id;
        const title = sessionListIdentity(session);
        const highlighted = id === focusedSessionId;
        const estimated = getEstimatedSessionTokens(session);
        const tokens = sessionTokenTotal(session, estimated);
        const cost = sessionCostPresentation(session, estimated);
        const unit = String(session.pricing_unit || sqlTab('usage').pricing_unit || 'usd').toUpperCase();
        const costLabel = cost.status === 'estimated' ? `${fmtCost(cost.cost)} ${unit}` : cost.label;
        const context = [session.navigation_context ? 'Parent shown for context' : session.parent_session_id ? 'Child session' : '',
          session.primary_model === 'codex-auto-review' ? 'Codex auto-review' : '',
          ({native:'Native source',partial:'Partial conversation',telemetry_only:'Telemetry only'})[session.conversation_availability] || '',
          title.missingPrompt ? 'No saved name or captured prompt' : ''].filter(Boolean).join(' · ');
        const branchLabel = `${fmt(childCount)} child session${childCount === 1 ? '' : 's'}`;
        const branch = childCount ? `<button type="button" class="session-branch-toggle" data-session-branch="${escHtml(id)}"
          aria-expanded="${expanded}" aria-label="${expanded ? 'Hide' : 'Show'} ${branchLabel} for ${escHtml(title.title)}">${branchLabel}</button>` : '';
        return `<tr class="analysis-summary${highlighted ? ' session-row-current' : ''}">
          <th scope="row"><div class="session-row-identity${depth ? ' session-row-child' : ''}" style="--session-depth:${Math.min(depth, 6)}">
            <button type="button" class="analysis-toggle" data-session-id="${escHtml(id)}"${highlighted ? ' aria-current="true"' : ''}>${escHtml(title.title)}</button>
            ${context ? `<small class="analysis-subline">${escHtml(context)}</small>` : ''}${branch}</div></th>
          <td>${escHtml(formatAgentLabel(session.agent))}</td><td title="Started ${escHtml(fmtWorkflowDate(session.created_at))}">${escHtml(sessionActivityLabel(session))}</td>
          <td>${fmt(session.event_count || 0)}</td><td>${tokens > 0 ? `${estimated ? '~' : ''}${fmtTokenShort(tokens)}` : '—'}</td>
          <td title="${escHtml(cost.reason || '')}">${escHtml(costLabel)}</td><td>${renderSessionQualityBadge(session)}</td>
        </tr>`;
      }).join('')
    );
    const telemetry = rows.filter(row=>!transport.has(row) && !row.depth && !row.childCount && row.session.conversation_availability==='telemetry_only');
    const conversations = rows.filter(row => !transport.has(row) && !telemetry.includes(row));
    const telemetryGroup = telemetry.length ? `<details class="session-telemetry"${filterState.q || listEl.querySelector('.session-telemetry')?.open ? ' open' : ''}><summary>Telemetry only (${fmt(telemetry.length)})</summary>${table(telemetry)}</details>` : '';
    const transportGroup = transportRows.length
      ? `<details class="session-transport advanced-review"${transportOpen ? ' open' : ''}><summary>Tool transport traces (${fmt(transportRows.length)})</summary>${table(transportRows)}</details>` : '';
    listEl.innerHTML = filtered.length ? (conversations.length ? table(conversations) : '') + telemetryGroup + transportGroup
      : `<p class="session-ledger-empty">${D._unpublishedNavigation ? 'Session navigation is updating.' : hasFilters ? 'No sessions match this scope. Adjust the filters to broaden it.' : 'No sessions have been captured yet.'}</p>`;
    const scroller = listEl.querySelector('.analysis-table-scroll');
    if (scroller) scroller.scrollLeft = scrollLeft;
    if (active) {
      const attribute = active.dataset.sessionBranch ? 'sessionBranch' : 'sessionId';
      [...listEl.querySelectorAll('[data-session-id], [data-session-branch]')]
        .find(button => button.dataset[attribute] === active.dataset[attribute])?.focus({preventScroll:true});
    }
  }

  document.getElementById('sb-detail')?.addEventListener('toggle', onInvocationToggle, true);

  function renderSessionDetail(session, {keepPosition = false} = {}){
    const detailEl = document.getElementById('sb-detail');
    activeConversationPlayhead?.destroy();
    activeConversationPlayhead = null;
    if (!session) {
      detailEl.innerHTML = '<div class="sb-empty"><div class="sb-empty-icon" aria-hidden="true">&#9776;</div><div>Select a session to view its conversation timeline</div></div>';
      return;
    }

    if (session._detailNotFound) {
      detailEl.innerHTML = '<p class="session-ledger-empty" role="status">Session not found in captured telemetry.</p>';
      return;
    }

    const agentColor = colorForAgent(session.agent);
    const agentName = formatAgentLabel(session.agent);
    const estimatedTokens = getEstimatedSessionTokens(session);
    const inTok = session.token_provenance === 'unavailable' ? null : (estimatedTokens?.input ?? session.input_tokens ?? null);
    const outTok = session.token_provenance === 'unavailable' ? null : (estimatedTokens?.output ?? session.output_tokens ?? null);
    const cacheTok = session.cache_read_tokens || 0;
    const detailCostPresentation = sessionCostPresentation(session, estimatedTokens);
    const sessionCost = detailCostPresentation.cost;
    const sessionUnit = String(session.pricing_unit || sqlTab('usage').pricing_unit || 'usd').toUpperCase();
    const tokenMeta = estimatedTokens
      ? 'Backend estimate from captured Cursor transcript text.'
      : (session.token_note || '');
    const tokenNote = estimatedTokens
      ? 'Token counts are estimated from captured Cursor transcript text; billed context and exact usage are unavailable.'
      : (session.token_note || '');
    const linkedEvidenceId = currentParams().get('evidence') || '';
    if (linkedEvidenceId && linkedEvidenceId !== session._linkedEvidenceId) {
      session._linkedEvidenceId = linkedEvidenceId;
      session._detailTab = 'evidence';
    }
    const activeDetailTab = session._detailTab || 'conversation';

    let headerHtml = `<div class="sb-detail-header">
      <div class="sb-detail-header-row">
        <h3 class="sb-detail-title" title="${escHtml(sessionListIdentity(session).title)}">${escHtml(sessionListIdentity(session).title)}</h3>
        <div class="sb-detail-agent-badge" style="background:${agentColor}">${escHtml(agentName)}</div>
        ${session.primary_model ? `<div class="sb-detail-model">${escHtml(session.primary_model)}</div>` : ''}
      </div>
      <div class="session-header-metadata"><div class="sb-detail-sid" translate="no">${escHtml(session.full_id || session.id)}</div>
      ${session._navigationOnly || (session.usage_state || session.derived_state) === 'preparing' ? '' : `<div class="sb-detail-stats">
        <span>Duration: <strong>${fmtDur(session.duration_ms)}</strong></span>
        <span>Events: <strong>${fmt(session.event_count || 0)}</strong></span>
        <span title="${tokenMeta}">In: <strong>${inTok == null ? 'Unavailable' : `${estimatedTokens ? '~' : ''}${fmtTokenShort(inTok)}`}</strong></span>
        <span title="${tokenMeta}">Out: <strong>${outTok == null ? 'Unavailable' : `${estimatedTokens ? '~' : ''}${fmtTokenShort(outTok)}`}</strong></span>
        ${cacheTok > 0 ? `<span>Cache: <strong>${fmtTokenShort(cacheTok)}</strong></span>` : ''}
        ${detailCostPresentation.status === 'estimated'
          ? `<span title="Cost basis: ${escHtml(session.pricing_source || sqlTab('usage').pricing_source || 'unknown')}">Cost: <strong>${fmtCost(sessionCost)} ${escHtml(sessionUnit)}</strong></span>`
          : `<span title="${escHtml(detailCostPresentation.reason)}">Cost: <strong>${escHtml(detailCostPresentation.label)}</strong></span>`}
        ${session.failure_count > 0 ? `<span style="color:var(--red)">Failures: <strong>${session.failure_count}</strong></span>` : ''}
      </div>`}
      ${D._navigationFromCache && !session._navigationOnly ? `<p class="inbox-copy">Summary from ${escHtml(navigationSnapshotLabel())}.</p>` : ''}
      ${session._retainedUsage ? `<p class="inbox-copy" role="status">Showing observed usage from ${escHtml(new Date(session._usageLoadedAt).toLocaleString())}. Updated usage is pending.</p>` : ''}
      </div>
      ${session._navigationOnly && session._activityLoaded ? '<p class="inbox-copy">Session summary unavailable in the current list. Showing captured activity.</p>' : ''}
      ${session.derived_state === 'preparing' ? '<p class="inbox-copy" role="status">Captured activity available; analysis is refreshing. <button type="button" class="ledger-button" data-session-retry>Retry analysis</button></p>' : ''}
      ${session.derived_state === 'historical_pending' ? `<p class="inbox-copy" role="status">${escHtml(session.analysis_pending_reason || 'Historical analysis is pending. Run reflect refresh --session with this session ID.')}</p>` : ''}
      ${activeDetailTab === 'summary' ? `<div class="feedback-row" aria-label="Record session outcome">
        <span class="feedback-label">Outcome</span>
        <button type="button" class="ledger-button" data-session-feedback="good">Good</button>
        <button type="button" class="ledger-button" data-session-feedback="bad">Bad</button>
        <button type="button" class="ledger-button" data-session-feedback="no-change-correct">No change was correct</button>
        <button type="button" class="ledger-button" data-session-feedback="corrected">Corrected</button>
        <span class="inbox-copy" data-feedback-status></span>
      </div>` : ''}
      ${tokenNote ? `<div class="sb-detail-model" style="margin-top:8px">${escHtml(tokenNote)}</div>` : ''}
    </div>`;

    if (activeDetailTab === 'summary' && session._evidenceConversation) headerHtml += renderObservedMeasurements(session);
    if (session._detailLoadError) {
      headerHtml += `<div class="inbox-copy" role="status">${escHtml(session._detailLoadError)} <button type="button" class="ledger-button" data-session-retry>Retry details</button></div>`;
    }
    const readable = wantsReader(session);
    const page = readable && session._readerPage;
    const needsDetail = readable ? !page : !session._evidenceConversation;
    if (page) session.conversation = page.events;
    else if (session._evidenceConversation) session.conversation = session._evidenceConversation;
    const conversation = needsDetail && session.full_id ? [] : (session.conversation || []);
    const sessionStartTs = conversation.length > 0 ? conversationObservedTime(conversation[0]) : null;

    const loadBtnHtml = ''; // sessions auto-load on selection — see auto-load below

    const isActivityType = t => ['tool_call','tool_result','mcp_call','mcp_result'].includes(t);

    const detailTabsHtml = `<div class="sb-detail-tabs">
      <button type="button" class="sb-detail-tab${activeDetailTab === 'conversation' ? ' active' : ''}" data-tab="conversation" aria-pressed="${activeDetailTab === 'conversation'}">Conversation</button>
      <button type="button" class="sb-detail-tab${activeDetailTab === 'summary' ? ' active' : ''}" data-tab="summary" aria-pressed="${activeDetailTab === 'summary'}">Summary</button>
      <button type="button" class="sb-detail-tab${activeDetailTab === 'execution' ? ' active' : ''}" data-tab="execution">Execution</button>
      <button type="button" class="sb-detail-tab${activeDetailTab === 'changes' ? ' active' : ''}" data-tab="changes">Changes</button>
      <button type="button" class="sb-detail-tab${activeDetailTab === 'evidence' ? ' active' : ''}" data-tab="evidence">Evidence</button>
    </div>`;
    const waitingForActivity = session.full_id && needsDetail && !session._detailLoadError;
    const sessionTimelineHtml = renderSessionTimelinePanel(session, conversation);
    const bodyHtml = waitingForActivity
      ? (activeDetailTab === 'summary' && !session._navigationOnly
        ? renderQualityPanel(session) + '<p role="status" class="inbox-copy">Loading observed measurements and execution assessments…</p>'
        : '<div class="chat-loading" role="status"><div class="chat-loading-dot"></div>Loading session activity…</div>')
      : activeDetailTab === 'evidence'
      ? renderFocusedSessionEvidence(session) + renderTelemetryCockpit(session)
      : activeDetailTab === 'summary'
        ? renderQualityPanel(session)
        : activeDetailTab === 'execution'
          ? renderSessionToolsPanel(session)
          : activeDetailTab === 'changes'
            ? renderSessionChangesPanel(session)
            : renderConversationCasefile(session, conversation,
              renderConversationThread(session, conversation, sessionStartTs, isActivityType));

    detailEl.innerHTML = headerHtml
      + sessionTimelineHtml
      + detailTabsHtml
      + `<div class="sb-detail-body">${bodyHtml}</div>`;

    detailEl.querySelectorAll('[data-session-retry]').forEach(button => button.addEventListener('click', event => {
      tryLoadFullDetail(session.full_id || session.id, event.currentTarget);
    }));

    detailEl.querySelectorAll('.sb-detail-tab').forEach(tab => {
      tab.addEventListener('click', () => {
        if (activeDetailTab === tab.dataset.tab) return;
        session._detailTab = tab.dataset.tab || 'summary';
        renderSessionDetail(session);
        detailEl.querySelector('.sb-detail-tab.active')?.focus({preventScroll:true});
      });
    });

    detailEl.querySelectorAll('[data-session-feedback]').forEach(button => {
      button.addEventListener('click', () => submitSessionFeedback(
        session.full_id || session.id,
        button.dataset.sessionFeedback || '',
        button,
      ));
    });

    detailEl.querySelectorAll('[data-reader-offset]').forEach(button => {
      button.addEventListener('click', () => {
        if (session._loadingDetail) return;
        session._readerOffset = Number(button.dataset.readerOffset);
        delete session._playheadEventIndex;
        session._conversationMatchCursor = 0;
        tryLoadFullDetail(session.full_id || session.id, button);
      });
    });

    detailEl.querySelectorAll('[data-conversation-mode]').forEach(button => {
      button.addEventListener('click', () => {
        delete session._playheadEventIndex;
        session._conversationMode = button.dataset.conversationMode === 'full' ? 'full' : 'focused';
        renderSessionDetail(session);
      });
    });

    const conversationSearch = detailEl.querySelector('.conversation-search');
    if (conversationSearch) {
      let searchTimer;
      conversationSearch.addEventListener('input', event => {
        window.clearTimeout(searchTimer);
        session._conversationQuery = conversationSearch.value;
        session._conversationMatchCursor = 0;
        if (event.isComposing) return;
        searchTimer = window.setTimeout(() => {
          if (conversationSearch.isConnected && sessions[selectedIdx] === session) renderLoadedSession(selectedIdx);
        }, 180);
      });
      conversationSearch.addEventListener('keydown', event => {
        if (event.isComposing) return;
        if (event.key === 'Escape' && session._conversationQuery) {
          event.preventDefault();
          session._conversationQuery = '';
          session._conversationMatchCursor = 0;
          renderLoadedSession(selectedIdx);
          return;
        }
        if (event.key !== 'Enter') return;
        event.preventDefault();
        const matches = conversationMatchIndexes(conversation, session._conversationQuery);
        if (!matches.length) return;
        const direction = event.shiftKey ? -1 : 1;
        const active = matches.indexOf(session._playheadEventIndex);
        const current = active >= 0 ? active : (direction > 0 ? -1 : 0);
        session._conversationMatchCursor = (current + direction + matches.length) % matches.length;
        selectConversationEvent(session, matches[session._conversationMatchCursor]);
      });
    }

    detailEl.querySelectorAll('[data-conversation-search-nav]').forEach(button => {
      button.addEventListener('click', () => {
        const matches = conversationMatchIndexes(conversation, session._conversationQuery);
        if (!matches.length) return;
        const direction = button.dataset.conversationSearchNav === 'previous' ? -1 : 1;
        const active = matches.indexOf(session._playheadEventIndex);
        const current = active >= 0 ? active : (direction > 0 ? -1 : 0);
        session._conversationMatchCursor = (current + direction + matches.length) % matches.length;
        selectConversationEvent(session, matches[session._conversationMatchCursor]);
      });
    });

    detailEl.querySelector('[data-conversation-search-clear]')?.addEventListener('click', () => {
      session._conversationQuery = '';
      session._conversationMatchCursor = 0;
      renderSessionDetail(session);
      requestAnimationFrame(() => detailEl.querySelector('.conversation-search')?.focus({preventScroll:true}));
    });

    detailEl.querySelector('[data-conversation-failure]')?.addEventListener('click', () => {
      const failures = conversation
        .map((event, index) => ({event, index}))
        .filter(item => item.event.type === 'tool_result' && item.event.success === false)
        .map(item => item.index);
      if (!failures.length) return;
      const current = Number.isInteger(session._playheadEventIndex) ? session._playheadEventIndex : -1;
      selectConversationEvent(session, failures.find(index => index > current) ?? failures[0]);
    });

    detailEl.querySelectorAll('[data-copy-conversation]').forEach(button => {
      button.addEventListener('click', async event => {
        event.stopPropagation();
        const index = Number(button.dataset.copyConversation);
        const text = String(conversation[index]?.preview || '');
        if (!text) return;
        try {
          await navigator.clipboard.writeText(text);
          button.textContent = 'Copied';
          window.setTimeout(() => { button.textContent = 'Copy'; }, 1200);
        } catch (_) {
          button.textContent = 'Unavailable';
        }
      });
    });

    // Expand/collapse previews
    detailEl.querySelectorAll('.ev-preview.expandable').forEach(el => {
      el.addEventListener('click', () => {
        if (!(session._expandedConversationEvents instanceof Set)) {
          session._expandedConversationEvents = new Set();
        }
        const index = Number(el.dataset.eidx);
        const expanded = !session._expandedConversationEvents.has(index);
        if (expanded) session._expandedConversationEvents.add(index);
        else session._expandedConversationEvents.delete(index);
        const fullText = String(conversation[index]?.preview || '');
        el.innerHTML = highlightConversationText(
          fullText.slice(0, expanded ? 20000 : 280),
          session._conversationQuery,
        );
        el.classList.toggle('expanded', expanded);
        el.setAttribute('aria-expanded', String(expanded));
        const hint = el.nextElementSibling;
        if (hint?.classList.contains('ev-preview-hint')) {
          hint.textContent = expanded ? 'Tap to collapse' : 'Tap to expand';
        }
      });
    });

    const toggleSpanKey = (spanKey) => {
      if (!(session._collapsedSpanIds instanceof Set)) session._collapsedSpanIds = new Set();
      if (!spanKey) return;
      if (session._collapsedSpanIds.has(spanKey)) session._collapsedSpanIds.delete(spanKey);
      else session._collapsedSpanIds.add(spanKey);
      renderSessionDetail(session);
    };

    detailEl.querySelectorAll('.telemetry-span-toggle').forEach(el => {
      el.addEventListener('click', evt => {
        evt.stopPropagation();
        toggleSpanKey(el.dataset.spanToggle || '');
      });
    });

    detailEl.querySelectorAll('.telemetry-span-stack[data-span-toggle]').forEach(el => {
      el.addEventListener('click', evt => {
        if (evt.target.closest('.telemetry-span-toggle')) return;
        toggleSpanKey(el.dataset.spanToggle || '');
      });
    });

    detailEl.querySelectorAll('.telemetry-trace-action').forEach(el => {
      el.addEventListener('click', () => {
        if (!(session._collapsedSpanIds instanceof Set)) session._collapsedSpanIds = new Set();
        const action = el.dataset.telemetryAction || '';
        const spans = (session.telemetry?.spans || []).slice(0, 120);
        const treeRows = buildTelemetryTreeRows(spans, session, null, 0);
        const keys = treeRows.filter(row => row.hasChildren).map(row => row.key);
        if (action === 'collapse-all') session._collapsedSpanIds = new Set(keys);
        if (action === 'expand-all') session._collapsedSpanIds = new Set();
        renderSessionDetail(session);
      });
    });

    const timelinePanel = detailEl.querySelector('.session-timeline-panel');
    if (timelinePanel?.querySelector('.session-timeline-playhead')) {
      activeConversationPlayhead = new SessionConversationPlayhead(timelinePanel, {
        scroller: detailEl.querySelector('.sb-detail-body'),
        restorePosition: !keepPosition,
        initialConversationIndex: Number.isInteger(session._playheadEventIndex)
          ? session._playheadEventIndex
          : null,
        onSelectionChange: conversationIndex => {
          session._playheadEventIndex = conversationIndex;
        },
        onRequireConversation: conversationIndex => {
          session._playheadEventIndex = conversationIndex;
          if (activeDetailTab === 'conversation') return;
          session._conversationMode = 'full';
          session._detailTab = 'conversation';
          renderSessionDetail(session);
          requestAnimationFrame(() => activeConversationPlayhead?.playhead?.focus({preventScroll: true}));
        },
      });
      activeConversationPlayhead.mount();
    }

    if (session.full_id && needsDetail && !session._loadingDetail && !session._detailLoadError) {
      tryLoadFullDetail(session.full_id || session.id, null);
    }
  }

  function getEventNodeColor(ev){
    if (ev.type === 'prompt') return EVENT_COLORS.prompt;
    if (ev.type === 'response') return EVENT_COLORS.response;
    if (ev.type === 'tool_call') return EVENT_COLORS.tool_call;
    if (ev.type === 'tool_result') return ev.success === true ? EVENT_COLORS.tool_result_ok : ev.success === false ? EVENT_COLORS.tool_result_fail : EVENT_COLORS.tool_call;
    if (ev.type === 'subagent_start' || ev.type === 'subagent_stop') return EVENT_COLORS.subagent_start;
    if (ev.type === 'mcp_call' || ev.type === 'mcp_result') return EVENT_COLORS.mcp_call;
    return EVENT_COLORS.session_start;
  }

  function getEventMeta(ev){
    if (ev.type === 'response') {
      const parts = [];
      if (ev.model) parts.push(ev.model);
      if (ev.input_tokens) parts.push(fmtTokenShort(ev.input_tokens) + ' in');
      if (ev.output_tokens) parts.push(fmtTokenShort(ev.output_tokens) + ' out');
      return parts.join(' · ');
    }
    if (ev.type === 'mcp_call' || ev.type === 'mcp_result') {
      return ev.server || '';
    }
    return '';
  }

  function conversationObservedTime(ev){
    if (ev.time_provenance && ev.time_provenance !== 'observed') return null;
    return parseEventTs(ev.ts ?? ev.timestamp ?? ev.time);
  }

  function conversationTimeLabel(ev, sessionStartTs){
    const timestamp = conversationObservedTime(ev);
    if (timestamp == null) return '<abbr title="Time unavailable">—</abbr>';
    if (sessionStartTs > 0) return fmtRelTime(timestamp - sessionStartTs);
    const date = new Date(timestamp);
    return `<abbr title="Captured time: ${date.toISOString()}">${date.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',hour12:false})}</abbr>`;
  }

  function renderConversationMessage(session, ev, index, sessionStartTs, turnIndex){
    const relTime = conversationTimeLabel(ev, sessionStartTs);
    const nodeColor = getEventNodeColor(ev);
    const eventKind = `${ev.type || 'event'}${ev.type === 'tool_result' && ev.success === false ? ' fail' : ''}`;
    if (!(session._expandedConversationEvents instanceof Set)) {
      session._expandedConversationEvents = new Set();
    }
    const isExpanded = session._expandedConversationEvents.has(index);
    const previewLimit = isExpanded ? 20000 : 280;
    const rawPreview = ev.preview ? ev.preview.slice(0, previewLimit) : '';
    const query = String(session._conversationQuery || '').trim();
    const preview = rawPreview ? highlightConversationText(rawPreview, query) : '';
    const isLong = ev.preview && ev.preview.length > 280;
    const rail = `<div class="ev-rail"><span class="ev-ts">${relTime}</span><span class="ev-dot" aria-hidden="true"></span></div>`;
    const isUser = ev.type === 'prompt';
    const who = isUser ? 'User' : (ev.model ? ev.model.replace(/^claude-/,'').replace(/-\d{8}$/,'') : 'Agent');
    const meta = getEventMeta(ev);
    const matches = query && conversationSearchText(ev).toLocaleLowerCase().includes(query.toLocaleLowerCase());
    const copyButton = rawPreview
      ? `<button type="button" class="chat-copy-button" data-copy-conversation="${index}" aria-label="Copy ${isUser ? 'prompt' : 'response'}">Copy</button>`
      : '';
    return `<div class="chat-msg ${isUser ? 'is-user' : 'is-agent'}${matches ? ' is-search-match' : ''}" data-kind="${escHtml(eventKind)}" data-conversation-event-index="${index}" style="--node-color:${nodeColor}">${rail}<div class="chat-bubble"><div class="chat-header"><span class="chat-who">${escHtml(who)}</span><span class="chat-turn-label">Turn ${turnIndex + 1}</span>${meta ? `<span class="chat-header-meta">${escHtml(meta)}</span>` : '<span class="chat-header-meta"></span>'}${copyButton}</div>${preview ? `<div class="chat-content"><button type="button" class="ev-preview${session._fullLoaded ? ' full-content' : ''}${isLong ? ' expandable' : ''}${isExpanded ? ' expanded' : ''}" data-eidx="${index}" aria-expanded="${isExpanded}">${preview}</button>${isLong ? `<div class="ev-preview-hint">${isExpanded ? 'Tap to collapse' : 'Tap to expand'}</div>` : ''}</div>` : `<div class="chat-content" style="color:var(--text-3);font-size:13px;font-style:italic">No content captured</div>`}</div></div>`;
  }

  function renderConversationActivity(session, ev, sessionStartTs){
    const relTime = conversationTimeLabel(ev, sessionStartTs);
    const nodeColor = getEventNodeColor(ev);
    const eventKind = `${ev.type || 'event'}${ev.type === 'tool_result' && ev.success === false ? ' fail' : ''}`;
    const query = String(session._conversationQuery || '').trim();
    const matches = query && conversationSearchText(ev).toLocaleLowerCase().includes(query.toLocaleLowerCase());
    let icon = '→', name = '', meta2 = '', statusHtml = '';
    const dur = ev.duration_ms != null ? `<span class="chip-dur">${fmtDur(ev.duration_ms)}</span>` : '';
    if (ev.type === 'tool_call') {
      icon = '▶'; name = ev.tool_name || 'Tool';
      meta2 = ev.preview ? ev.preview.slice(0,72) : 'input not captured';
    } else if (ev.type === 'tool_result') {
      icon = ev.success === true ? '✓' : ev.success === false ? '✗' : '↩'; name = ev.tool_name || 'Result';
      meta2 = ev.preview ? ev.preview.slice(0,72) : (ev.success === false ? 'failure details not captured' : '');
      statusHtml = ev.success === true ? '<span class="chip-ok">ok</span>' : ev.success === false ? '<span class="chip-fail">failed</span>' : '<span>result observed · status unknown</span>';
    } else if (ev.type === 'mcp_call') {
      icon = '⬡'; name = ev.tool_name || 'MCP';
      meta2 = ev.server || '';
    } else if (ev.type === 'mcp_result') {
      icon = '⬡'; name = (ev.tool_name || 'MCP') + ' ↩';
      meta2 = ev.server || '';
    }
    const evidence = ['tool_call', 'mcp_call'].includes(ev.type) ? renderInvocationRow(ev, 'Invocation details') : '';
    return `<div class="chat-activity${matches ? ' is-search-match' : ''}" data-kind="${escHtml(eventKind)}" data-conversation-event-index="${ev._conversationIndex}" style="--node-color:${nodeColor}"><div class="ev-rail"><span class="ev-ts">${relTime}</span><span class="ev-dot" aria-hidden="true"></span></div><div class="chat-activity-chip"><em class="chip-icon">${icon}</em><span class="chip-name">${highlightConversationText(name, query)}</span>${meta2 ? `<span class="chip-meta">${highlightConversationText(meta2, query)}</span>` : ''}${dur}${statusHtml}${evidence}</div></div>`;
  }

  function invocationStatus(invocation){
    const status = invocation.status;
    if (!status || status === 'unknown') return 'Outcome unknown';
    if (status === 'ok' || status === 'success') return 'Succeeded';
    if (status === 'error' || status === 'failed') return 'Failed';
    return status[0].toUpperCase() + status.slice(1).replaceAll('_', ' ');
  }

  function renderInvocationEvidence(invocation){
    const field = (label, value) => value == null || value === ''
      ? `<div><dt>${label}</dt><dd>${label} not captured</dd></div>`
      : `<div><dt>${label}</dt><dd><pre>${escHtml(typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)) || 'Empty'}</pre></dd></div>`;
    const command = invocation.command;
    const exitCode = Number.isInteger(invocation.exit_code) ? `Exit code ${invocation.exit_code}` : command ? 'Exit code unknown' : '';
    return `<dl class="invocation-evidence">${command ? field('Command', command) : ''}
      ${!command || invocation.input != null && invocation.input !== command ? field('Arguments', invocation.input) : ''}
      ${field('Result', invocation.result)}
      ${exitCode ? `<div><dt>Exit status</dt><dd>${exitCode}</dd></div>` : ''}</dl>`;
  }

  function renderInvocationRow(event, label){
    const {invocation, children = []} = event;
    if (!invocation && !children.length) return '';
    const name = invocation?.name || event.tool_name || 'Tool';
    const childCount = children.length ? ` · ${fmt(children.length)} child ${children.length === 1 ? 'call' : 'calls'}` : '';
    const outcome = invocationStatus(invocation || {});
    return `<details class="invocation-row" data-invocation-event="${event._conversationIndex}"><summary>${escHtml(label || name)} · ${escHtml(children.length ? `Wrapper ${outcome.toLowerCase()}` : outcome)}${childCount}${children.length ? '' : invocationCommandHint(invocation)}</summary></details>`;
  }

  function invocationCommandHint(invocation){
    const line = invocation?.command?.split('\n', 1)[0];
    return line ? ` <code>${escHtml(line.slice(0, 120))}${line.length > 120 ? '…' : ''}</code>` : '';
  }

  function renderInvocationContents(event, index){
    const {invocation, children = []} = event;
    if (!children.length) return invocation ? renderInvocationEvidence(invocation) : '';
    return `<ol class="invocation-children">${children.map((child, childIndex) => `<li>
      <details class="invocation-row" data-invocation-event="${index}" data-invocation-child="${childIndex}"><summary>${escHtml(child.name || 'Tool')} · ${escHtml(invocationStatus(child))}${invocationCommandHint(child)}</summary></details></li>`).join('')}</ol>
      ${invocation ? '<details class="invocation-row" data-invocation-event="' + index + '" data-invocation-wrapper><summary>Wrapper input and result</summary></details>' : ''}`;
  }

  function onInvocationToggle(toggle){
    const row = toggle.target;
    if (!row.open || row.dataset?.invocationEvent == null || row.children.length > 1) return;
    const index = Number(row.dataset.invocationEvent);
    const event = sessions[selectedIdx]?.conversation?.[index];
    if (!event) return;
    const child = event.children?.[row.dataset.invocationChild];
    const contents = row.dataset.invocationWrapper != null
      ? renderInvocationEvidence(event.invocation)
      : child ? renderInvocationEvidence(child) : renderInvocationContents(event, index);
    row.insertAdjacentHTML('beforeend', contents);
  }

  function renderConversationDivider(ev, sessionStartTs){
    const relTime = conversationTimeLabel(ev, sessionStartTs);
    const nodeColor = getEventNodeColor(ev);
    const eventKind = ev.type || 'event';
    const label = ev.type === 'session_start' ? 'session start'
      : ev.type === 'session_end' ? 'session end'
      : ev.type === 'subagent_start' ? `subagent · ${ev.subagent_type || 'start'}`
      : ev.type === 'subagent_stop' ? 'subagent done'
      : (ev.type || 'event');
    return `<div class="chat-divider" data-kind="${escHtml(eventKind)}" data-conversation-event-index="${ev._conversationIndex}" style="--node-color:${nodeColor}"><div class="ev-rail"><span class="ev-ts" style="font-size:10px">${relTime}</span></div><div class="chat-divider-inner"><div class="chat-divider-line"></div><span class="chat-divider-label">${escHtml(label)}</span><div class="chat-divider-line"></div></div></div>`;
  }

  function isConversationCall(event){
    return event.invocation !== null && (event.type === 'tool_call' || event.type === 'mcp_call');
  }

  function renderActivityGroup(session, events, sessionStartTs, turnIndex, hiddenResponses = 0){
    if (!events.length && !hiddenResponses) return '';
    if (!events.length) {
      return `<div class="chat-activity-summary-note" style="margin-left:62px">${fmt(hiddenResponses)} intermediate ${hiddenResponses === 1 ? 'response' : 'responses'} hidden · use Full activity to inspect</div>`;
    }
    const failures = events.filter(ev => ev.type === 'tool_result' && ev.success === false).length;
    const calls = events.filter(isConversationCall);
    const toolNames = [...new Set(calls
      .map(ev => ev.type === 'mcp_call'
        ? `${ev.server ? `${ev.server}/` : ''}${ev.tool_name || 'MCP'}`
        : (ev.tool_name || 'Tool')))
    ];
    const failureSummaries = events
      .filter(ev => ev.type === 'tool_result' && ev.success === false)
      .map(ev => {
        const name = ev.tool_name || 'Tool';
        const detail = String(ev.preview || '').trim();
        return detail ? `${name}: ${detail.slice(0, 96)}` : `${name} failed`;
      });
    const toolSummary = toolNames.length
      ? toolNames.slice(0, 3).join(', ') + (toolNames.length > 3 ? ` +${toolNames.length - 3} more` : '')
      : '';
    const failureSummary = failureSummaries.length
      ? `<span class="chip-fail">${escHtml(failureSummaries[0])}${failureSummaries.length > 1 ? ` +${failureSummaries.length - 1} more` : ''}</span>`
      : '';
    const failedLabel = failures ? `<span class="chip-fail">${fmt(failures)} failed</span>` : '';
    const query = String(session._conversationQuery || '').trim().toLocaleLowerCase();
    const showMatches = query && events.some(event => conversationSearchText(event).toLocaleLowerCase().includes(query));
    const openAttr = failures || session._conversationMode === 'full' || showMatches ? ' open' : '';
    return `<details class="chat-activity-group"${openAttr}>
      <summary class="chat-activity-summary">
        <span>Turn activity</span>
        <span class="chip-meta">${fmt(calls.length)} calls · ${fmt(events.length)} events${toolSummary ? ` · ${escHtml(toolSummary)}` : ''}</span>
        ${hiddenResponses ? `<span class="chat-activity-summary-note">${fmt(hiddenResponses)} intermediate ${hiddenResponses === 1 ? 'response' : 'responses'} hidden</span>` : ''}
        ${failedLabel}
        ${failureSummary}
      </summary>
      <div class="chat-activity-list">
        ${events.map(ev => renderConversationActivity(session, ev, sessionStartTs)).join('')}
      </div>
    </details>`;
  }

  function renderConversationThread(session, conversation, sessionStartTs, isActivityType){
    if (!conversation.length) {
      if (session._detailLoadError) return ''; // The header already offers a retry.
      return '<div style="color:var(--text-3);text-align:center;padding:40px">No readable conversation was found. Captured telemetry is available in the session details.</div>';
    }
    const turns = [];
    let current = {events: [], activity: [], index: 0};
    conversation.forEach((ev, index) => {
      if (ev.type === 'prompt' && current.events.length) {
        turns.push(current);
        current = {events: [], activity: [], index: turns.length};
      }
      const event = {...ev, _conversationIndex: index};
      if (isActivityType(ev.type)) current.activity.push(event);
      else current.events.push(event);
    });
    if (current.events.length || current.activity.length) turns.push(current);
    const page = session._conversationMode !== 'full' && session._readerPage;
    const showFull = session._conversationMode === 'full' || Boolean(page || String(session._conversationQuery || '').trim());
    return `<div class="chat-thread">${turns.map((turn, turnIndex) => {
      const lastResponseIndex = turn.events.findLastIndex(ev => ev.type === 'response');
      const visibleEvents = showFull
        ? turn.events
        : turn.events.filter((ev, index) => ev.type !== 'response' || index === lastResponseIndex);
      const hiddenResponses = turn.events.filter(ev => ev.type === 'response').length
        - visibleEvents.filter(ev => ev.type === 'response').length;
      return `
      <section class="chat-turn" data-turn-index="${turnIndex}">
        ${visibleEvents.map(ev => {
          if (ev.type === 'prompt' || ev.type === 'response') return renderConversationMessage(session, ev, ev._conversationIndex, sessionStartTs, turnIndex + (page?.turn_offset || 0));
          return renderConversationDivider(ev, sessionStartTs);
        }).join('')}
        ${renderActivityGroup(session, turn.activity, sessionStartTs, turnIndex, hiddenResponses)}
      </section>
    `;}).join('')}</div>`;
  }

  function extractSkillFromPreview(preview){
    const text = String(preview || '').trim();
    if (!text) return '';
    try {
      const payload = JSON.parse(text);
      if (payload && typeof payload.skill === 'string') return payload.skill.trim();
    } catch (_) {
      const match = text.match(/"skill"\s*:\s*"([^"]+)"/);
      if (match) return match[1].trim();
    }
    return '';
  }

  function deriveToolInventory(session){
    const provided = session.tool_inventory || {};
    const hasProvided = Boolean(session.tool_inventory);
    const toolMap = new Map();
    const skillMap = new Map();
    const mcpMap = new Map();
    const subagentMap = new Map();
    const addTool = (name, count, failures, duration, examples) => {
      const key = name || 'unknown';
      const row = toolMap.get(key) || {name:key,count:0,failures:0,avg_duration_ms:0,examples:[]};
      row.count += Number(count || 0);
      row.failures += Number(failures || 0);
      if (duration) row.avg_duration_ms = Number(duration || 0);
      (examples || []).forEach(ex => {
        if (ex && row.examples.length < 3) row.examples.push(String(ex));
      });
      toolMap.set(key, row);
    };
    (provided.tools || []).forEach(row => addTool(row.name, row.count, row.failures, row.avg_duration_ms, row.examples));
    (provided.skills || []).forEach(row => {
      const name = row.name || '';
      if (!name) return;
      const current = skillMap.get(name) || {name, count:0, source:row.source || ''};
      current.count += Number(row.count || 0);
      skillMap.set(name, current);
    });
    (provided.mcp_tools || []).forEach(row => {
      if (!row.name) return;
      mcpMap.set(row.name, {name: row.name, count: Number(row.count || 0)});
    });
    (provided.subagents || []).forEach(row => {
      if (!row.name) return;
      subagentMap.set(row.name, {
        name: row.name,
        count: Number(row.count || 0),
        stops: Number(row.stops || 0),
        source: row.source || '',
      });
    });
    if (!hasProvided) {
      (session.conversation || []).forEach(ev => {
        if (ev.type === 'tool_call') {
          addTool(ev.tool_name || 'unknown', 1, 0, ev.duration_ms || 0, [ev.preview || '']);
          if (ev.tool_name === 'skill') {
            const skillName = extractSkillFromPreview(ev.preview);
            if (skillName) {
              const current = skillMap.get(skillName) || {name:skillName,count:0,source:'tool'};
              current.count += 1;
              skillMap.set(skillName, current);
            }
          }
        } else if (ev.type === 'tool_result' && ev.success === false && ev.tool_name) {
          addTool(ev.tool_name, 0, 1, ev.duration_ms || 0, []);
        } else if (ev.type === 'mcp_call') {
          const label = ev.server && ev.tool_name ? `${ev.server}/${ev.tool_name}` : (ev.tool_name || ev.server || '');
          if (label) {
            const current = mcpMap.get(label) || {name:label,count:0};
            current.count += 1;
            mcpMap.set(label, current);
          }
        } else if (ev.type === 'subagent_start' || ev.type === 'subagent_stop') {
          const name = ev.subagent_type || 'Role not recorded';
          const current = subagentMap.get(name) || {name,count:0,stops:0,source:'lifecycle'};
          if (ev.type === 'subagent_stop') current.stops += 1;
          else current.count += 1;
          subagentMap.set(name, current);
        }
      });
      Object.entries(session.tools || {}).forEach(([name,count]) => addTool(name, count, 0, 0, []));
    }
    Object.entries(session.skills || {}).forEach(([name,count]) => {
      if (hasProvided && skillMap.has(name)) return;
      const current = skillMap.get(name) || {name,count:0,source:'summary'};
      current.count += Number(count || 0);
      skillMap.set(name, current);
    });
    return {
      tools: Array.from(toolMap.values()).sort((a,b) => b.count - a.count || a.name.localeCompare(b.name)),
      skills: Array.from(skillMap.values()).sort((a,b) => b.count - a.count || a.name.localeCompare(b.name)),
      skill_attempts: provided.skill_attempts || [],
      mcp_tools: Array.from(mcpMap.values()).sort((a,b) => b.count - a.count || a.name.localeCompare(b.name)),
      subagents: Array.from(subagentMap.values()).sort((a,b) => b.count - a.count || a.name.localeCompare(b.name)),
    };
  }

  function renderSessionToolsPanel(session){
    const inventory = deriveToolInventory(session);
    const toolTotal = inventory.tools.reduce((sum,row) => sum + Number(row.count || 0), 0);
    const skillTotal = inventory.skills.reduce((sum,row) => sum + Number(row.count || 0), 0);
    const mcpTotal = inventory.mcp_tools.reduce((sum,row) => sum + Number(row.count || 0), 0);
    const subagentTotal = inventory.subagents.reduce((sum,row) => sum + Number(row.count || 0), 0);
    const invocations = (session.conversation || []).flatMap((event, index) =>
      ['tool_call', 'mcp_call'].includes(event.type) && (event.invocation || event.children?.length)
        ? [{...event, _conversationIndex:index}] : []);
    const childTotal = invocations.reduce((total, event) => total + (event.children?.length || 0), 0);
    const renderRows = rows => rows.length ? rows.map(row => `
      <tr>
        <td>
          <div class="tool-inventory-name">${escHtml(row.name || 'unknown')}</div>
          ${(row.examples || []).slice(0,1).map(ex => `<div class="tool-inventory-example">${escHtml(ex)}</div>`).join('')}
        </td>
        <td style="text-align:right">${fmt(row.count || 0)}</td>
        <td style="text-align:right">${fmt(row.failures || 0)}</td>
        <td style="text-align:right">${row.avg_duration_ms ? fmtDur(row.avg_duration_ms) : '--'}</td>
      </tr>
    `).join('') : '<tr><td colspan="4" style="color:var(--text-3);text-align:center">No entries captured for this session.</td></tr>';
    const renderSimpleRows = rows => rows.length ? rows.map(row => `
      <tr><td><div class="tool-inventory-name">${escHtml(row.name || 'unknown')}</div>${row.source ? `<div class="tool-inventory-example">${escHtml(row.source)}</div>` : ''}</td><td style="text-align:right">${fmt(row.count || 0)}</td></tr>
    `).join('') : '<tr><td colspan="2" style="color:var(--text-3);text-align:center">No entries captured for this session.</td></tr>';
    return `<div class="tool-inventory-shell">
      <p class="inbox-copy">Captured session lifetime. Counts use the normalized report snapshot; newer transcript activity can appear before the next refresh. <a class="usage-link" href="?report=api%2Fdata&amp;tab=explore&amp;view=tools&amp;range=all&amp;session=${encodeURIComponent(session.full_id || session.id || '')}">Explore this session’s tools →</a></p>
      <div class="tool-inventory-summary">
        <div class="tool-inventory-card"><div class="tool-inventory-num">${fmt(toolTotal)}</div><div class="tool-inventory-label">Tool calls</div></div>
        <div class="tool-inventory-card"><div class="tool-inventory-num">${fmt(inventory.tools.length)}</div><div class="tool-inventory-label">Distinct tools</div></div>
        <div class="tool-inventory-card"><div class="tool-inventory-num">${fmt(skillTotal)}</div><div class="tool-inventory-label">Skill uses</div></div>
        <div class="tool-inventory-card"><div class="tool-inventory-num">${fmt(subagentTotal)}</div><div class="tool-inventory-label">Subagents</div></div>
        <div class="tool-inventory-card"><div class="tool-inventory-num">${fmt(mcpTotal)}</div><div class="tool-inventory-label">MCP calls</div></div>
      </div>
      ${invocations.length ? `<section class="tool-inventory-section">
        <h4>Invocations</h4>
        <p class="inbox-copy">${fmt(invocations.length)} top-level ${invocations.length === 1 ? 'call' : 'calls'} · ${fmt(childTotal)} child ${childTotal === 1 ? 'call' : 'calls'}</p>
        ${invocations.map(event => renderInvocationRow(event)).join('')}
      </section>` : ''}
      <section class="tool-inventory-section">
        <h4>Tools</h4>
        <table class="tool-inventory-table"><thead><tr><th>Tool</th><th style="text-align:right">Calls</th><th style="text-align:right">Failed</th><th style="text-align:right">Avg</th></tr></thead><tbody>${renderRows(inventory.tools)}</tbody></table>
      </section>
      <section class="tool-inventory-section">
        <h4>Skills</h4>
        <table class="tool-inventory-table"><thead><tr><th>Skill</th><th style="text-align:right">Uses</th></tr></thead><tbody>${renderSimpleRows(inventory.skills)}</tbody></table>
        ${inventory.skill_attempts.length ? `<h4>Skill read attempts</h4><table class="tool-inventory-table"><thead><tr><th>Skill</th><th style="text-align:right">Attempts</th></tr></thead><tbody>${renderSimpleRows(inventory.skill_attempts)}</tbody></table>` : ''}
      </section>
      <section class="tool-inventory-section">
        <h4>Subagents</h4>
        <table class="tool-inventory-table"><thead><tr><th>Subagent</th><th style="text-align:right">Starts</th></tr></thead><tbody>${renderSimpleRows(inventory.subagents)}</tbody></table>
      </section>
      <section class="tool-inventory-section">
        <h4>MCP tools</h4>
        <table class="tool-inventory-table"><thead><tr><th>Server / tool</th><th style="text-align:right">Calls</th></tr></thead><tbody>${renderSimpleRows(inventory.mcp_tools)}</tbody></table>
      </section>
    </div>`;
  }

  function renderObservedMeasurements(session){
    if ((session.usage_state || session.derived_state) === 'preparing' && !session._retainedUsage) return '';
    const data = session.measurements;
    if (!data) return '';
    const m = data.metrics || {}, c = data.coverage || {};
    const value = (v, format = fmt) => v == null ? 'Unavailable' : format(v);
    const facts = [
      ['Completed turns', value(m.completed_turns)],
      ['Mean input / turn', value(m.mean_input_tokens, fmtTokenShort)],
      ['Maximum tools / turn', value(m.max_tool_calls_per_turn)],
      ['Cache read share', value(m.cache_read_ratio, v => `${(v*100).toFixed(1)}%`)],
      ['Observed idle', value(m.idle_total_ms, fmtDur)],
      ['Model switches', value(m.model_switches)],
    ];
    return `<section class="tool-inventory-section"><h4>Observed measurements</h4><div class="sb-detail-stats">${facts.map(([label,v])=>`<span>${escHtml(label)}: <strong>${escHtml(String(v))}</strong></span>`).join('')}</div><p class="inbox-copy">Session lifetime · pricing ${escHtml(c.cost_status || 'unavailable')} (${fmt(c.complete_priced_usage ?? c.priced_usage ?? 0)}/${fmt(c.observed_usage || 0)} fully priced usage records). Turn usage ${fmt(c.eligible_usage_turns || 0)}/${fmt(m.completed_turns || 0)}. Missing evidence stays unavailable.</p>${session.derived_state && session.derived_state !== 'ready' ? '<p class="inbox-copy">Task assessment is pending analysis.</p>' : !(session.assessments || []).length ? '<p class="inbox-copy">Task outcome: unknown. No validated acceptance evidence.</p>' : ''}${(session.insights || []).slice(0,3).map(i=>`<article><strong>${escHtml(i.title)}</strong><p>${escHtml(i.summary)}</p><small>${escHtml(String(i.metric_value))} ${escHtml(i.metric_unit)} · session lifetime</small></article>`).join('')}${(session.assessments || []).length ? `<details class="advanced-review"><summary>Recent execution assessments · up to 20</summary>${session.assessments.slice(0,20).map(a=>`<p class="inbox-copy">Outcome: ${escHtml(a.outcome || 'unknown')} · verification: ${a.verification_passed === 1 ? 'passed' : a.verification_passed === 0 ? 'failed or invalidated' : 'unknown'}</p>`).join('')}</details>` : ''}</section>`;
  }

  function renderGitActivity(session){
    if ((session.usage_state || session.derived_state) === 'preparing' && !session._retainedUsage) return '<section class="tool-inventory-section"><h4>Git &amp; PR/MR activity</h4><p class="inbox-copy">Git activity analysis is refreshing. Captured file events are shown below.</p></section>';
    const data = session.git_activity;
    if (!data) return '';
    return `<section class="tool-inventory-section"><h4>Git &amp; PR/MR activity</h4><p class="inbox-copy">${fmt(data.total_operations || 0)} captured operations · ${fmt(data.states?.confirmed || 0)} confirmed · ${fmt(data.states?.failed || 0)} failed. Counts cover captured sessions.</p><table class="tool-inventory-table"><thead><tr><th>Operation</th><th>Artifact</th><th>Result</th></tr></thead><tbody>${(data.operations || []).map(o=>`<tr><td>${escHtml(o.provider || '')} ${escHtml(o.operation)}</td><td>${escHtml(o.artifact_id || o.repository || 'Identity unavailable')}</td><td title="${escHtml(o.reason || '')}">${escHtml(o.state)}</td></tr>`).join('')}</tbody></table>${!data.total_operations ? '<p>No Git operation evidence was captured.</p>' : ''}</section>`;
  }

  function renderSessionChangesPanel(session){
    const gitHtml = renderGitActivity(session);
    const page = session.file_activity;
    const rows = page?.items || [];
    const confirmed = rows.filter(item => item.mutation_confirmed);
    const table = items => `<table class="tool-inventory-table"><thead><tr><th>Operation</th><th>Path</th><th>Result</th></tr></thead><tbody>${items.map(item => `<tr><td>${escHtml(item.operation)}</td><td><code>${escHtml(item.path || 'Path unavailable')}</code></td><td>${escHtml(item.state)}</td></tr>`).join('')}</tbody></table>`;
    return gitHtml + `<div class="tool-inventory-shell"><section class="tool-inventory-section"><h4>Confirmed changes</h4>${confirmed.length ? table(confirmed) : '<p class="inbox-copy">No confirmed mutation is present in this captured evidence. Uncaptured changes remain unknown.</p>'}</section><section class="tool-inventory-section"><h4>Captured file activity</h4>${rows.length ? table(rows) : `<p class="inbox-copy">${page ? 'No file operation is present in the available capture.' : 'File activity evidence is unavailable.'}</p>`}${page?.truncated ? '<p class="inbox-copy">Partial file activity · capture and display limits apply.</p>' : ''}</section></div>`;
  }

  function renderConversationCasefile(session, conversation, timelineHtml){
    const page = session._conversationMode !== 'full' && session._readerPage;
    if (page) {
      const end = page.offset + conversation.length;
      const navigation = `<div class="conv-stats-bar">
        ${page.offset ? `<button type="button" class="conversation-nav-button" data-reader-offset="${Math.max(0, page.offset - page.size)}">Previous</button>` : ''}
        <span role="status">Messages ${fmt(page.offset + 1)}–${fmt(end)} of ${fmt(page.total)}</span>
        ${end < page.total ? `<button type="button" class="conversation-nav-button" data-reader-offset="${end}">Next</button>` : ''}
      </div>`;
      return `<div class="conversation-shell">${renderConversationReaderToolbar(session, conversation)}${navigation}${timelineHtml}</div>`;
    }
    const promptCount = conversation.filter(ev => ev.type === 'prompt').length;
    const responseCount = conversation.filter(ev => ev.type === 'response').length;
    const toolCallCount = conversation.filter(isConversationCall).length;
    const failureCount = conversation.filter(ev => ev.type === 'tool_result' && ev.success === false).length;
    const totalPromptCount = Number(session.prompt_count || promptCount || 0);
    const totalToolCallCount = Number(session.tool_calls || session.tool_call_count || toolCallCount || 0);
    const totalFailureCount = Number(session.failure_count || failureCount || 0);
    const promptLabel = totalPromptCount > promptCount
      ? `<span class="conv-stat-num">${fmt(promptCount)}</span> shown / ${fmt(totalPromptCount)} prompts`
      : `<span class="conv-stat-num">${fmt(promptCount)}</span> prompts`;
    const toolLabel = totalToolCallCount > toolCallCount
      ? `<span class="conv-stat-num">${fmt(toolCallCount)}</span> shown / ${fmt(totalToolCallCount)} tool calls`
      : `<span class="conv-stat-num">${fmt(toolCallCount)}</span> tool calls`;
    const failLabel = totalFailureCount > failureCount
      ? `<span class="conv-stat-num" style="color:var(--red)">${fmt(failureCount)}</span> shown / ${fmt(totalFailureCount)} failed`
      : `<span class="conv-stat-num" style="color:var(--red)">${fmt(failureCount)}</span> failed`;
    const failPart = totalFailureCount
      ? `<span class="conv-stat-sep">·</span><div class="conv-stat-item" style="color:var(--red)">${failLabel}</div>`
      : '';
    const statsBar = `<div class="conv-stats-bar">
      <div class="conv-stat-item">${promptLabel}</div>
      <span class="conv-stat-sep">·</span>
      <div class="conv-stat-item"><span class="conv-stat-num">${fmt(responseCount)}</span> responses</div>
      <span class="conv-stat-sep">·</span>
      <div class="conv-stat-item">${toolLabel}</div>
      ${failPart}
    </div>`;
    const readerToolbar = renderConversationReaderToolbar(session, conversation);
    return `<div class="conversation-shell">${readerToolbar}${statsBar}${timelineHtml}</div>`;
  }

  function sessionTimelineEventLabel(ev){
    if (ev.type === 'prompt') return 'Prompt';
    if (ev.type === 'response') return ev.model ? `Response · ${ev.model}` : 'Response';
    if (ev.type === 'tool_call') return ev.tool_name || 'Tool call';
    if (ev.type === 'tool_result') return `${ev.success === true ? 'Passed' : ev.success === false ? 'Failed' : 'Result observed'} · ${ev.tool_name || 'Tool'}`;
    if (ev.type === 'mcp_call') return `MCP · ${ev.tool_name || ev.server || 'Call'}`;
    if (ev.type === 'mcp_result') return `MCP result · ${ev.tool_name || ev.server || 'Call'}`;
    if (ev.type === 'subagent_start') return `Subagent · ${ev.subagent_type || 'start'}`;
    if (ev.type === 'subagent_stop') return `Subagent done · ${ev.subagent_type || 'subagent'}`;
    return ev.type || 'Event';
  }

  function renderSessionTimelinePanel(session, conversation){
    const events = (conversation || [])
      .map((ev, index) => ({...ev, _conversationIndex: index}))
      .filter(ev =>
        ['prompt','response','tool_call','tool_result','mcp_call','mcp_result','subagent_start','subagent_stop'].includes(ev.type)
      );
    const totalShown = events.length;
    const totalKnown = wantsReader(session) && session._readerPage ? session._readerPage.total : Math.max(
      totalShown,
      Number(session.prompt_count || 0) + Number(session.tool_calls || session.tool_call_count || 0)
    );
    if (!events.length) {
      if (session._detailLoadError || (session.full_id && !session._activityLoaded && !session._fullLoaded)) return '';
      const copy = 'No timeline events available for this session.';
      return `<div class="session-timeline-panel"><div class="session-timeline-head"><div class="session-timeline-title">Session Timeline</div></div><div class="session-timeline-empty">${copy}</div></div>`;
    }
    const sequenceMode = events.some(ev => conversationObservedTime(ev) == null);
    const startTs = conversationObservedTime(events[0]);
    const pointTime = ev => sequenceMode ? `Event ${ev._index + 1}` : fmtRelTime(ev._rel);
    const rawPositioned = events.map((ev, index) => {
      const rel = sequenceMode ? index : Math.max(0, conversationObservedTime(ev) - startTs);
      const dur = sequenceMode ? 0 : Math.max(0, Number(ev.duration_ms ?? 0));
      return {...ev, _rel: rel, _dur: dur, _index: index};
    });
    const gapThresholdMs = 2 * 60 * 1000;
    const compressedGapMs = 20 * 1000;
    const gapMarkers = [];
    let compressedRel = 0;
    const positioned = rawPositioned.map((ev, index) => {
      if (index > 0) {
        const previous = rawPositioned[index - 1];
        const gap = Math.max(0, Number(ev._rel || 0) - Number(previous._rel || 0));
        if (!sequenceMode && gap > gapThresholdMs) {
          compressedRel += compressedGapMs;
          gapMarkers.push({ rel: compressedRel, rawGap: gap });
        } else {
          compressedRel += gap;
        }
      }
      return {...ev, _displayRel: compressedRel};
    });
    const maxRel = Math.max(
      1,
      ...positioned.map(ev => Number(ev._displayRel || 0) + Number(ev._dur || 0))
    );
    const tooltipAttr = value => escHtml(value).replace(/"/g, '&quot;');
    const tooltipAlign = left => left < 16 ? 'left' : (left > 84 ? 'right' : 'center');
    const bars = positioned.map(ev => {
      const left = Math.max(0, Math.min(100, (Number(ev._displayRel || 0) / maxRel) * 100));
      const width = Math.max(0.35, Math.min(100 - left, (Number(ev._dur || 0) / maxRel) * 100));
      const label = sessionTimelineEventLabel(ev);
      const preview = ev.preview ? ` - ${String(ev.preview).slice(0, 220)}` : '';
      const compressedNote = ev._displayRel !== ev._rel ? ' · pauses compressed' : '';
      const timeLabel = pointTime(ev);
      const title = `${label} · ${timeLabel}${sequenceMode ? ' · Sequence; elapsed timing unavailable' : compressedNote}${ev.duration_ms != null ? `, ${fmtDur(ev.duration_ms)}` : ''}${preview}`;
      const summary = String(ev.preview || '').replace(/\s+/g, ' ').trim().slice(0, 96);
      const safeTip = tooltipAttr(title);
      const failureClass = ev.type === 'tool_result' && ev.success === false ? ' is-failure' : '';
      return `<button type="button" class="session-timeline-span${failureClass}" tabindex="-1" data-timeline-event-index="${ev._conversationIndex}" data-timeline-position="${left.toFixed(3)}" data-timeline-time="${timeLabel}" data-timeline-label="${tooltipAttr(label)}" data-timeline-summary="${tooltipAttr(summary)}" data-tip-align="${tooltipAlign(left)}" style="left:${left.toFixed(3)}%;width:${width.toFixed(3)}%;--span-color:${getEventNodeColor(ev)}" data-tip="${safeTip}" aria-label="${safeTip}"></button>`;
    }).join('');
    const gaps = gapMarkers.map(gap => {
      const left = Math.max(0, Math.min(100, (Number(gap.rel || 0) / maxRel) * 100));
      const safeTip = tooltipAttr(`Idle gap compressed: ${fmtDur(gap.rawGap)}`);
      return `<span class="session-timeline-gap" data-tip-align="${tooltipAlign(left)}" style="left:${left.toFixed(3)}%" data-tip="${safeTip}" aria-label="${safeTip}" tabindex="0"></span>`;
    }).join('');
    const failureTotal = positioned.filter(ev => ev.type === 'tool_result' && ev.success === false).length;
    const rangeLabel = sequenceMode ? 'Sequence · timing unavailable'
      : `${fmtRelTime(rawPositioned[rawPositioned.length - 1]?._rel ?? maxRel)}${gapMarkers.length ? ` · ${fmt(gapMarkers.length)} pauses compressed` : ''}`;
    const countLabel = totalKnown > totalShown ? `${fmt(totalShown)} shown / ${fmt(totalKnown)} events` : `${fmt(totalShown)} events`;
    const errorLabel = failureTotal ? ` · ${fmt(failureTotal)} shown failed` : '';
    const initialPointIndex = Number.isInteger(session._playheadEventIndex)
      ? Math.max(0, positioned.findIndex(ev => ev._conversationIndex === session._playheadEventIndex))
      : 0;
    const initialPoint = positioned[initialPointIndex] || positioned[0];
    const initialLeft = Math.max(0, Math.min(100, (Number(initialPoint._displayRel || 0) / maxRel) * 100));
    const initialLabel = sessionTimelineEventLabel(initialPoint);
    const initialSummary = String(initialPoint.preview || '').replace(/\s+/g, ' ').trim().slice(0, 96);
    const initialTime = pointTime(initialPoint);
    const initialEdge = initialLeft < 12 ? 'left' : (initialLeft > 88 ? 'right' : 'center');
    const initialValueText = `${initialTime} · ${initialLabel}${initialSummary ? ` · ${initialSummary}` : ''}`;
    const playhead = `<button type="button" class="session-timeline-playhead" role="slider" aria-label="Conversation position" aria-valuemin="1" aria-valuemax="${positioned.length}" aria-valuenow="${initialPointIndex + 1}" aria-valuetext="${tooltipAttr(initialValueText)}" data-edge="${initialEdge}" style="--playhead-left:${initialLeft.toFixed(3)}%">
      <span class="session-playhead-bubble" aria-hidden="true"><span class="session-playhead-time">${initialTime}</span><span class="session-playhead-copy"><span class="session-playhead-label">${escHtml(initialLabel)}</span><span class="session-playhead-summary"${initialSummary ? '' : ' hidden'}>${escHtml(initialSummary)}</span></span></span>
      <span class="session-playhead-line" aria-hidden="true"></span><span class="session-playhead-grip" aria-hidden="true"></span>
    </button>`;
    return `<div class="session-timeline-panel">
      <div class="session-timeline-head">
        <div class="session-timeline-title">Session Timeline</div>
        <div class="session-timeline-meta">${countLabel}${errorLabel} · ${rangeLabel}</div>
        <div class="session-timeline-hint">Drag to scan conversation</div>
      </div>
      <div class="session-timeline-track" aria-label="Session timeline">${gaps}${bars}${playhead}</div>
    </div>`;
  }

  function pickTelemetryMoments(session){
    const important = (session.conversation || []).filter(ev =>
      ['prompt','response','tool_call','tool_result','mcp_call','mcp_result','subagent_start'].includes(ev.type)
    );
    if (important.length <= 24) {
      return important.map((ev, idx) => ({...ev, _beatId:`beat-${idx}`}));
    }
    const step = Math.ceil(important.length / 24);
    return important
      .filter((_, idx) => idx % step === 0)
      .slice(0, 24)
      .map((ev, idx) => ({...ev, _beatId:`beat-${idx}`}));
  }

  function telemetryAbsMs(item, anchorMs){
    return anchorMs + Number(item.rel_ms || 0);
  }

  function parseEventTs(value){
    if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
    if (typeof value === 'string' && value) {
      const parsed = Date.parse(value);
      if (Number.isFinite(parsed) && parsed > 0) return parsed;
    }
    return null;
  }

  function stringifyEventContent(value){
    if (typeof value === 'string') return value;
    if (value === null || value === undefined) return '';
    if (Array.isArray(value)) {
      return value.map(item => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          if (typeof item.text === 'string') return item.text;
          if (typeof item.content === 'string') return item.content;
          try { return JSON.stringify(item); }
          catch (_) { return String(item); }
        }
        return String(item || '');
      }).filter(Boolean).join('\n');
    }
    if (value && typeof value === 'object') {
      if (typeof value.text === 'string') return value.text;
      if (typeof value.content === 'string') return value.content;
      try { return JSON.stringify(value); }
      catch (_) { return String(value); }
    }
    return String(value);
  }

  function normalizeLoadedConversation(events){
    return (events || []).map(ev => {
      const timestamp = parseEventTs(ev.ts ?? ev.timestamp ?? ev.time);
      return {
        type: ev.type,
        ts: timestamp,
        time_provenance: timestamp == null ? 'unavailable' : (ev.time_provenance || 'observed'),
        preview: stringifyEventContent(
          ev.content !== undefined ? ev.content : (ev.preview !== undefined ? ev.preview : ev.input)
        ) || '',
        tool_name: ev.tool_name || '',
        ...(Object.hasOwn(ev, 'invocation') ? {invocation:ev.invocation} : {}),
        children: Array.isArray(ev.children) ? ev.children : [],
        model: ev.model || '',
        input_tokens: ev.input_tokens || 0,
        output_tokens: ev.output_tokens || 0,
        cache_read_tokens: ev.cache_read_tokens || 0,
        duration_ms: ev.duration_ms ?? null,
        success: typeof ev.success === 'boolean' ? ev.success : null,
        subagent_type: ev.subagent_type || '',
        server: ev.server || '',
      };
    });
  }

  function telemetryMatchBeat(beat, item, anchorMs){
    if (!beat) return false;
    const beatMs = Number(beat.ts || 0);
    const itemMs = telemetryAbsMs(item, anchorMs);
    const near = Math.abs(itemMs - beatMs) <= 5000;
    const beatTool = beat.tool_name || '';
    const itemTool = item.tool_name || item.mcp_tool || '';
    if (beatTool && itemTool && beatTool === itemTool) return true;
    if (beat.server && item.mcp_server && beat.server === item.mcp_server) return true;
    return near;
  }

  function telemetryPhaseColor(phase){
    if (phase === 'mcp') return 'rgba(255,177,86,.75)';
    if (phase === 'shell') return 'rgba(255,159,10,.75)';
    if (phase === 'subagent') return 'rgba(215,209,198,.78)';
    if (phase === 'conversation') return 'rgba(48,209,88,.72)';
    return 'rgba(242,138,26,.75)';
  }

  function renderTelemetryAttrs(attrs){
    const entries = Object.entries(attrs || {}).slice(0, 6);
    if (!entries.length) return '';
    return `<div class="telemetry-chip-row">${entries.map(([key, value]) =>
      `<span class="telemetry-chip" title="${escHtml(String(value))}">${escHtml(key)}: ${escHtml(String(value))}</span>`
    ).join('')}</div>`;
  }

  function buildTelemetryTreeRows(spans, session, activeBeat, anchorMs){
    const byId = new Map();
    const children = new Map();
    const ordered = spans.slice().sort((a, b) => Number(a.rel_ms || 0) - Number(b.rel_ms || 0));
    ordered.forEach((span, index) => {
      const key = span.id || `span-${index}`;
      span._treeKey = key;
      byId.set(key, span);
      children.set(key, []);
    });
    const visualParentByKey = new Map();
    const roots = [];
    const traceStacks = new Map();
    ordered.forEach(span => {
      const key = span._treeKey;
      const parentId = span.parent_id || '';
      const explicitParent = parentId && byId.has(parentId) ? parentId : '';
      const traceKey = span.trace_id || '';
      const stack = traceStacks.get(traceKey) || [];
      const spanStart = Number(span.rel_ms || 0);
      const spanEnd = spanStart + Number(span.duration_ms || 0);
      while (stack.length) {
        const top = stack[stack.length - 1];
        const topEnd = Number(top.rel_ms || 0) + Number(top.duration_ms || 0);
        if (topEnd >= spanStart) break;
        stack.pop();
      }
      let visualParent = explicitParent;
      if (!visualParent && traceKey && stack.length) {
        const candidate = stack[stack.length - 1];
        const candidateEnd = Number(candidate.rel_ms || 0) + Number(candidate.duration_ms || 0);
        if (candidate._treeKey !== key && candidateEnd >= spanEnd && Number(candidate.duration_ms || 0) >= Number(span.duration_ms || 0)) {
          visualParent = candidate._treeKey;
        }
      }
      if (visualParent) {
        visualParentByKey.set(key, visualParent);
        children.get(visualParent).push(span);
      } else {
        roots.push(span);
      }
      if (traceKey) {
        stack.push(span);
        traceStacks.set(traceKey, stack);
      }
    });
    const sortChildren = list => list.sort((a, b) => {
      const rel = Number(a.rel_ms || 0) - Number(b.rel_ms || 0);
      if (rel) return rel;
      return Number(b.duration_ms || 0) - Number(a.duration_ms || 0);
    });
    sortChildren(roots);
    children.forEach(sortChildren);
    if (!(session._collapsedSpanIds instanceof Set)) session._collapsedSpanIds = new Set();
    const rows = [];
    function visit(span, depth){
      const key = span._treeKey;
      const descendants = children.get(key) || [];
      const active = activeBeat && telemetryMatchBeat(activeBeat, span, anchorMs);
      const collapsed = session._collapsedSpanIds.has(key);
      rows.push({
        span,
        key,
        depth,
        hasParent: visualParentByKey.has(key),
        hasChildren: descendants.length > 0,
        collapsed,
        active,
      });
      if (!collapsed) descendants.forEach(child => visit(child, depth + 1));
    }
    roots.forEach(root => visit(root, 0));
    return rows;
  }

  function telemetrySpanServiceLabel(span){
    if (span.service) return span.service;
    if (span.agent) return `${span.agent} agent`;
    if (span.mcp_server) return `mcp:${span.mcp_server}`;
    if (span.tool_name) return `tool:${span.tool_name}`;
    if (span.mcp_tool) return `tool:${span.mcp_tool}`;
    if (span.model) return span.model;
    if (span.phase) return span.phase;
    return '';
  }

  function renderQualityPanel(session){
    if (session.derived_state === 'preparing') return '<p class="inbox-copy">Session analysis will be available after refresh. Conversation, tools and captured changes remain available.</p>';
    if (session._navigationOnly) return '<p class="inbox-copy">No published summary is loaded for this linked session. See its captured activity and observed measurements.</p>';
    const rules = D.quality_rules || [];
    const hasScore = session.quality_available === true;
    const score = Number(session.quality_score || 0);
    const coverage = Number(session.quality_coverage_pct || 0);
    const breakdown = session.quality_breakdown || [];
    const status = hasScore
      ? (score >= 80 ? 'Strong' : score >= 60 ? 'Watch' : 'Needs attention')
      : 'Not scored';
    const note = hasScore
      ? (session.quality_missing_reason || 'This score is computed from local telemetry spans, token usage, completion markers, tool failures, repeated tool loops, duration, recovery, tool diversity, and edit activity.')
      : (session.quality_missing_reason || 'No quality score is available for this session because reflect did not load enough scored telemetry spans for it.');
    const sessionSignals = [
      ['Status', session.is_completed ? 'completed' : 'not completed'],
      ['Failures', fmt(session.failure_count || session.failures || 0)],
      ['Recovered', fmt(session.recovered_failures || 0)],
      ['Tool Calls', fmt(sessionToolCallTotal(session))],
      [
        'Total Tokens',
        session.token_provenance === 'unavailable'
          ? 'not captured'
          : fmtTokenShort(sessionTokenTotal(session)),
      ],
      ['Evidence Coverage', `${coverage.toFixed(0)}%`],
    ];
    const formatMetricValue = value => {
      if (typeof value === 'number') return Number.isInteger(value) ? fmt(value) : String(Math.round(value * 100) / 100);
      if (typeof value === 'boolean') return value ? 'yes' : 'no';
      if (value === null || value === undefined || value === '') return 'none';
      return String(value);
    };
    const inputEntries = item => {
      const inputs = Array.isArray(item.inputs) ? item.inputs : [];
      if (inputs.length) return inputs.map(input => [input.name || 'input', input.value]);
      const metrics = Object.entries(item.metrics || {});
      return metrics.length ? metrics.map(([key, value]) => [String(key).replace(/_/g, ' '), value]) : [['none', 'none']];
    };
    const renderBreakdownRows = item => {
      const entries = inputEntries(item);
      const rowSpan = entries.length;
      return entries.map(([key, value], index) => `
        <tr>
          ${index === 0 ? `<td class="quality-breakdown-name" rowspan="${rowSpan}">${escHtml(item.name || '')}</td>` : ''}
          ${index === 0 ? `<td class="quality-breakdown-score" rowspan="${rowSpan}">${item.available === false ? 'N/A' : `${Number(item.earned || 0).toFixed(1)} / ${Number(item.max || 0).toFixed(0)}`}</td>` : ''}
          <td class="quality-breakdown-input">${escHtml(key)}</td>
          <td class="quality-breakdown-value">${escHtml(formatMetricValue(value))}</td>
          ${index === 0 ? `<td rowspan="${rowSpan}"><div class="quality-breakdown-summary">${escHtml(item.summary || '')}</div></td>` : ''}
        </tr>
      `).join('');
    };
    const scoredBreakdown = breakdown.filter(item => item.available !== false);
    const breakdownTotal = scoredBreakdown.reduce((sum, item) => sum + Number(item.earned || 0), 0);
    const breakdownMax = scoredBreakdown.reduce((sum, item) => sum + Number(item.max || 0), 0);
    return `<div class="quality-shell">
      <div class="quality-summary">
        <div class="quality-score-card">
          <div class="quality-score-value">${hasScore ? score.toFixed(0) + '%' : '--'}</div>
          <div class="quality-score-label">${escHtml(status)}</div>
        </div>
        <div class="quality-note">
          <div style="font-weight:800;color:var(--text);margin-bottom:8px">Heuristic workflow score · task success is assessed separately</div>
          <div>${escHtml(note)}</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
            ${sessionSignals.map(([label, value]) => `<span class="sb-card-badge">${escHtml(label)}: ${escHtml(value)}</span>`).join('')}
          </div>
        </div>
      </div>
      <div class="panel-title" style="margin-top:2px">Score Breakdown</div>
      ${breakdown.length ? `<div class="quality-breakdown-table-wrap">
        <table class="quality-breakdown-table">
          <thead>
            <tr>
              <th>Rule</th>
              <th style="text-align:right">Score</th>
              <th>Input</th>
              <th>Value</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            ${breakdown.map(item => renderBreakdownRows(item)).join('')}
            <tr class="quality-breakdown-total">
              <td>Total</td>
              <td class="quality-breakdown-score">${breakdownTotal.toFixed(1)} / ${breakdownMax.toFixed(0)} observed</td>
              <td colspan="3">Final displayed score: ${hasScore ? score.toFixed(0) + '%' : '--'} · Evidence coverage: ${coverage.toFixed(0)}%</td>
            </tr>
          </tbody>
        </table>
      </div>` : `<div class="quality-note">No score breakdown is available because this session was not scored from detailed telemetry.</div>`}
      <div class="panel-title" style="margin-top:2px">Heuristic Rules</div>
      <div class="quality-rules">
        ${rules.map(rule => `
          <div class="quality-rule">
            <div class="quality-rule-top">
              <div class="quality-rule-name">${escHtml(rule.name || '')}</div>
              <div class="quality-rule-points">${fmt(rule.points || 0)} pts</div>
            </div>
            <div class="quality-rule-desc">${escHtml(rule.description || '')}</div>
            <div class="quality-rule-signals">${escHtml((rule.signals || []).join(' / '))}</div>
          </div>
        `).join('')}
      </div>
    </div>`;
  }

  function renderFocusedSessionEvidence(session){
    const id = session._linkedEvidenceId;
    if (!id) return '';
    const focus = session.focused_evidence;
    const title = focus?.kind === 'invocation' ? 'Linked tool invocation' : 'Linked evidence';
    const details = focus?.id === id
      ? `<p><strong>${escHtml(focus.label)}</strong>${focus.status ? ` · ${escHtml(focus.status)}` : ''}</p>
        ${focus.input ? `<h4 class="review-panel-title">Captured input</h4><pre class="ledger-diff">${escHtml(focus.input)}</pre>` : ''}
        ${focus.result ? `<h4 class="review-panel-title">Captured result</h4><pre class="ledger-diff">${escHtml(focus.result)}</pre>` : ''}`
      : `<p class="product-section-copy">${session._activityLoaded ? 'This reference is unavailable in captured session detail.' : 'Loading linked evidence…'}</p>`;
    return `<section class="review-panel discovery-evidence"><h3 class="review-panel-title">${title}</h3>${details}</section>`;
  }

  function renderTelemetryCockpit(session){
    const telemetry = session.telemetry;
    const summary = telemetry?.summary || {};
    if (!telemetry || (!(summary.spans || 0) && !(summary.logs || 0))) {
      return `<div class="telemetry-empty">
        <div style="font-size:16px;color:var(--text);font-weight:700;margin-bottom:8px">Telemetry cockpit</div>
        <div style="margin-bottom:14px;line-height:1.6">Load the selected session’s OTLP traces and logs to see a synchronized trace waterfall, live log stream, and correlated session moments.</div>
        ${session.full_id ? `<button class="sb-load-btn" id="sb-load-full" data-sid="${escHtml(session.full_id)}">Load telemetry</button>` : ''}
      </div>`;
    }

    const spans = (telemetry.spans || []).slice(0, 120);
    const logs = (telemetry.logs || []).slice(0, 120);
    const anchorMs = Number(summary.anchor_ns || 0) / 1e6;
    const traceBaseMs = Math.min(
      ...spans.map(span => Number(span.rel_ms || 0)),
      ...logs.map(log => Number(log.rel_ms || 0)),
      0,
    );
    const traceWindowMs = Math.max(
      1,
      ...spans.map(span => (Number(span.rel_ms || 0) - traceBaseMs) + Number(span.duration_ms || 0)),
      ...logs.map(log => Number(log.rel_ms || 0) - traceBaseMs),
    );
    const beats = pickTelemetryMoments(session);
    if (!session._telemetryFocusId && beats.length) {
      session._telemetryFocusId = beats[0]._beatId;
    }
    const activeBeat = beats.find(beat => beat._beatId === session._telemetryFocusId) || beats[0] || null;
    const matchedSpans = activeBeat ? spans.filter(span => telemetryMatchBeat(activeBeat, span, anchorMs)) : [];
    const matchedLogs = activeBeat ? logs.filter(log => telemetryMatchBeat(activeBeat, log, anchorMs)) : [];
    const treeRows = buildTelemetryTreeRows(spans, session, activeBeat, anchorMs);
    const orderedLogs = logs.slice().sort((a, b) => {
      const aActive = activeBeat && telemetryMatchBeat(activeBeat, a, anchorMs) ? 1 : 0;
      const bActive = activeBeat && telemetryMatchBeat(activeBeat, b, anchorMs) ? 1 : 0;
      if (aActive !== bActive) return bActive - aActive;
      return Number(a.rel_ms || 0) - Number(b.rel_ms || 0);
    });
    const rowSpans = treeRows.slice(0, 120);
    const collapsibleKeys = treeRows.filter(row => row.hasChildren).map(row => row.key);
    const collapsedCount = treeRows.filter(row => row.collapsed).length;
    const rulerTicks = [0, .25, .5, .75, 1].map(fraction => ({
      left: fraction * 100,
      label: fmtDur(traceWindowMs * fraction),
    }));

    const summaryCards = [
      { kicker: 'Spans', value: fmt(summary.spans || 0), sub: `${rowSpans.length} rows visible` },
      { kicker: 'Logs', value: fmt(summary.logs || 0), sub: `${logs.length} records loaded` },
      { kicker: 'Errors', value: fmt(summary.errors || 0), sub: `${fmt(summary.warnings || 0)} warnings in trace` },
      { kicker: 'Trace window', value: fmtDur(traceWindowMs), sub: `${fmt(summary.services || 0)} services correlated` },
    ];
    if ((summary.service_names || []).length) {
      summaryCards.push({
        kicker: 'Capture sources',
        value: fmt(summary.service_names.length),
        sub: summary.service_names.map(escHtml).join(', '),
      });
    }
    if ((summary.hook_schema_versions || []).length || (summary.telemetry_sources || []).length) {
      const schemas = (summary.hook_schema_versions || []).map(version => `v${version}`).join(', ');
      const adapters = (summary.provider_adapters || []).join(', ');
      summaryCards.push({
        kicker: 'Hook contract',
        value: schemas || 'legacy',
        sub: `${adapters || (summary.telemetry_sources || []).join(', ') || 'unknown'} · ${fmt(summary.native_linked_spans || 0)} native links`,
      });
    }

    return `
      <div class="telemetry-shell">
        <div class="telemetry-summary">
          ${summaryCards.map(card => `
            <div class="telemetry-stat">
              <div class="telemetry-stat-kicker">${card.kicker}</div>
              <div class="telemetry-stat-value">${card.value}</div>
              <div class="telemetry-stat-sub">${card.sub}</div>
            </div>
          `).join('')}
        </div>
        <div class="telemetry-grid">
          <div class="telemetry-panel">
            <div class="telemetry-panel-title">
              <div class="telemetry-panel-head">
                <span>Trace waterfall</span>
                <span class="telemetry-panel-sub">Jaeger-style waterfall with nested spans aligned to trace start</span>
              </div>
              <div class="telemetry-panel-actions">
                ${collapsedCount ? `<button type="button" class="telemetry-trace-action" data-telemetry-action="expand-all">Expand all</button>` : ''}
                ${collapsibleKeys.length ? `<button type="button" class="telemetry-trace-action" data-telemetry-action="collapse-all">Collapse spans</button>` : ''}
              </div>
            </div>
            <div class="telemetry-ruler">
              <div class="telemetry-column-heads">
                <span class="telemetry-column-head">Service &amp; operation</span>
                <span class="telemetry-column-head">Phase</span>
                <span class="telemetry-column-head">Dur</span>
              </div>
              <div class="telemetry-ruler-track">
                ${rulerTicks.map(tick => `
                  <span class="telemetry-ruler-tick" style="left:${tick.left}%">${escHtml(tick.label)}</span>
                `).join('')}
              </div>
            </div>
            <div class="telemetry-waterfall">
              ${rowSpans.length ? rowSpans.map(row => {
                const span = row.span;
                const relMs = Number(span.rel_ms || 0);
                const durationMs = Number(span.duration_ms || 0);
                const laneStartMs = relMs - traceBaseMs;
                const left = Math.max(0, Math.min(100, (laneStartMs / traceWindowMs) * 100));
                const width = Math.max(2, Math.min(100 - left, (durationMs / traceWindowMs) * 100));
                const active = row.active;
                const title = span.tool_name || span.mcp_tool || span.event || span.name || 'Span';
                const serviceLabel = telemetrySpanServiceLabel(span);
                const startedAt = span.started_at ? fmtWorkflowDate(span.started_at) : '';
                const sub = [serviceLabel, span.trace_id ? `trace ${String(span.trace_id).slice(0, 8)}` : '', startedAt, fmtRelTime(relMs)].filter(Boolean).join(' · ');
                return `
                  <div class="telemetry-span-row${active ? ' active' : ''}">
                    <div class="telemetry-span-main">
                      <div class="telemetry-span-stack${row.hasParent ? ' has-parent' : ''}" style="--tree-depth:${row.depth}"${row.hasChildren ? ` data-span-toggle="${escHtml(row.key)}"` : ''}>
                        ${row.hasChildren
                          ? `<button type="button" class="telemetry-span-toggle" data-span-toggle="${escHtml(row.key)}" data-collapsed="${row.collapsed ? 'true' : 'false'}" aria-label="${row.collapsed ? 'Expand' : 'Collapse'} ${escHtml(title)}">${row.collapsed ? '+' : '−'}</button>`
                          : `<span class="telemetry-span-spacer" aria-hidden="true"></span>`}
                        <div class="telemetry-span-title">${escHtml(title)}</div>
                        <div class="telemetry-span-meta">${escHtml(sub)}</div>
                      </div>
                      <div class="telemetry-span-phase">
                        <span class="telemetry-phase-dot" style="background:${telemetryPhaseColor(span.phase)}"></span>
                        <span>${escHtml(span.phase || 'span')}</span>
                      </div>
                      <div class="telemetry-span-duration">${fmtDur(durationMs || 0)}</div>
                    </div>
                    <div class="telemetry-span-lane">
                      <div class="telemetry-span-start" style="left:${left}%">${escHtml(fmtDur(laneStartMs))}</div>
                      <div class="telemetry-span-track">
                        <div class="telemetry-span-bar" style="left:${left}%;width:${width}%;background:${telemetryPhaseColor(span.phase)}"></div>
                      </div>
                    </div>
                    ${active && span.attrs && Object.keys(span.attrs).length ? `<div style="grid-column:1 / -1;padding:0 14px 10px 14px">${renderTelemetryAttrs(span.attrs)}</div>` : ''}
                  </div>`;
              }).join('') : `<div class="telemetry-empty">No OTLP spans matched this session.</div>`}
            </div>
          </div>
        </div>
        <div class="telemetry-panel telemetry-log-panel">
          <div class="telemetry-panel-title">
            <span>Log dock</span>
            <span class="telemetry-panel-sub">OTLP log records for the selected session, placed below the trace waterfall</span>
          </div>
          <div class="telemetry-log-list">
            ${orderedLogs.length ? orderedLogs.map(log => {
              const active = activeBeat && telemetryMatchBeat(activeBeat, log, anchorMs);
              const meta = [log.service, log.event || log.tool_name || log.mcp_tool || log.mcp_server, log.trace_id ? `trace ${String(log.trace_id).slice(0, 8)}` : ''].filter(Boolean).join(' · ');
              return `
                <div class="telemetry-log${active ? ' active' : ''}">
                  <div class="telemetry-log-top">
                    <span class="telemetry-log-severity" data-severity="${escHtml(log.severity || 'TRACE')}">${escHtml(log.severity || 'TRACE')}</span>
                    <span class="telemetry-log-time">${fmtRelTime(Number(log.rel_ms || 0))}</span>
                    ${meta ? `<span class="telemetry-log-meta">${escHtml(meta)}</span>` : ''}
                  </div>
                  <div class="telemetry-log-body">${escHtml(log.body || 'No log body')}</div>
                  ${renderTelemetryAttrs(log.attrs)}
                </div>`;
            }).join('') : `<div class="telemetry-empty">No OTLP logs matched this session.</div>`}
          </div>
        </div>
      </div>`;
  }

  function getEstimatedSessionTokens(session){
    if (session?.token_provenance !== 'estimated_cursor_transcript') return null;
    return {input: session.input_tokens ?? 0, output: session.output_tokens ?? 0};
  }

  function tryLoadFullDetail(sessionId, btn){
    if (!dashboardDocumentActive) return;
    const idx = sessions.findIndex(s => (s.full_id || s.id) === sessionId);
    const requestedSession = idx >= 0 ? sessions[idx] : null;
    const requestRevision = D._sessionScopeRevision || 0;
    const requestToken = {};
    const resolveIndex = () => sessions.findIndex(item => (item.full_id || item.id) === sessionId && item._detailRequest === requestToken);
    if (idx >= 0) {
      if (sessions[idx]._loadingDetail) return;
      delete sessions[idx]._refreshDetailAfterLoad;
      sessions[idx]._loadingDetail = true;
      sessions[idx]._detailRequest = requestToken;
      sessions[idx]._detailLoadError = '';
      sessions[idx]._detailNotFound = false;
    }
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Loading…';
    }
    const controller = new AbortController();
    // Cold session reads can exceed 30 seconds while the report worker starts.
    // Keep the request bounded without discarding a successful slow response.
    const timeout = window.setTimeout(() => controller.abort(), 90000);
    const evidenceId = requestedSession?._detailTab !== 'conversation' && currentParams().get('session') === sessionId ? currentParams().get('evidence') : '';
    const initialDetail = idx >= 0 && !evidenceId ? sessions[idx]._initialDetail : null;
    if (idx >= 0) delete sessions[idx]._initialDetail;
    const reader = !evidenceId && requestedSession && wantsReader(requestedSession);
    const url = '/api/session/' + encodeURIComponent(sessionId)
      + (evidenceId ? '?evidence=' + encodeURIComponent(evidenceId)
        : reader ? '?reader_offset=' + (requestedSession._readerOffset || 0) : '');
    async function readDetail(){
      if (initialDetail) return {ok:true, status:200, json:async () => initialDetail};
      for (let attempt = 0; ; attempt++) {
        const response = await reportReadResponse(url, {signal:controller.signal, cache:'no-store'});
        if (response.status !== 503) return response;
        const state = await response.json();
        if (state.state === 'preparing') throw new Error('Session details are refreshing. Retry after refresh completes.');
        if (state.state !== 'busy') throw new Error('Session details could not be loaded. Please retry.');
        if (attempt >= 3) throw new Error('Reflect is busy loading other sessions. Please retry.');
        await new Promise(resolve => window.setTimeout(resolve, 2000));
        if (controller.signal.aborted) throw new DOMException('Timed out', 'AbortError');
        if (!dashboardDocumentActive || resolveIndex() !== selectedIdx
            || requestRevision !== (D._sessionScopeRevision || 0)) return null;
      }
    }
    return readDetail()
      .then(async r => {
        if (!r) return null;
        if (r.status === 404) {
          const error = new Error('Session not found in captured telemetry.');
          error.name = 'SessionNotFound';
          throw error;
        }
        if (!r.ok) throw new Error('Session details could not be loaded. Please retry.');
        return r.json();
      })
      .then(data => {
        if (!data) return;
        const idx = resolveIndex();
        if (!dashboardDocumentActive || idx < 0 || requestRevision !== (D._sessionScopeRevision || 0)) return;
        const events = data.events || data.conversation || [];
        const telemetry = data.telemetry || null;
        const toolInventory = data.tool_inventory || null;
        if (idx >= 0) {
          for (const key of ['agent', 'title', 'native_title', 'first_prompt', 'started_at']) {
            if (data.session?.[key]) sessions[idx][key] = data.session[key];
          }
          const conv = normalizeLoadedConversation(events);
          const target = sessions[idx];
          if (data.reader) {
            const moved = target._readerPage && target._readerPage.offset !== data.reader.offset;
            target._readerPage = {...data.reader, events:conv};
            target._readerOffset = data.reader.offset;
            target.conversation = conv;
            target._activityLoaded = true;
            target._loadingDetail = false;
            if (moved && idx === selectedIdx) renderSessionDetail(target);
            else renderLoadedSession(idx);
            return;
          }
          if (reader) {
            target._readerUnavailable = true;
            delete target._readerPage;
          }
          target._evidenceConversation = conv;
          sessions[idx].conversation = conv;
          if (telemetry) sessions[idx].telemetry = telemetry;
          if (evidenceId) sessions[idx].focused_evidence = data.focused_evidence || null;
          if (toolInventory) sessions[idx].tool_inventory = toolInventory;
          sessions[idx].file_activity = data.file_activity || null;
          sessions[idx].derived_state = data.derived_state || 'ready';
          sessions[idx].usage_state = data.usage_state || sessions[idx].derived_state;
          sessions[idx].analysis_pending_reason = data.analysis_pending_reason || '';
          if (sessions[idx].derived_state === 'preparing') markNavigationCached();
          sessions[idx]._retainedUsage = sessions[idx].usage_state !== 'ready' && Boolean(sessions[idx]._usageLoadedAt);
          for (const key of ['measurements','git_activity','pricing_coverage','cost_scope','total_cost_usd','insights','assessments']) {
            const assessment = ['insights','assessments'].includes(key);
            const state = assessment ? sessions[idx].derived_state : sessions[idx].usage_state;
            if (state === 'ready' && Object.hasOwn(data, key)) sessions[idx][key] = data[key];
            else if (assessment || !sessions[idx]._retainedUsage) delete sessions[idx][key];
          }
          if (sessions[idx].usage_state === 'ready') sessions[idx]._usageLoadedAt = data.snapshot_completed_at || new Date().toISOString();
          sessions[idx]._activityLoaded = true;
          sessions[idx]._fullLoaded = sessions[idx].derived_state === 'ready';
          sessions[idx]._loadingDetail = false;
          if (data.token_usage && sessions[idx].usage_state === 'ready') {
            sessions[idx].input_tokens = data.token_usage.input_tokens;
            sessions[idx].output_tokens = data.token_usage.output_tokens;
            sessions[idx].token_provenance = data.token_usage.provenance;
            sessions[idx].token_estimate_algorithm = data.token_usage.algorithm;
          }
          renderLoadedSession(idx);
        } else if (btn) {
          btn.textContent = 'No conversation data for this session';
        }
      })
      .catch(err => {
        const idx = resolveIndex();
        if (!dashboardDocumentActive || requestRevision !== (D._sessionScopeRevision || 0)) return;
        if (idx >= 0) {
          sessions[idx]._loadingDetail = false;
          sessions[idx]._detailNotFound = err.name === 'SessionNotFound';
          sessions[idx]._detailLoadError = err.name === 'AbortError'
            ? 'Session details took too long to load. Please retry.'
            : err.message || 'Session details could not be loaded. Please retry.';
          renderLoadedSession(idx);
        }
        if (btn) {
          btn.disabled = false;
          btn.textContent = 'Retry details';
        }
      })
      .finally(() => {
        window.clearTimeout(timeout);
        const idx = resolveIndex();
        if (requestedSession?._detailRequest === requestToken) requestedSession._loadingDetail = false;
        if (idx >= 0 && requestRevision !== (D._sessionScopeRevision || 0)) sessions[idx]._refreshDetailAfterLoad = true;
        if (dashboardDocumentActive && idx >= 0 && sessions[idx]._refreshDetailAfterLoad) {
          delete sessions[idx]._refreshDetailAfterLoad;
          sessions[idx]._activityLoaded = false;
          sessions[idx]._fullLoaded = false;
          if (idx === selectedIdx) tryLoadFullDetail(sessionId, null);
        }
      });
  }

  function wantsReader(session){
    return !session._readerUnavailable && (session._detailTab || 'conversation') === 'conversation'
      && session._conversationMode !== 'full';
  }

  function renderLoadedSession(idx){
    if (!dashboardDocumentActive || idx !== selectedIdx) return;
    const detail = document.getElementById('sb-detail');
    const scrollTop = detail?.querySelector('.sb-detail-body')?.scrollTop || 0;
    const search = detail?.querySelector('.conversation-search');
    const selection = search && document.activeElement === search ? [search.selectionStart, search.selectionEnd] : null;
    renderSessionDetail(sessions[idx], {keepPosition:true});
    if (selection) {
      const input = detail.querySelector('.conversation-search');
      input?.focus({preventScroll:true});
      input?.setSelectionRange(...selection);
    }
    const scroller = detail?.querySelector('.sb-detail-body');
    if (scroller) scroller.scrollTop = scrollTop;
  }

  function markNavigationCached(){
    if (!D._unpublishedNavigation) D._navigationFromCache = true;
    listHead.textContent = D._unpublishedNavigation
      ? 'Session list is preparing' : `Cached sessions · ${navigationSnapshotLabel()}`;
  }

  document.addEventListener('reflect-snapshot-published', event => {
    if (!dashboardDocumentActive) return;
    // The first status poll establishes the baseline for an already loading link.
    if (event.detail?.initial && selectedIdx !== null && sessions[selectedIdx]?._loadingDetail
        && !D._navigationFromCache) return;
    D._sessionScopeRevision = (D._sessionScopeRevision || 0) + 1;
    if (document.getElementById('tab-sessions')?.classList.contains('active')) refreshSessionNavigation();
    if (!document.getElementById('tab-sessions')?.classList.contains('active') || selectedIdx === null) return;
    event.preventDefault();
    markNavigationCached();
    for (const session of sessions) {
      delete session._readerUnavailable;
      delete session._readerPage;
      delete session._evidenceConversation;
      session._activityLoaded = false;
      session._fullLoaded = false;
      session._detailLoadError = '';
      session._detailNotFound = false;
      if (session._loadingDetail) session._refreshDetailAfterLoad = true;
    }
    const selected = sessions[selectedIdx];
    tryLoadFullDetail(selected.full_id || selected.id, null);
  });
  window.addEventListener('pageshow', event => {
    if (!event.persisted || !dashboardDocumentActive || selectedIdx === null) return;
    const selected = sessions[selectedIdx];
    if (selected._refreshDetailAfterLoad) tryLoadFullDetail(selected.full_id || selected.id, null);
  });

  document.addEventListener('dashboard-route-changed', () => syncSessionRoute());
  syncSessionRoute();
  if (!document.getElementById('tab-sessions').classList.contains('active')) renderSessionList();
})();
