# Full decision pilot on the computer that holds Reflect history

> **For the agent pulling this branch** — Use superpowers:executing-plans on the local machine. Run the full cycle against the existing Reflect database through a scored local report. Start with the installed resources. Resolve missing safeguards locally and resume from the same step. Do not ask for an archive or pasted results. Track progress privately outside Git.

**Goal** — Find out whether one recurring decision in the existing Reflect database gives an engineer a useful check they would have missed, without interfering with a valid alternative.

**Architecture** — Read the published SQLite snapshot in place. Reuse the Intent sampler, preview, one-shot ledger, evidence validation, Inbox ranking and staged review. Keep all private processing on the same computer. The [offline checks and three pilot outcomes](../../evaluation-results.md) are historical evidence. All three samples remain closed.

**Tech stack** — The branch's Python package and tests, the machine's Reflect installation and state, and the local inference route verified in step 3.

**Spec** — [Sensitive workspaces](../../intent-delivery.md#sensitive-workspaces) · [Learning cycle](2026-12-15-engineer-learning-cycle.md) · [Review evidence](../../review-evidence-contract.md)

## 1. Start on the machine with the existing database

- [ ] Confirm this checkout includes `origin/feat/guidance-efficiency` before opening private sources. Record `git rev-parse HEAD` and the installed Reflect version locally. Use the pulled source with the existing Python environment. The examples assume a checkout with `.venv`. Substitute the installed environment's interpreter if needed. Preserve the installed package, configuration, database, permissions and prior receipts.
- [ ] Keep session text, identifiers, paths, code, derived guidance, answers, logs and results on this device, even when redacted. Keep the report in owner-only storage outside Git and sync folders. A hosted assistant may work on public code and synthetic fixtures only. Its tool output, prompts and chat must never contain private material. Only the isolated local process and approved local reviewer may inspect the real evidence.
- [ ] Verify the private process and its children have outbound traffic blocked at the OS level. Exclude remote telemetry, sync, crash uploads, shell tracing and queued retries. Use an isolated local terminal. Avoid a normal dashboard or daemon startup for this test. The dashboard references CDN scripts and a refresh can schedule provider jobs. Keep existing data services intact.
- [ ] Run this read-only check locally from the pulled checkout. `client_db_path()` honors `REFLECT_DB_PATH`, then `REFLECT_HOME`, then `~/.reflect/state/reflect.db`. It checks the current publication without starting a backend, listing sessions or creating state.

```bash
PYTHONPATH=src .venv/bin/python -B - <<'PY'
import sqlite3
from contextlib import closing
from reflect.backend_lifecycle import client_db_path
from reflect.store.snapshots import PublishedSnapshotStore

try:
    db = client_db_path().resolve()
    snap = PublishedSnapshotStore(db).current()
    if not db.is_file() or snap is None or not snap.path.is_file():
        raise SystemExit("Missing local publication")
    uri = snap.path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM execution_units LIMIT 1").fetchone():
            raise SystemExit("No published executions")
except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
    raise SystemExit("Check the local publication privately") from None
print("Local publication available")
PY
```

- [ ] On `Local publication available`, continue immediately. Otherwise check the installed service's existing database setting and last completed publication on this machine. Never initialize a replacement, rebuild, reimport, migrate or upload the original to make the check pass. A populated publication only establishes availability.
- [ ] Verify the pulled code with synthetic inputs in an isolated test environment. Expect five passes, zero model calls and no private input.

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q --no-cov \
  tests/test_decision_discovery.py::test_sealed_and_once \
  tests/test_decision_discovery.py::test_review_sample_is_selected_before_cut_and_keeps_holdouts_out \
  tests/test_decision_discovery.py::test_mixed_batch_isolates_three_rejections_and_preserves_counterexample \
  tests/test_decision_discovery.py::test_change_during_analysis_with_same_execution_digest_fails_closed
```

## 2. Find a fresh sample without invoking a model

**Files** — `src/reflect/decision_pilot.py`, `src/reflect/intent_analysis.py`, `src/reflect/enrichment.py`, `tests/test_decision_discovery.py`.

- [ ] Work from the approved existing project settings, publication and local analysis ledger. Use the recorded checkout root, which may differ from the directory holding this branch. Pin one exact workspace and repository. Prefer MR/PR reviews (`change_review`), or predeclare PCR reviews (`pcr_review`) before examining outcomes. Fix the period and family before discovery. Do not pool projects, choose by correction rate or substitute All tasks.
- [ ] Read the existing `decision_pilot` roots and prior receipts locally. Verify exclusions for all previous pilots. Count closed independent roots from `intent_analysis.units` and `decision_pilot.sample`. Resolve ancestry, count children with their parent and exclude retries, replays, duplicate evidence and every previous sample **before** taking the latest twelve. Respect History consent and retention. Keep native fallback off unless already authorized. Report coverage and exclusion counts locally without printing rows.
- [ ] The `frozen` argument to `sample` is an inclusion list. `Pilot.preview()` can save state. Neither supplies a read-only exclusion check. If the local build lacks it, implement the small [selection fix](#selection-fix) below and continue. Do not clear a consumed scope, remove seals or change project settings to obtain a new start.
- [ ] Stop the real run for missing consent, unverified prior exclusions or fewer than twelve fresh roots. Record the precise reason and counts. Otherwise freeze the newest twelve chronologically. Only the older eight enter discovery. Exclude all four newer cases and their cached summaries from discovery and ranking. If any discovery evidence was recorded after a held-out case began, report the overlap and withhold a value claim.

## 3. Exercise discovery, Inbox and review end to end

- [ ] Verify the **actual inference route** with a synthetic packet before exposing real inputs. Inspect the resolved runtime and model locally. Reuse the installed setup if it works with outbound access denied, tools disabled and no fallback, remote logging or downloads. A local CLI, a loopback proxy and `--native` alone prove none of this. The current `intent_analysis.invoke` starts Codex or Claude. If needed, follow the [execution fix](#execution-fix) below. If no on-device route works, finish the model-free coverage report and mark discovery blocked. Do not send excerpts to a service.
- [ ] Use the existing `Pilot.preview` and `Pilot.analyze` flow under a fresh approved scope. Inspect the exact eight inputs, omissions, model and instructions locally. Bind the preview to scope, source revisions, local runtime and consent. Reserve **one** discovery invocation atomically in the existing daily ledger. Charge failures and interruptions. Never retry, switch models or start ordinary Intent work. Review and refresh use zero additional calls.
- [ ] Freeze the validated result before opening the four cases. Check the real packet went through `validate_observations`, `score` and `discover`. Require a comparable goal, artifact, constraints and procedure, three independent roots, two observed alternatives and explicit corrections in two roots. Inspect reasons for rejected items and missing counterevidence. Retain at most one conditional Inbox suggestion per family with citations, exception and correction counts. Zero suggestions is a valid result. Never manufacture a check to finish the test.
- [ ] Inspect the pilot’s `decision_suggestions` and `decision_coverage` in the staged review. The pilot uses the Inbox ranking logic and stores its own result. Never copy it into the ordinary `inferred` report. Keep discovery inputs and candidate cards hidden from the baseline reviewer. Validate the normal Inbox display, feedback and stale withdrawal separately with synthetic data if the installed UI needs network resources.
- [ ] Run `Pilot.review` through all four stages. The local agent manages the stages and presents only the allowed evidence to the reviewer. If the reviewer already saw the candidate, use a separate blinded reviewer or mark the comparison inconclusive. Never invent reviewer answers. Resume an interrupted review from its saved stage without repeating analysis.

| Stage | Action before advancing |
| --- | --- |
| `unaided` | Show only the opening of each held-out conversation. Lock the four checks the reviewer would make without Reflect, including explicit abstentions. |
| `assisted` | Reveal the frozen suggestion and supporting evidence. Lock four additional checks or abstentions. Identify what changed because of the suggestion. |
| `compare` | Reveal later turns. For each case cite the actual correction, independently supported valid choice, or missing evidence. Record misses, false alarms, unsupported or harmful advice, including any change that would harm a valid choice. Silence alone cannot establish validity. |
| `complete` | Reopen the saved result, confirm the same judgments and ledger entry, and verify that review and unchanged reads made zero extra calls. Exercise duplicate starts on synthetic data only. |

## 4. Decide whether it helped

- [ ] Keep one private report outside the repository. Include the revision, eligible and excluded counts, split, proposal and rejection counts, supported checks and four paired judgments. Separate offered, inspected, used and independently confirmed guidance. Account for preparation, validation, inference, failures, review time, tokens and available costs. Include synthetic runtime checks separately. Leave unpriced work unknown. Record any missing data, privacy failure or interruption.
- [ ] **Promising** requires a confirmed recurring decision and at least one added check that anticipates an actual correction missed unaided, with a valid alternative left alone and no unsupported or harmful advice. With complete controls and no improvement, record **no benefit observed**. Report harmful guidance explicitly. Missing controls or incomplete evidence are **inconclusive**. Do not select another sample after seeing the outcome.
- [ ] Trace a supported result through any existing local usage and independent outcome receipts. Keep missing links unknown. Propose reuse, revision, creation or abstention for a skill with its applicability and exception. Never install guidance, enroll Review or change Impact automatically. This retrospective test measures the usefulness of a check. Savings still require the separate two-cycle comparison with at least 10% improvement and no loss of correctness or safety.
- [ ] Verify no data left the machine, no jobs or logs await forwarding and prior receipts are intact. Remove temporary private artifacts under the local retention policy. Keep the report on the machine. Send no screenshots, archives, prompts, answers, summaries or private results back with the branch.

## Local code gaps

The following interfaces and tests are proposed. Run these tasks only where the pulled code or installed setup cannot yet perform the step safely. Test changes with synthetic fixtures in an isolated environment without access to the private store. Resume the real cycle after the checks pass. No new product command, provider, database or scheduler is needed.

### Selection fix

**Files** — `src/reflect/decision_pilot.py`, `src/reflect/enrichment.py`, `tests/test_decision_discovery.py`. Use a small repository-only driver in `scripts/evaluate_local_decisions.py` if the machine lacks a private execution path.

- [ ] Add failing tests `test_local_pilot_read_only` and `test_local_pilot_excludes_before_cut`. Seed 14 roots including two consumed recent ones. Require the other twelve in order. Remove a fresh root and expect coverage only. Verify unchanged source rows, seals and ledger, zero starts, and no sensitive output.
- [ ] Extend `sample` with a keyword-only `excluded_roots` defaulting to an empty set. Share that selection with preview. Return counts only from `Pilot.readiness(period, *, family)`. Pin the same workspace, repository and publication at preview. Reject changes before launch and before persisting results. Read the existing analysis ledger in SQLite read-only mode. Preserve all prior exclusions through preview, reservation and review. Account for the current single report per project. Preserve prior samples and receipts when binding an approved fresh scope to unused roots. Refuse a spent scope.
- [ ] Run `PYTHONPATH=src .venv/bin/python -m pytest -q --no-cov tests/test_decision_discovery.py -k local_pilot` before and after the fix. Confirm the new tests fail for the missing behavior, then pass. Review the diff before committing only public code, synthetic tests and any required changelog entry.

### Execution fix

**Files** — `src/reflect/decision_pilot.py`, `src/reflect/intent_analysis.py`, `src/reflect/enrichment.py`, `tests/test_decision_discovery.py`, `tests/test_enrichment.py`. Keep machine-specific settings outside the driver and repository.

- [ ] Add failing tests `test_local_pilot_denies_remote_fallback`, `test_local_pilot_single_reservation` and `test_local_pilot_blind_review`. Exercise blocked egress, tool attempts, hostile text, invalid output, changed permissions, parallel starts, interruption, refresh and review resume. Put distinct markers in unseen turns and secrets in errors. Assert no premature disclosure, output leaks, queued jobs or provider attempts.
- [ ] Reuse the existing pilot and its durable reservation. If necessary, pass a verified local callable matching `invoke(policy, packet, *, prompt, schema)` to the pilot only. Return validated `Proposals` and usage counters. Bind its identity and offline consent to the preview. The current `Enrichment.authorized` expects a configured agent. Scope any new local authorization to the exact pilot and keep it out of ordinary `Enrichment.schedule`. Use preinstalled on-device weights with no tools, network or fallbacks. Preserve policy, expiry and budget checks. Do not enable an agent for ordinary tasks, fake provider identity, overwrite project settings or bypass consent. If the selected route is unavailable, fail closed.
- [ ] Drive `Pilot.preview`, `Pilot.analyze` and `Pilot.review` through a local terminal with escaped text and private input. Never put paths, packets or answers in process arguments or logs. Use an offline dummy runner to prove the entire success and abstention paths, then a synthetic smoke test through the actual local runtime with outgoing connections denied. Confirm no pending exports or deferred calls.
- [ ] Run `PYTHONPATH=src .venv/bin/python -m pytest -q --no-cov tests/test_decision_discovery.py tests/test_enrichment.py` before and after the fix. Verify the new safeguards and existing provider behavior. Run `git diff --check`. Commit only public changes and synthetic tests. Return to the same frozen scope if still unspent. Never repeat a consumed run.
