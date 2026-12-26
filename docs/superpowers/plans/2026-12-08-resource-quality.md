# Resource and quality comparisons across every interface

Approved implementation scope (2026-12-08), starting at e0c5bd3.

## Task 1 — shared measurements and API contracts

- Replace public llm_calls with model_activity_records, request_usage_observations,
  aggregate_usage_observations, and unclassified_usage_observations. Reuse canonical
  reconciliation/deduplication, retain explicit zero observations, and preserve tokens/cost.
- Use one versioned quality calculation from canonical facts; return nullable score,
  rule breakdown and coverage. Do not aggregate shaped session cards or invent zeros.
- Update usage CLI/MCP/browser consumers together and increment backend API to 2.
- Tests: counts by grain, duplicates, missing and zero usage, windows, unchanged prices,
  quality coverage/version parity; existing usage, measurements and backend suites.

## Task 2 — context evidence and migration

- Replace coalesced memory/session exposures with event-level context evidence retaining
  source, identity/hash, delivery time, session/task/step links and evidence state.
- Distinguish selections, mentions, attempts, offered replies and observed deliveries.
- Extract Codex context throughout the incrementally ingested source, beyond record 64.
- Automatically record declared-source coverage (boundaries, decoder, truncation/gaps);
  complete source parsing does not prove absence of hidden provider context.
- Idempotent one-way migration recovers retained evidence; lost timing remains unknown.
  Preserve token totals and independently owned workflow decisions.
- Tests: repeated exposures, session-only MCP memory, late context, quotes, failed reads,
  inheritance, gaps, migrations, retention, invalidation and replay.

## Task 3 — comparisons on backend, UI, CLI and MCP

- One shared service reads one published generation and returns metrics, coverage,
  quality versions, context profiles, eligibility/exclusions and paginated membership.
- GET /api/session-comparison-cohorts discovers matched cohorts/context profiles.
  Read-only POST /api/session-comparisons supports explicit session A/B or matched
  cohort key plus reference/candidate profile IDs.
- CLI: reflect compare options, reflect compare sessions A B, reflect compare cohorts;
  human output and JSON. MCP: reflect_comparison_options and reflect_compare (read-only).
- UI: existing Sessions and Explore surfaces; preserve selection across pagination,
  URL restore and refresh; server metrics replace client card aggregation.
- Auto-match closed root sessions by repo (known workspace for non-Git), agent,
  exact observed model and one confident task archetype; report exclusions.
- Compare per-session distributions and sample counts; totals separately. Use lifetime
  metrics, with date filters selecting membership. Children are not independent samples.
- Show token buckets/cache mix, priced cost, request observations, reliability/checks,
  quality breakdown and all captured context. Suppress unsupported deltas, percentages
  against zero, and score deltas across different versions/dimensions.
- No withholding mode, invented quality formula, causal savings or semantic-success claims.
- Tests: shared backend/CLI/MCP/UI contracts, all history rather than first page, large
  filtered cohorts, stale publication/async races, missing data and metric directions.

## Delivery

Three implementation commits in task order. Update changelog and generated frontend;
run full pytest, Ruff, generated parity and installed Chromium tests. Final independent
review covers the complete implementation and its evidence boundaries.

## Implementation decisions and verification

- Used the existing clean `verify-pr-75` task checkout, avoiding a second checkout
  that would split the installed development environment.
- Kept a durable local execution ledger because the cloud skill's shell helpers
  were unavailable; exact test evidence remains in the task's verification logs.
- Canonical SQL readers own the new lifetime counters and quality evidence. They
  are not duplicated in bounded `TelemetryStats` analysis, which would risk a
  second accounting path with different scopes.
- Finalized migration 66, introduced and unreleased on this branch, with the full
  event schema and retained-evidence repair. Intermediate test stores were rebuilt;
  released version-65 stores upgrade in one direction without schema fallbacks.
- The final full suite passed **2,300 tests**, with **22 authenticated live-agent
  tests skipped**. A coverage run passed at **89.85%** before the final scope guards.
- The final installed wheel passed **6 Chromium scenarios**, including session A/B,
  matched cohorts, evidence pagination, URL restoration, back/forward, initial
  model filters, and publication refresh. Final browser/read-model contracts passed
  **95 tests**. Ruff and byte-identical generated dashboard checks passed.
- One independent whole-branch review was completed. Its important findings were
  corrected and covered by regressions: empty quality, observed model changes,
  replay/retraction, retained deliveries, terminal/result timing, excerpt hashes,
  scope and browser races, retry support and explicit-zero reasoning usage.
- Historical missing/coalesced context stays uncertain. Captured source coverage
  does not establish absence of hidden provider context or semantic task success.
