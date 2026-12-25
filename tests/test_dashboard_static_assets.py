"""Regression checks for static dashboard assets."""

import json
import re
import runpy
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_HTML_FILES = (
    REPO_ROOT / "src/reflect/data/index.html",
    REPO_ROOT / "docs/report.html",
)
PUBLIC_HTML_FILES = (*DASHBOARD_HTML_FILES, REPO_ROOT / "docs/index.html")


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_does_not_send_local_report_navigation_to_analytics(path: Path):
    text = path.read_text(encoding="utf-8")
    for tracking_marker in ("googletagmanager.com", "google-analytics.com", "gtag(", "dataLayer"):
        assert tracking_marker not in text


@pytest.mark.parametrize("path", PUBLIC_HTML_FILES)
def test_public_metadata_matches_supported_operating_systems(path: Path):
    text = path.read_text(encoding="utf-8")

    assert '"operatingSystem": "macOS, Linux"' in text
    assert '"operatingSystem": "macOS, Linux, Windows"' not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_uses_larger_font_baseline(path: Path):
    text = path.read_text(encoding="utf-8")

    assert re.search(r"body\s*\{[^}]*font-size\s*:\s*16px\s*;", text), (
        f"Expected body font-size: 16px in {path}"
    )
    assert re.search(r"body\s*\{[^}]*line-height\s*:\s*1\.6\s*;", text), (
        f"Expected body line-height: 1.6 in {path}"
    )
    assert re.search(r"\.header-meta\s*\{[^}]*font-size\s*:\s*13px\s*;", text), (
        f"Expected .header-meta font-size: 13px in {path}"
    )
    assert '.nav-label{' in text
    assert 'class="app-rail"' in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_surfaces_cost_controls(path: Path):
    text = path.read_text(encoding="utf-8")

    assert '<option value="cost">Most cost</option>' in text
    assert 'id="cost-stats"' in text
    assert 'id="model-cost-share"' in text
    assert "fmtCost" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_requests_bounded_background_refresh(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "DASHBOARD_REFRESH_MIN_INTERVAL_MS = 10000" in text
    assert "fetch('/api/refresh'" not in text
    assert "document.addEventListener('visibilitychange'" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_links_bad_report_state_to_public_home(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'href="https://reflect.o11y.dev/"' in text
    assert "window.location.replace(publicHome)" in text
    assert "currentPublicUrl !== publicHome" in text
    assert 'href="showcase.html"' not in text
    assert "window.location.replace('showcase.html')" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_hides_demo_badge_for_local_api_reports(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="demo-badge"' in text
    assert "isLocalApiReport" in text
    assert "demoBadge.hidden = true" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_shows_branded_loader_during_report_fetch(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="report-loader"' in text
    assert 'class="loader-mark"' in text
    assert "function showReportLoader(message)" in text
    assert "function hideReportLoader()" in text
    assert "showReportLoader();" in text
    assert "hideReportLoader();" in text
    assert "loader.hidden = true" in text
    assert ".report-loader[hidden]" in text
    assert "AbortController" in text
    assert "animation:loader-float" in text
    assert "animation:loader-spin" not in text
    assert "filter:drop-shadow(0 0 28px rgba(242,138,26,.34))" in text
    assert "box-shadow:0 0 28px rgba(242,138,26,.62)" in text
    assert "top:60%" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_surfaces_background_refresh_progress(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="preparation-status"' in text
    assert 'id="preparation-status-kicker"' in text
    assert 'id="preparation-status-copy"' in text
    assert 'id="preparation-status-detail"' in text
    assert text.count('class="preparation-status-bar"') == 5
    header = text[text.index("<header>") : text.index("</header>")]
    assert 'id="preparation-status"' in header
    assert "position:fixed;top:68px" not in text
    assert "function pollPreparationStatus()" in text
    assert "fetch('/api/status'" in text
    assert "opening_store: 1" in text
    assert "ingesting_sessions: 3" in text
    assert "normalizing: 3" in text
    assert "updating_canonical_state: 4" in text
    assert "refreshing_improvements: 5" in text
    assert "preparation.message || 'Refreshing local telemetry…'" in text
    assert "'Refresh complete. Updating displayed results…'" in text
    assert "`Step ${phase || 1} of 5`" in text
    assert "Usage available · analysis pending" in text
    assert "payload.publication.generation" in text
    assert "animation:preparation-sweep" in text
    assert "@media(prefers-reduced-motion:reduce)" in text
    polling = text[
        text.index("async function pollPreparationStatus(){") :
        text.index("function startPreparationStatusPolling(){")
    ]
    assert "reflect-snapshot-published" in polling
    assert "window.location.reload()" not in polling
    assert "startPreparationStatusPolling();" in text
    assert "'Loaded ' + new Date().toLocaleString()" in text
    assert "Telemetry capture is paused. Refresh to reclaim processed segments." in text
    assert "Raw OTLP storage is ${Math.round(ratio * 100)}% full" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_uses_one_scope_toolbar_and_full_width_session_detail(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="dashboard-scope"' in text
    assert '<details class="section-filters" id="section-filters">' in text
    assert 'id="section-explore-nav"' in text
    assert text.count('class="explore-link"') == 4
    assert ".section-subnav{display:grid;grid-template-columns:minmax(0,1fr)" in text
    assert 'id="session-table-view"' in text
    assert 'id="session-detail-view"' in text
    assert 'id="session-return"' in text
    for removed in ('session-rail', 'filter-rail', 'global-filter-meta'):
        assert f'id="{removed}"' not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_semantic_graph_exposes_workspace_relationship_mode(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="semantic-graph-mode"' in text
    assert '<option value="workspace">Same workspace</option>' in text
    assert "function workspaceSessionIds(sessionId)" in text
    assert "edge.kind !== 'ran_in_workspace'" in text
    assert "function useGraphData(nextGraph, selectedSession = '')" in text
    assert "url.searchParams.set('session', selectedSession)" in text
    assert "Loading every session in this canonical workspace" in text
    assert "edge.kind !== 'ran_session'" in text
    assert "connected through the same canonical workspace" in text
    assert "Workspace:.29" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_session_filters_reload_sql_reports(path: Path):
    text = path.read_text(encoding="utf-8")
    match = re.search(r"function scheduleDashboardReload\(\)\{(.*?)\n  \}", text, re.S)

    assert match is not None
    assert "if (!reportSupportsServerFiltering()) return false;" in match.group(1)
    assert "presentNavigationStatus('loading', 'Loading matching sessions…');" in match.group(1)
    assert "refreshSessionNavigation()" in match.group(1)
    assert "window.location.reload()" not in match.group(1)
    assert "return true;" in match.group(1)


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_session_filters_use_server_scoped_sql_payloads(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "function currentScope()" not in text
    assert "function useLocalFilterAggregates()" not in text
    assert "function renderFilteredDashboardSurfaces()" not in text
    assert "visibleSessions()" not in text
    assert "function incrementCounter(" not in text
    assert "function sortedCounter(" not in text
    assert "let dashboardSelectedSessionId = currentParams().get('session') || '';" in text
    assert "selectedSessionId: dashboardSelectedSessionId" in text
    assert "'/api/session-comparisons'" in text
    assert "'/api/session-comparison-cohorts?'" in text
    assert 'renderResourceComparison(data)' in text
    assert 'In/Event' not in text
    assert "const usageTab = sqlTab('usage');" in text
    assert "usageTab.models_by_count || sqlTab('models').models_by_count || {}" in text
    assert "usageTab.events_by_type || sqlTab('activity').events_by_type || {}" in text
    assert "usageTab.total_input_tokens || 0" in text
    assert "sqlTab('graph').graph_tool_transitions || []" in text
    assert "sqlTab('graph').graph_dep" in text
    assert "Cost Basis" in text
    assert "Pricing Source" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_builds_agent_filters_from_data_without_allowlist(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "addSessionFilters(payload.sessions || [])" in text
    assert "for (const agent of [...availableAgents].sort())" in text
    assert "preferredAgents" not in text
    assert "AGENT_COLORS" not in text
    assert "function colorForAgent(agent)" in text
    assert "function formatAgentLabel(agent)" in text
    assert "function agentIconSvg(agent)" in text
    assert "agentTab.agent_comparison || []" in text
    assert "Object.keys(sqlTab('models').models_by_count || {})" in text
    assert "publishedSessionTotal ?? matchingCount" in text
    assert "fetch(reportUrlWithCurrentFilters()" in text
    assert "['q','agents','agent','model','status','range','session','tab','view']" in text
    assert "if (scheduleDashboardReload()) return;" in text
    assert "urlParams.delete('session');" in text
    assert "selectedIdx = filtered[0]._idx;" not in text
    assert "pill.innerHTML =" in text
    assert "${escHtml(formatAgentLabel(session.agent))}" in text
    assert "const agentName = formatAgentLabel(session.agent);" in text
    assert "${escHtml(agentName)}" in text
    assert "s.agent.charAt(0).toUpperCase()" not in text
    assert "session.agent.charAt(0).toUpperCase()" not in text
    assert "['claude','copilot','gemini','cursor'].filter" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_tools_tab_spaces_event_distribution_from_top_widgets(path: Path):
    text = path.read_text(encoding="utf-8")

    assert ".tools-summary-grid{" in text
    assert "margin-bottom:18px" in text
    assert '<div class="tools-summary-grid">' in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_grids_and_subagent_table_stay_inside_report_content(path: Path):
    text = path.read_text(encoding="utf-8")

    assert ".cols-2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))" in text
    assert re.search(r"\.panel\s*\{[^}]*min-width\s*:\s*0\s*;", text)
    assert "#subagent-effectiveness{min-width:0;overflow-x:auto" in text
    assert "#subagent-effectiveness .data-table{min-width:340px;table-layout:fixed}" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_agent_tool_network_supports_sql_graph_value_shapes(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "const raw = node && (node.size ?? node.value ?? node.count ?? node.events ?? 0);" in text
    assert "const label = server.id ?? server.server ?? '';" in text
    assert "const count = server.events ?? server.count ?? server.value ?? 0;" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_session_detail_restructures_quality_and_telemetry_as_product_views(path: Path):
    text = path.read_text(encoding="utf-8")

    assert re.search(r'data-tab="summary"[^>]*>Summary</button>', text)
    assert re.search(r'data-tab="conversation"[^>]*>Conversation</button>', text)
    assert 'data-tab="execution">Execution</button>' in text
    assert 'data-tab="changes">Changes</button>' in text
    assert 'data-tab="evidence">Evidence</button>' in text
    assert 'data-tab="quality">Quality</button>' not in text
    assert 'data-tab="telemetry">Telemetry</button>' not in text
    assert "function renderQualityPanel(session)" in text
    assert "function renderSessionChangesPanel(session)" in text
    assert "D.quality_rules || []" in text
    assert "Score Breakdown" in text
    assert "quality_breakdown" in text
    assert "quality-breakdown-table" in text
    assert "item.inputs" in text
    assert "renderBreakdownRows" in text
    assert "rowspan=" in text
    assert "<th>Input</th>" in text
    assert "<th>Value</th>" in text
    assert "Final displayed score" in text
    assert "Evidence Coverage" in text
    assert "item.available === false ? 'N/A'" in text
    assert "breakdown.filter(item => item.available !== false)" in text
    assert "No score" in text
    assert "Heuristic Rules" in text
    assert "Heuristic workflow score · task success is assessed separately" in text
    assert "SQL summary heuristic" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_wires_sql_data_tab_surfaces(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'data-explore-view="context">Context &amp; system</button>' in text
    assert 'id="tab-explore-context"' in text
    assert 'id="sql-specs-panel"' in text
    assert "Task Contracts" in text
    assert "item.exposure_count" in text
    assert 'id="sql-memory-panel"' in text
    assert 'id="sql-privacy-panel"' in text
    assert 'id="sql-exports-panel"' in text
    assert "const sessionId = viewName === 'context' ? '' :" in text
    assert "function renderSqlTabPayloads()" in text
    assert "const tabs = (D.sqlite && D.sqlite.tabs) || {};" in text
    assert "tabs.specs" in text
    assert "tabs.memory" in text
    assert "tabs.privacy" in text
    assert "tabs.exports" in text
    assert text.index('id="tab-explore-context"') < text.index('id="rule-registry"')
    assert "Improvement Rules create durable findings" in text
    assert "SQLite Store" not in text
    assert "SQL Sessions" not in text
    assert "Top SQL" not in text
    assert "No SQL rows yet" not in text
    assert "SQL-backed report data" not in text
    assert "SQL Report Store" not in text
    assert "Comparison Snapshot" not in text
    assert "renderOverviewComparisonSummary" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_explains_rules_workflow_changes_and_session_provenance(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="rule-registry"' in text
    assert "'/api/rules'" in text
    assert "BaseImprovementRule" in text
    assert "RuleRegistry" in text
    assert "DEFAULT_RULE_REGISTRY" in text
    assert "Session Rules score one session" in text
    assert 'data-ledger-action="evidence"' in text
    assert "/api/findings/${encodeURIComponent(observationId)}/evidence" in text
    assert "This observation has no workflow session ledger." not in text
    assert "Source Evidence" in text
    assert "Captured References" in text
    assert "References · All Time" in text
    assert "After Activation" in text
    assert "Review Agent Draft & Diff" in text
    assert "Review Blueprint & Diff" in text
    assert "Rule blueprint" in text
    assert "Agent-authored draft" in text
    assert "Imported skill" in text
    assert "suggested_artifact" in text
    assert "2. Review file changes" in text
    assert "Edit workflow draft" in text
    assert 'id="workflow-project-root"' in text
    assert "Choose a Project Folder" in text
    assert "Selected Project Folder" in text
    assert "Preview project" in text
    assert 'id="workflow-type-filter"' in text
    assert 'id="workflow-status-filter"' in text
    assert '<option value="reviewable">Current suggestions &amp; active</option>' in text
    assert "workflowParams.get('workflow_status') || 'reviewable'" in text
    assert "reviewableWorkflowStates.has(String(item.status || 'pending'))" in text
    assert "String(reviewableWorkflows.length)" in text
    assert "not a Git or filesystem lock" in text
    assert "What this workflow helps with" in text
    assert "Proposed benefit; this is not a measured outcome." in text
    assert 'aria-label="Workflow approval summary"' in text
    assert "1. Choose project" in text
    assert "Linked to source evidence" in text
    assert "Different from source evidence" in text
    assert "Only the selected project will be changed" in text
    assert "content.source?.rule_id" in text
    assert "content.behavior_type" in text
    assert "workflow_type" in text
    assert 'class="review-kpi-strip"' in text
    assert 'class="review-grid workflow-enable-layout"' in text
    assert 'class="ledger-action-spacer"' in text
    assert "/api/workflows/${encodeURIComponent(candidateId)}/evidence" in text
    assert "function sessionInspectionUrl(session)" in text
    assert "data-related-session-link" in text
    assert "url.searchParams.set('tab', 'sessions')" in text
    assert "url.searchParams.set('session', session.session_id || '')" in text
    assert "supporting_observation_count" in text
    assert "Evidence Patterns" in text
    assert "finding_total_count" in text
    assert "skill_total_count" in text
    assert "registry entries" in text
    assert "item.affected_session_count || 0" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_activity_widgets_live_on_explore_usage_view(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'data-tab="explore"><svg' in text
    assert 'data-explore-view="usage" aria-current="page">Usage &amp; delivery</button>' in text
    assert 'data-tab="activity"' not in text
    assert 'id="tab-activity"' not in text
    assert 'id="hm-grid"' in text
    assert 'id="hour-bars"' in text
    assert 'id="weekly-trends-table"' in text
    scope = text.split("function updateDashboardViewScope(tabName)", 1)[1].split("}[tabName]", 1)[0]
    product_tabs = re.findall(r'id="tab-button-([a-z]+)"', text)
    assert "delivery" in product_tabs
    for tab in product_tabs:
        assert re.search(rf"^ +{tab}: \[", scope, re.M), f"Missing sidebar scope for {tab}"
    assert "const PRODUCT_TABS = new Set(['sessions','inbox','workflows','skills','impact','delivery','explore'])" in text
    assert "LEGACY_TAB_LOCATIONS" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_uses_product_navigation_and_durable_improvement_surfaces(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'data-tab="sessions"><svg' in text
    assert 'data-tab="inbox"><svg' in text
    assert 'data-tab="workflows"><svg' in text
    assert 'data-tab="skills"><svg' in text
    assert 'data-tab="impact"><svg' in text
    assert 'data-tab="explore"><svg' in text
    assert 'data-tab="observations"' not in text
    assert 'data-tab="compare"' not in text
    assert 'data-tab="overview"' not in text
    assert 'id="tab-impact"' in text
    assert 'id="tab-inbox"' in text
    assert 'id="tab-skills"' in text
    assert 'id="tab-explore-usage"' in text
    assert 'id="tab-explore-tools"' in text
    assert 'id="tab-explore-graph"' in text
    assert 'id="tab-explore-context"' in text
    assert 'id="finding-ledger"' in text
    assert 'id="workflow-ledger"' in text
    assert 'id="loop-ledger"' in text
    assert 'id="skill-registry"' in text
    assert 'id="skill-registry-section"' in text
    assert 'id="measurement-ledger"' in text
    assert "Supporting telemetry analysis" not in text
    assert 'id="obs-hero-grid"' not in text
    assert 'id="obs-signals"' not in text
    assert 'id="obs-next-moves"' not in text
    assert "'/api/findings?view=inbox'" in text
    assert "'/api/workflows'" in text
    assert "'/api/loops'" in text
    assert "function sortObservedLoops(items)" in text
    assert "const kindRank = {agent_native:0, stalled:1, productive:2}" in text
    assert 'data-inbox-view="findings"' in text
    assert 'data-inbox-view="loops"' in text
    assert "ready to review and build" in text
    assert "params.set('inbox_view', view)" in text
    assert "workflow_view" not in text
    assert 'data-ledger-action="open-workflow"' in text
    assert 'data-ledger-action="review-loop"' in text
    assert "Reflect monitors comparable future task executions in Impact" in text
    assert "'/api/skills?limit=500&include_stale=true'" in text
    assert "'/api/impact'" in text
    assert "new URL(`/api/explore/${encodeURIComponent(viewName)}`" in text
    assert "Loading command and tool patterns..." in text
    assert "mcpTab.mcp_server_status_known || {}" in text
    assert "`${known.toLocaleString()}/${calls.toLocaleString()} captured`" in text
    assert '<th style="text-align:right">Outcome</th>' in text
    assert "const exploreViewStates = new Map([['usage', 'ready']])" in text
    assert "panel.setAttribute('aria-busy', loading ? 'true' : 'false')" in text
    assert "This view updates automatically." in text
    for view in ("usage", "tools", "graph", "context"):
        assert f'id="{view}-view-status" role="status" aria-live="polite"' in text
    assert "/api/improvements" not in text
    assert "/api/measurements" not in text
    assert "/api/tabs/" not in text
    assert "LEGACY_TAB_LOCATIONS" not in text
    assert "params.set('view', activeExploreView)" in text
    assert "params.delete('view')" in text
    assert "groupImpactMeasurements(measurements)" in text
    assert 'data-ledger-action="review-impact-sessions"' in text
    assert "View Compared Tasks" in text
    assert "function formatImpactSessionValue(metricName, value, item = {})" in text
    assert "formatImpactSessionValue(ledger.metric_name, item.metric_value, item)" in text
    assert "evidence_count:0" not in text
    assert "No unverified change" in text
    assert "Procedure followed" in text
    assert "Selected post-activation tasks with metric coverage" in text
    assert "workflow_adherence:{goal:'Preserve the Proven Procedure'" in text
    assert "minimum_after_execution_units" in text
    assert "const evidenceId = session.execution_unit_id || session.session_id" in text
    assert "function impactTrendPresentation(item, previous, metric)" in text
    assert "function impactMeasurementState(item)" in text
    assert "measurementState === 'not_measurable'" in text
    assert "item.cohort?.measurement_reasons" in text
    assert "Post-activation comparison sample:" in text
    assert "Historical Baseline Unavailable" in text
    assert "Guidance exposure: unknown" in text
    assert "Observed cohort differences do not establish that the workflow caused the change." in text
    assert "metric?.direction || 'lower_is_better'" in text
    assert "direction:'higher_is_better'" in text
    assert "Needs Attention vs Baseline" in text
    assert "Improving${amount} since last check" in text
    assert "The observed value improved${trendAmount} since the previous check." in text
    assert "regressedButImproving ? 'Review Progress'" in text
    assert 'data-trend="${escHtml(trend?.kind || \'unknown\')}"' in text
    assert "function impactProgressGraph(history, metric)" in text
    assert "const baselineSnapshot = latestSnapshot?.before_value" in text
    assert "Progress across ${fmt(checks.length)} impact" in text
    assert "const progressGraph = impactProgressGraph(history, metric)" in text
    assert "${progressGraph}" in text
    assert 'id="ledger-dialog"' in text
    assert 'data-ledger-action="evidence"' in text
    assert 'data-ledger-action="review-loop"' in text
    assert 'data-ledger-action="review-skill"' in text
    assert 'data-ledger-action="review-workflow"' in text
    assert "showLoopReview(trigger.dataset.loopId || '')" in text
    assert "showSkillReview(trigger.dataset.skillId || '')" in text
    assert "showWorkflowReview(candidateId)" in text
    assert 'id="workflow-name"' in text
    assert 'data-ledger-action="use-unique-name"' in text
    assert "content.slug = String(document.getElementById('workflow-name')" in text
    assert "Save the renamed draft and review its updated target path before applying." in text
    assert "submitSessionFeedback(sessionId, outcome, button)" in text
    assert 'data-session-feedback="no-change-correct"' in text
    assert "trigger.textContent = 'Enabling…'" in text
    assert "Enable workflow" in text
    assert 'data-evidence-ready="${evidenceReady ? \'true\' : \'false\'}"' in text
    assert "No comparable task evidence supports this workflow yet." in text
    assert "trigger.textContent = trigger.dataset.idleLabel || 'Enable workflow'" in text
    assert "function sessionTokenTotal(session, estimatedTokens = null)" in text
    assert "function sessionCostPresentation(session, estimatedTokens = null)" in text
    assert "Tokens not captured" in text
    assert "Model not captured" in text
    assert "Price unresolved" in text
    assert "function sessionToolCallTotal(session)" in text
    assert "['Tool Calls', fmt(sessionToolCallTotal(session))]" in text
    assert "session.token_provenance === 'unavailable'" in text
    assert "? 'not captured'" in text
    assert ": fmtTokenShort(sessionTokenTotal(session))" in text
    assert "['Evidence Coverage', `${coverage.toFixed(0)}%`]" in text
    assert "scope?.kind === 'event_window' ? scope.date_from : report.first_event_ts" in text
    assert "comparable tasks. Only the selected project will be changed." in text
    assert "create:'New file'" in text
    assert "2. Review file changes" in text
    assert "Review &amp; Roll Back" in text
    assert "const defaultProductTab =" in text
    assert "(IMPROVEMENT_DATA.workflows || []).length" in text
    assert "(IMPROVEMENT_DATA.skills || []).length" in text
    assert "? 'skills'" in text

    sessions_panel = text[text.index('id="tab-sessions"'):text.index('id="tab-explore-usage"')]
    usage_panel = text[text.index('id="tab-explore-usage"'):text.index('id="tab-impact"')]
    impact_panel = text[text.index('id="tab-impact"'):text.index('id="tab-workflows"')]
    assert 'id="cmp-a"' in sessions_panel
    assert 'id="cohort-comparison-panel"' in usage_panel
    assert 'id="measurement-ledger"' in impact_panel
    assert 'id="cmp-a"' not in impact_panel
    assert 'id="cohort-comparison-panel"' not in impact_panel


def test_dashboard_report_copy_matches_canonical_asset():
    render_dashboard = runpy.run_path(REPO_ROOT / "scripts/build_dashboard.py")[
        "render_dashboard"
    ]

    source, served = DASHBOARD_HTML_FILES

    assert served.read_bytes() == source.read_bytes()
    assert source.read_text(encoding="utf-8") == render_dashboard()


def test_browser_request_versions_are_generated_from_the_backend_contract(tmp_path, monkeypatch):
    render = runpy.run_path(REPO_ROOT / 'scripts/build_dashboard.py')['render_dashboard']
    backend = tmp_path / 'src/reflect/backend_client.py'
    backend.parent.mkdir(parents=True)
    backend.write_text('API_VERSION = 481\n')
    monkeypatch.setitem(render.__globals__, 'REPO_ROOT', tmp_path)
    html = render()
    versions = set(re.findall(r"'X-Reflect-API-Version'\s*:\s*'(\d+)'", html))
    assert versions == {'481'}


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_workflows_and_skills_use_evidence_tables(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'class="workflow-list" id="workflow-ledger"' in text
    assert 'class="workflow-list" id="skill-registry"' in text
    assert 'id="skill-search" type="search"' in text
    assert 'id="skill-filter-summary" aria-live="polite"' in text
    assert "function skillMatchesSearch(skill, query)" in text
    assert "params.set('skill_q', query)" in text
    assert "'/api/skills?limit=500&include_stale=true'" in text
    assert "function renderWorkflowSteps(steps, {limit = 0, compact = false} = {})" in text
    assert 'class="workflow-step-number" aria-hidden="true"' in text
    assert "renderWorkflowSteps(content.steps)" in text
    assert "renderWorkflowSteps(steps)" in text
    assert 'class="analysis-table"' in text
    assert 'data-ledger-action="toggle-analysis-row"' in text
    assert '<dl class="tile-metric-grid">' in text
    assert 'class="skill-detail-grid"' in text
    assert 'class="tile-card-title"' in text
    assert "touch-action:manipulation" in text
    assert "function skillAvailabilityPresentation(skill, installations = null)" in text
    assert "Available in Codex" in text
    assert "Available in workspace" in text
    assert "Telemetry only" in text
    assert "Available to other agents" in text
    assert "Registry history and observed usage do not install a skill." in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_does_not_keep_replaced_conversation_or_telemetry_rails(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "function getEventBadge(" not in text
    assert "function getEventBodyLabel(" not in text
    assert "function buildTelemetryBeatRail(" not in text
    assert "function buildSessionObservationMarkers(" not in text
    assert "function replaceChart(" not in text
    assert ".telemetry-beat-row{" not in text
    assert ".telemetry-observation{" not in text
    assert ".carousel-outer{" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_usage_separates_source_provenance_from_event_semantics(path: Path):
    text = path.read_text(encoding="utf-8")

    assert 'id="source-provenance"' in text
    assert 'id="agentCostChart"' in text
    assert "const sourceProvenance = usageTab.source_provenance || [];" in text
    assert "function validCostTrendDay(value)" in text
    assert "Number(day.slice(0, 4)) < 2000" in text
    assert "function normalizeAgentCostRows(rows)" in text
    assert "function deriveAgentCostRowsFromSessions(sessions)" in text
    assert "const rawUsageAgentCostRows = usageTab.agent_cost_over_time || [];" in text
    assert "const normalizedUsageAgentCostRows = normalizeAgentCostRows(rawUsageAgentCostRows);" in text
    assert "deriveAgentCostRowsFromSessions(D.sessions || [])" in text
    assert "Cost totals are available, but priced sessions do not have valid dates for a trend chart." in text
    assert "makeLine('agentCostChart'" in text
    assert "Transport/source provenance. The chart above stays semantic by event type." in text
    assert "No model calls match the current selection." in text
    assert "No events match the current selection." in text
    assert "No token usage is available for the current selection." in text
    assert "No hourly activity matches the current selection." in text
    assert "At least one dated activity week is needed for a trend." in text
    assert "function renderChartEmpty(id, message)" in text
    assert "const usageModelSeries = usageModelEntries.slice(0, 8);" in text
    assert "if (usageModelOther > 0) usageModelSeries.push(['Other models', usageModelOther]);" in text
    assert "const types = allTypes.slice(0, 12);" in text
    assert "recorded roles or tasks" in text
    assert "Stops depend on harness capture and do not verify task success" in text
    assert "const wt = (sqlTab('activity').weekly_trends || []).slice(-12);" in text
    assert 'title="${escHtml(String(m.value))}"' in text
    assert "params.delete('workflow_type');" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_html_prefers_sql_tab_payloads_for_existing_tabs(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "function sqlTab(name)" in text
    assert "const activityTab = sqlTab('activity');" in text
    assert "activityTab.activity_by_day || {}" in text
    assert "sqlTab('activity').tool_percentiles" not in text
    assert "toolsTab.tools_by_count || {}" in text
    assert "mcpTab.mcp_server_before || {}" in text
    assert "sqlTab('graph').graph_tool_transitions || []" in text
    assert "sqlTab('graph').graph_dep" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_graph_tab_renders_semantic_force_graph(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "Behavioral Memory Graph" in text
    assert "buildSemanticGraph" in text
    assert 'id="semantic-graph-svg"' in text
    assert "d3.forceSimulation" in text
    assert "d3.forceLink" in text
    assert "d3.forceManyBody" in text
    assert "d3.zoom" in text
    assert "d3.drag" in text
    assert "visibleIdsForSessions" in text
    assert "let adjacency = new Map();" in text
    assert "while (frontier.length)" in text
    assert "if (edge.session_id && !sessionIds.has(edge.session_id)) continue;" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_conversation_rail_aligns_prompt_response_markers(path: Path):
    text = path.read_text(encoding="utf-8")

    assert ".chat-msg .ev-rail{" in text
    assert "display:flex" in text
    assert "align-items:center" in text
    assert ".chat-msg .ev-dot{" in text
    assert "position:static" in text
    assert "width:9px" in text
    assert ".chat-msg .ev-ts{font-size:11px;line-height:1}" in text

    inbox_start = text.index('<div class="tab-panel" id="tab-inbox"')
    workflows_start = text.index('<div class="tab-panel" id="tab-workflows"')
    skills_start = text.index('<div class="tab-panel" id="tab-skills"')
    inbox_markup = text[inbox_start:workflows_start]
    workflows_markup = text[workflows_start:skills_start]
    assert 'id="finding-ledger"' in inbox_markup
    assert 'id="loop-ledger"' in inbox_markup
    assert 'id="workflow-ledger"' not in inbox_markup
    assert 'id="workflow-ledger"' in workflows_markup
    assert 'id="finding-ledger"' not in workflows_markup
    assert 'id="loop-ledger"' not in workflows_markup


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_session_detail_uses_shared_timeline_above_tabs(path: Path):
    text = path.read_text(encoding="utf-8")

    assert ".session-timeline-panel{" in text
    assert "function renderSessionTimelinePanel(session, conversation)" in text
    assert "const sessionTimelineHtml = renderSessionTimelinePanel(session, conversation);" in text
    assert "detailEl.innerHTML = headerHtml\n      + sessionTimelineHtml\n      + detailTabsHtml" in text
    assert 'class="session-timeline-span${failureClass}"' in text
    assert ".session-timeline-span.is-failure{" in text
    assert ".session-timeline-gap{" in text
    assert "Idle gap compressed:" in text
    assert "pauses compressed" in text
    assert 'data-tip="${safeTip}"' in text
    assert 'data-tip-align="${tooltipAlign(left)}"' in text
    assert 'const tooltipAlign = left => left < 16 ? \'left\' : (left > 84 ? \'right\' : \'center\');' in text
    assert '.session-timeline-span[data-tip-align="left"]::after' in text
    assert '.session-timeline-span[data-tip-align="right"]::after' in text
    assert 'tabindex="0"' in text
    assert ".session-timeline-span::after" in text
    assert "content:attr(data-tip)" in text
    assert "title=\"${safeTip}\"" not in text
    assert "Trace waterfall" in text
    assert "<span>Trace timeline</span>" not in text
    assert "span.started_at ? fmtWorkflowDate(span.started_at) : ''" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_session_timeline_controls_conversation_playhead(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "class SessionConversationPlayhead" in text
    assert 'class="session-timeline-playhead" role="slider"' in text
    assert 'aria-label="Conversation position"' in text
    assert 'data-timeline-event-index="${ev._conversationIndex}"' in text
    assert 'data-timeline-summary="${tooltipAttr(summary)}"' in text
    assert 'data-conversation-event-index="${index}"' in text
    assert 'data-conversation-event-index="${ev._conversationIndex}"' in text
    assert "this.track.setPointerCapture?.(event.pointerId)" in text
    assert "key === 'ArrowLeft' || key === 'ArrowUp'" in text
    assert "key === 'ArrowRight' || key === 'ArrowDown'" in text
    assert "this.syncFromConversation()" in text
    assert "Drag to scan conversation" in text
    assert ".chat-msg.is-playhead-active .chat-bubble{" in text
    assert ".session-timeline-playhead:focus-visible{" in text
    assert "this.reducedMotion" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_conversation_reader_supports_focus_search_and_actions(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "function conversationMatchIndexes(conversation, query)" in text
    assert "function highlightConversationText(value, query)" in text
    assert "function renderConversationReaderToolbar(session, conversation)" in text
    assert 'data-conversation-mode="focused"' in text
    assert 'data-conversation-mode="full"' in text
    assert 'aria-label="Search this conversation"' in text
    assert 'aria-keyshortcuts="Meta+f Control+f /"' in text
    assert 'data-conversation-search-nav="previous"' in text
    assert 'data-conversation-search-nav="next"' in text
    assert "session._conversationMode === 'full' || Boolean" in text
    assert "const lastResponseIndex = turn.events.findLastIndex" in text
    assert 'data-conversation-failure' in text
    assert 'data-copy-conversation="${index}"' in text
    assert "selectConversationEvent(session, matches[session._conversationMatchCursor])" in text
    assert "const findShortcut = (event.metaKey || event.ctrlKey)" in text
    assert ".conversation-reader-toolbar{" in text
    assert ".chat-msg.is-search-match .chat-bubble" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_conversation_preview_expands_real_content(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "session._expandedConversationEvents instanceof Set" in text
    assert "const previewLimit = isExpanded ? 20000 : 280;" in text
    assert "fullText.slice(0, expanded ? 20000 : 280)" in text
    assert ".ev-preview.full-content.expanded{max-height:none}" in text
    assert "hint.textContent = expanded ? 'Tap to collapse' : 'Tap to expand';" in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_supplementary_data_cannot_block_initial_render(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "const controller = new AbortController();" in text
    assert "window.setTimeout(() => controller.abort(), 5000)" in text
    assert "signal:controller.signal" in text
    assert "window.clearTimeout(timeout);" in text
    assert "loadImprovementData(names, (partial, name)" in text
    assert "await loadImprovementData();" not in text


@pytest.mark.parametrize("path", DASHBOARD_HTML_FILES)
def test_dashboard_telemetry_tree_only_infers_parents_inside_real_traces(path: Path):
    text = path.read_text(encoding="utf-8")

    assert "const traceKey = span.trace_id || '';" in text
    assert "if (!visualParent && traceKey && stack.length)" in text
    assert "if (traceKey) {" in text
    assert "const traceKey = span.trace_id || '__trace__';" not in text


def test_public_showcase_demo_includes_codex_agent():
    data = json.loads((REPO_ROOT / "docs/reports/showcase.json").read_text(encoding="utf-8"))

    assert data["demo"]["schema_version"] == 1
    assert data["sqlite"]["tabs"]["usage"]["unique_sessions"] == len(data["sessions"])
    assert any(session["agent"] == "codex" for session in data["sessions"])


def test_development_docs_use_poetry_commands():
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "poetry install --extras test" in agents
    assert "poetry run pytest" in agents
    assert "poetry install --extras test" in readme
    assert "poetry run reflect doctor" in readme
    assert "pip install -e .[test]" not in agents
    assert "python3 -m pytest" not in agents
