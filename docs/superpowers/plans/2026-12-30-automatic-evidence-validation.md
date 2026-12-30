# Automatic evidence validation implementation plan

> **For agentic workers** — Use superpowers:executing-plans or superpowers:subagent-driven-development. Track each step with the checkboxes below.

**Goal** — An opted-in project can discover, check and surface a recurring decision without asking an engineer to validate each citation. One bad quote must never erase an unrelated, supported finding.

**Architecture** — Keep the existing Intent worker, project settings, daily ledger, Preview and Analyze actions. Local code verifies sources and counts. The configured model interprets meaning within that evidence. Inbox shows supported checks and explains abstentions. Review can later deliver approved guidance, and task receipts track what happened next.

**Tech stack** — Python, Pydantic, SQLite, FastAPI, authored dashboard JavaScript and pytest.

**Spec** — Preserve the [learning-cycle criteria](2026-12-15-engineer-learning-cycle.md), [Intent permissions](../../intent-delivery.md), [diagnostic limits](../../diagnostics.md) and [Review evidence contract](../../review-evidence-contract.md).

## Starting point

The first discovery pilot failed across execution boundaries. A fresh run with anonymous session and execution labels produced nine proposals and no eligible cards. A review-only run produced ten proposals and stopped at an unsupported quote. The number of valid proposals in that batch is unknown. Preserve all three outcomes and their costs. No pilot has demonstrated usefulness.

The discovery implementation was local and uncommitted when this plan was written. Before starting, run `git status --short` and check for `src/reflect/decision_discovery.py`, `src/reflect/decision_pilot.py` and `tests/test_decision_discovery.py`, including their Intent, enrichment and dashboard integration. Use the matching implementation checkpoint when working on another machine. The previous design is recoverable with `git show 5b2dfd6:docs/superpowers/plans/2026-12-30-recurring-task-decision-discovery.md`. A plan-only checkout cannot run those tests.

## Global constraints

- Keep exact workspace, repository, source revision, consent, retention and actor boundaries. Treat model output and archived messages as untrusted data. Disable tools. Keep private inputs, identifiers and review answers out of Git.
- Reuse the configured Codex or Claude Code runner. No new agent, scheduler, CLI command or parallel evidence database. Reading Inbox, previewing, replaying cached output and refreshing unchanged evidence must make zero model calls.
- Preserve recorded Impact, workflow promotion thresholds, frozen comparisons and historical failures. An inferred correction cannot prove task success, a deployment, a blocking defect or savings.
- Existing one-shot pilots stay closed. Do not renew expired consent, expand a budget, reuse holdouts or retry failed starts. This plan grants no paid runs, external actions or installations.

## Review focus

1. One malformed proposal must leave unrelated valid decisions intact.
2. Dropping a contradictory or ambiguous observation must never increase support.
3. A changed user message, parent or permission must invalidate dependent results even if the execution digest is unchanged.
4. Concurrent workers, crashes and repeated publication must never double-charge a scope.
5. An empty Inbox must distinguish no recurrence, insufficient evidence, missing coverage and a failed run.

---

### Task 1 — Isolate validation failures and keep a local audit trail

**Files** — `src/reflect/decision_discovery.py`, `src/reflect/decision_pilot.py`, `src/reflect/intent_analysis.py`, `tests/test_decision_discovery.py`, `tests/test_enrichment.py`.

**Interface** — Add `validate_observations(raw, bindings) -> ValidationBatch` shared by ordinary Intent and pilot scoring. Return accepted observations, rejected proposal indexes with stable reason codes and unresolved decision scopes. Support and counts come only from local bindings.

- [x] Write a synthetic ten-proposal regression with an unsupported quote, malformed item, wrong-role citation, independent valid cluster and valid counterexample. Reverse input order. Require identical eligible cards and reconcile every proposal with exactly one disposition.
- [x] Run `poetry run pytest -q --no-cov tests/test_decision_discovery.py tests/test_enrichment.py`. Confirm the current whole-batch failure.
- [x] Validate the bounded response envelope first, then parse each item independently. Reject malformed envelopes, tool use, changed packet identity and revoked consent as run failures. Keep a valid task classification if only an optional observation fails. Never swallow storage or programming errors as bad evidence.
- [x] Persist bounded, redacted proposal evidence and dispositions with the packet, policy, validator and source hashes, usage, elapsed time and price coverage. Revalidate locally without regenerating proposals. Preserve original results separately from later evaluations. Apply the same retention and revocation rules as the source.
- [x] Rerun both suites. Verify a failure after model return retains usage, and private text never appears in job errors. Commit the shared validation change and its tests.

