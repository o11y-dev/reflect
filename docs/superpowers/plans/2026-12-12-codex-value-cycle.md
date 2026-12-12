# Codex value-cycle implementation
Spec: docs/superpowers/specs/2026-12-12-codex-value-cycle.md
Base: e8c772e; existing branch verify-pr-75.

## Review Focus
Model invocation budget including failure/interruption; frozen reviewed version versus mutable current version; MCP delivery versus self-report; workspace reset and native-thread linkage; source/discovery provenance and overhead; partial/negative results; report privacy; version migration and installed browser reads.

## Tasks
### 1. Frozen plans, provenance and evidence migration
- [ ] RED tests for saved-plan execution, schema-1 forward migration, budget reservations, immutable treatment/provenance and original hashes.
- [ ] Add typed treatment/discovery records, artifact schema 2, explicit saved-plan lifecycle and guarded per-invocation reservation.
- [ ] GREEN focused evaluation tests, Ruff; commit.
### 2. Shared evaluation service and discovery receipts
- [ ] RED integration tests for registry-version approval checks, receipts/usage/overhead, existing action-store migration and shared resources.
- [ ] Add versioned user-state registration/links, immutable discovery receipts and pinned/bounded Codex authoring; reuse shared native usage/process handling.
- [ ] GREEN focused service/native authoring tests; commit.
### 3. Actual Codex/MCP cycle and repository workspaces
- [ ] RED tests for fixed-path repository isolation/reset, exact MCP selection with ordinary applicability, native thread evidence and independent outcome.
- [ ] Extend existing runner/adapters with repository workspace strategy, scoped MCP profile, saved session binding, delivery audit and current approval checks.
- [ ] Add real historical source/held-out pilot pack and bounded source/discovery orchestration; no fake discovery fallback.
- [ ] GREEN runner/context/native integration tests; commit.
### 4. API 5, CLI/MCP and durable jobs
- [ ] RED end-to-end resource tests for plan/run/list/detail/report, job idempotency/budget, CLI saved plans and read-only MCP inspection.
- [ ] Wire the shared service to backend resources/jobs and update API clients to 5; keep existing no-cost local demo.
- [ ] GREEN backend/CLI/MCP tests; commit.
### 5. Skills/Impact product flow and documentation
- [ ] RED browser contract tests for Evaluate and source/version/results links, controlled versus observational sections and partial states.
- [ ] Author frontend changes and regenerate both packaged dashboard copies; document engineer cycle/pilot/model/budget/cost interpretation.
- [ ] GREEN product/browser tests, changelog; commit.
### 6. Installed validation, bounded live pilot, review and finish
- [ ] Build/install wheel; installed desktop/mobile flow and all existing e2e checks.
- [ ] Run selected GPT-6.1 Sol source/discovery/trials within ten-invocation/180s limits; retain blocked/negative outcome without fallback or extra calls.
- [ ] Full source suite, Ruff, release notes and fresh whole-change reviewer; fixes RED→GREEN; repeat required final gates only for new changes/failures.
- [ ] Local commits, office roadmap and durable evidence; offer preview only, do not open/push/merge.