### Task 2 — Bind claims to sources and protect counterexamples

**Files** — `src/reflect/decision_discovery.py`, `src/reflect/decision_pilot.py`, `src/reflect/intent_analysis.py`, `tests/test_decision_discovery.py`. Inspect `src/reflect/diagnostics/service.py` and `src/reflect/skill_extraction.py` for existing citation, conflict and checked-root guards.

**Interface** — Feed accepted observations and unresolved scopes from `ValidationBatch` into `discover`. Keep evidence identity separate from inferred meaning.

- [x] Add failing cases for a reversed correction, unrelated follow-up, changed constraints, duplicate captures, child sessions, ambiguous timestamps, stale revisions, parent changes and a rejected potential counterexample. Run the decision suite.
- [x] Have the model cite packet event indexes and bounded spans. Reconstruct the displayed quote locally. Accept only unique, role-correct, ordered references within the frozen execution. Only a later user correction may cross executions within the same session. No fuzzy substitution or fabricated missing text.
- [x] Separate explicit clarification, repository evidence, stated assumption and unknown rationale. Preserve opposing cases. If a rejected observation could be a counterexample, withhold the affected decision until resolved. If its scope is unknown, withhold claims that depend on that packet. Retain unaffected evidence and explain the uncertainty.
- [x] Require a cited shared goal and artifact, compatible constraints and comparable procedure in one workspace and repository. Count each independent root once. Exclude retries, replays and unresolved ancestry. Require three roots, two observed alternatives and two explicitly corrected roots. Rank by corrected roots, total roots, then stable ID. Keep one winner per family.
- [x] Recheck sources before publication and after refresh. Run the decision suite plus `tests/improvements/test_ai_diagnostics.py` and `tests/improvements/test_skill_drafting_evidence.py`. Commit only after all pass.

### Task 3 — Automate semantic assessment within existing permissions

**Files** — `src/reflect/intent_analysis.py`, `src/reflect/enrichment.py`, `src/reflect/decision_pilot.py`, `tests/test_enrichment.py`, `tests/test_decision_discovery.py`.

**Interface** — Each proposal supplies a supported interpretation, opposing evidence, applicability conditions and an abstention reason where appropriate. Local validation decides eligibility. Reuse the diagnostic distinction between hypotheses and verified observations.

- [x] Test a paraphrased reversal, a legitimate exception, a missing source, prompt injection, a paused project, an exhausted budget, two concurrent starts and an interrupted launch. Prove that model agreement cannot repair a missing event or invent an outcome.
- [x] Extend the existing Intent prompt and schema to assess the choice and strongest alternative together in one invocation. Prefer source indexes over copied prose. Keep an ambiguous interpretation as an abstention. Do not silently call the separate diagnostic provider or start a second model.
- [x] Bind preview to exact excerpts, omissions, model, policy, split and revisions. Reserve atomically in the existing daily ledger before launch. Recheck consent before saving. Record failed and interrupted starts. Cache by source and interpretation version. A validator-only change rechecks cached evidence locally.
- [x] Run both suites with a fake runner. Assert one invocation for an authorized new packet and zero for unchanged refresh, preview, inspection, duplicate submissions and expired policy. Commit the worker changes.

### Task 4 — Publish useful checks and observe later use

**Files** — `src/reflect/enrichment_api.py`, `src/reflect/enrichment.py`, `src/reflect/frontend/js_delivery.js`, `src/reflect/background_agents.py`, `tests/test_decision_discovery.py`, `tests/test_agent_hook.py`, `tests/test_backend_product_clients.py`.

**Interface** — Extend `GET /api/enrichment/inferred` through `decision_suggestions` and `decision_coverage`. Return separate counts for examined, accepted, rejected, unresolved, omitted and published evidence with explicit denominators.

- [x] Test escaped hostile content, exact source links, empty and partial results, stale withdrawals, unchanged dismissals, wrong-project feedback and zero inference on reads.
- [x] Show a conditional check, exception, supporting roots, corrections and counterexamples. Aggregate reasons for discarded items. Avoid a manual validation queue. Ask only when a concrete unresolved choice changes the action. Keep Useful and Dismiss scoped to project, decision and evidence revision.
- [x] Keep persistent instructions, skill changes and Review enrollment subject to explicit approval. For an enrolled decision, join the existing offer, context, disposition and independent outcome receipts by exact task, actor and source version. Report missing links separately. Never infer use from an offer.
- [x] Run the listed tests, rebuild with `poetry run python scripts/build_dashboard.py` and verify `cmp src/reflect/data/index.html docs/report.html`. Check Inbox and Delivery in Chromium with synthetic data. Commit source, generated artifacts and tests together.

### Task 5 — Prove the change before another live experiment

**Files** — `tests/test_decision_discovery.py`, `docs/intent-delivery.md`, `CHANGELOG.md`, `docs/evaluation-results.md`.

- [x] Replay the three failure shapes with synthetic fixtures. Where a retained response exists and permission remains valid, evaluate it offline under a separate validator version. Never reconstruct discarded proposals or rescore old failures as successful runs.
- [x] Document permissions, evidence limits, zero-call paths, costs, abstentions and recovery. Update the unreleased changelog. Run `poetry run ruff check .`, `poetry run pytest -q --no-cov`, dashboard parity and `git diff --check`. Record skips and failures. Commit documentation and regression results.
- [ ] Only under a fresh approved scope, freeze the newest twelve independent roots from one comparable family and repository, excluding every prior sample. Stop below twelve. Preview the oldest eight together, seal the newest four and reserve at most one invocation. Never use validation content or summaries for discovery or ranking.
- [ ] Freeze the result. Lock the reviewer's four unaided checks before revealing cards. Lock additional checks or abstentions before revealing later turns. Record every miss, false alarm, valid alternative and harmful suggestion. Keep this research exercise separate from everyday Inbox use.
- [ ] Report coverage, calls, failures, tokens, available prices, elapsed time and human interventions. A promising result requires a confirmed pattern, one added check anticipating a real missed correction, a valid alternative left alone and no unsupported or harmful advice. Missing controls mean insufficient evidence. Reserve efficiency claims for the prospective learning-cycle comparison.


## Offline verification on 30 December

The repository run passed 3,186 tests and skipped 22 opt-in live-agent cases.
The two warnings concern deprecated Starlette TestClient and OpenTelemetry
log exporter dependencies. Changes made during the run were checked separately
in the 452-test focused suite and in the final decision and enrichment tests.
The counts overlap. Ruff, dashboard build parity, Chromium checks with synthetic
Inbox and Delivery data, and Git whitespace checks passed.

A SQLite integration test replaced the published source during a simulated
pilot while keeping the displayed excerpt and execution digest unchanged.
The worker consumed one reservation, rejected the changed source and saved no
proposal. A second integration test used real procedure extraction. Three
conversation-only sessions produced no check. Adding the same observed file
inspection to each made the two explicit corrections eligible for one check.
A local validator update made zero additional calls.

Three synthetic upgrades from History schema 5 preserved 5,000 messages and
10,000 prior receipts apiece. Schema 6 added 20 KiB and created no retroactive
offers. Upgrade times ranged from 3.8 to 5.1 ms and the first read took
2.2 to 2.7 ms. The 50-page read probes ranged from 649 to 1,269 pages/s before
and 1,160 to 1,254 pages/s afterward. Publishing the first 5,000 messages took
0.74–0.80 s. Appending another 5,000 after the upgrade took 0.83–1.06 s.
The database size and concurrent test load differed. These are migration smoke
checks only. SQLite used the expiry index for unclaimed offers.

The live steps above remain open. The previous samples stay closed. There is
no new model spend or demonstrated engineering benefit from this offline run.
