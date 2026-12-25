# Reflect continuation and computer handoff

## Goal

Continue the engineer/harness learning cycle: work → capture → consolidate →
retrieve and assess → use or abstain → verify → measure → refine or retire.
Prioritize one useful Project Knowledge workflow before adding more classification,
labels or automation. The original [learning-cycle goal](2026-12-15-engineer-learning-cycle.md)
and its evidence requirements still apply.

## Start here on another computer

1. Read [AGENTS.md](../../../AGENTS.md).
2. Fetch and check out `feat/guidance-efficiency`; preserve local edits and use a
   fast-forward pull. PR [#75](https://github.com/o11y-dev/reflect/pull/75) remains open
   at this checkpoint. Do not merge or release as part of this plan.
3. Inspect the latest HEAD and its checks. The original handoff was documentation
   only, above code baseline `be2577b7070fb6eece52d2bbef3a169d1ce0274f`.
   Do not assume an older green run validates a new head.
4. Verify the snapshot-retention correction below before extending the product.
5. Continue with the representative workspace and Project Knowledge checks below.

## Progress already made

Reflect now connects source evidence, conversation retrieval, repository memory,
reviewed skills and controlled measurement through shared UI, CLI and MCP contracts.
These capabilities are implemented; a beneficial automatic learning loop remains
unproven.

| Area | Implemented | Remaining proof or limitation |
|---|---|---|
| Evidence | Native/OTLP ingestion, canonical executions/checks/usage, provenance and coverage | Provider-dependent capture; activity, requests, usage and correctness stay distinct |
| History | Analytics-independent browsing/search, paging, source citations and lazy analysis panels | Representative multi-turn/tool-heavy data; retire legacy native loading only after parity |
| Repository memory | Automatic source-checked Python symbol locations from observed structured file operations | Other languages, unseen files and relevance on ordinary task language |
| Skills | Reviewed exact versions, caller selection, maintenance assessments and reuse/update/create/abstain proposals | Semantic consolidation, observed adherence and successive successful native learning/reuse cycles |
| Measurement | Paired runner, immutable preflight/budgets, independent acceptance, explicit incomplete results and cost coverage | Demonstrated engineering benefit including all overhead |
| Trust | Exact-workspace consent, redaction, revision checks, untrusted-memory labels and reviewed instruction authority | Redaction is not exhaustive; archived text never grants execution permission |

```mermaid
flowchart LR
  N[Native and OTLP evidence] --> C[Canonical executions and checks]
  N --> H[Independent History]
  C --> M[Repository memory and provenance]
  C --> S[Reviewed skill versions]
  H --> R[Project Knowledge]
  M --> R
  R --> P[Context preflight and caller selection]
  S --> P
  P --> E[Harness execution]
  E --> V[Independent verification and impact]
  V --> A[Maintenance assessments and proposals]
  A -->|human review| S
```

Recent integrated commits:

- `1161dcb`: recover complete JSONL tails and larger native envelopes; preserve
  interleaved text/tool ordering and stable redacted call references.
- `ee8cf84`: expose workspace search modes, reduce idle UI reloads and collect
  obsolete snapshot generations after reader leases are released.
- `56bb795`: let long inventories finish, deduplicate incremental discovery and
  use indexed idle-overlap candidates with a correctness-preserving full fallback.
- `be2577b`: repair the complete-bootstrap Node DOM contract with standard sibling
  insertion and a workspace-History link assertion. No runtime change in this fix.

## First task: finish current-head CI

### Verified checkpoint

- At `be2577b`, the full local Python 3.12 suite passes: **2,958 passed / 22
  authenticated-agent skips**, with two upstream deprecation warnings.
- All 30 complete-bootstrap checks pass after reproducing six failures first.
- Linux/Python 3.12 and 3.13, installed Chromium, package smoke, lint and Pages pass.
- In [CI run 51618673115](https://github.com/o11y-dev/reflect/actions/runs/51618673115),
  macOS/Python 3.12 was cancelled before hosted-runner allocation. GitHub annotations
  cite macOS runner capacity. This is separate from the test failure below.
- macOS/Python 3.13 completed with a failing snapshot-retention regression. Do not
  call the complete matrix green or treat this failure as runner capacity.

### Failing contract

`tests/test_published_snapshots.py::test_noop_reclaims_released_generation_and_abandoned_partial`
fails on macOS/Python 3.13. After releasing the first generation's reader lease,
a no-op publish removes the abandoned partial but retains the first generation.
The test requires the current and immediate previous generations to remain while
the older released generation is reclaimed.

Relevant owner: `PublishedSnapshotStore` in `src/reflect/store/snapshots.py`,
especially `_clone`, `_collect`, `_remove_unleased` and the no-op `publish` path.

The initial hypothesis is now confirmed by a deterministic portable reproduction:
macOS `clonefile` can preserve the source file's modification time. The baseline
collector sorted snapshots by `st_mtime_ns`; equal or preserved times selected the
wrong predecessor. The correction below removes that dependency. The original
retention assertion remains; no sleeps or timestamp manipulation hide the failure.

### Implemented correction

A portable metadata-preserving copy reproduces the macOS failure: file timestamps
can select an older leased generation as the predecessor and delete the immediate
previous generation. The collector now retains predecessor identities recorded in
the private publication manifest. Active leases remain authoritative; file times,
UUID order and directory iteration no longer decide retention.

Old manifests undergo a one-time atomic metadata upgrade under the publication
lock. Because their predecessor order can be ambiguous, existing predecessor
candidates remain until a new material publication establishes the exact previous
generation. This can temporarily keep an extra old generation. Existing admission
bounds remain, immutable evidence files are not rewritten, and canonical/History
schemas and public snapshot fields do not change.

Regression coverage exercises metadata-preserving copies, changed file times,
legacy ambiguity, failed directory sync, invalid metadata and retry after a rejected
upgrade. The preceding macOS CI failure describes the baseline; the latest head
still needs its own complete CI matrix before continuing with product work.

### Validation checkpoint at publication

- The strengthened original contract fails on the old metadata-preserving clone
  path while the backup case passes. New contracts also fail before the fix.
- All **48** targeted snapshot, preparation, SQLite-reliability and dashboard
  read-executor checks pass.
- All **20** installed Chromium tests pass against isolated synthetic publications.
- The full source regression suite is running at publication. Its completed result
  and the new head's CI outcome belong in PR #75's validation record. Both gates
  remain pending until their commands/jobs complete; the preceding local full run
  does not validate this correction.
- Lint, generated dashboard/demo parity and release-note checks pass. Wheel and
  source-distribution builds and Twine checks pass. All **234** Reflect Python
  modules in the installation and both package archives match the authored source.
  Installed dashboard HTML matches the generated dashboard.

A single synthetic populated-upgrade probe used a **105.4 MiB** generated store with
**20,000 events, 200 sessions and 20,000 steps**. A Linux metadata-preserving copy
simulated the relevant macOS timestamp property. These are single-run local
diagnostics, not a physical macOS benchmark or engineering-value measurement:

| Stage | Elapsed |
|---|---:|
| Fixture backup, excluded from upgrade | 745 ms |
| No-op publication performing the one-time old-manifest upgrade | 16 ms |
| First unchanged refresh | 10 ms |
| Next material publication | 125 ms |

The upgrade preserves immutable evidence hashes and row counts. The unchanged
refresh leaves manifest bytes unchanged; the next material publication restores
exact current/previous retention. The original generated source remains unchanged.
There are no decoded/replayed rows, schema/index changes or affected row-query
plans to benchmark: this upgrade changes only private publication metadata.

### Remaining closing gate

Push normally to the existing branch and inspect the latest head's complete CI
matrix, including both macOS jobs. Local simulation is not a substitute for those
jobs. Retry an allocation-cancelled job only after its run is complete and only if
that run still validates the current head. Do not rerun successful jobs or retry
an actual test failure unchanged. Treat CI status recorded here as a publication
checkpoint; PR [#75](https://github.com/o11y-dev/reflect/pull/75) is the live source
for subsequent exact-head outcomes.

Useful initial command:

```bash
poetry install --extras test
poetry run pytest -q --no-cov tests/test_published_snapshots.py
```

## Next: test an ordinary local workspace

After the code gate passes, use real saved sessions from a representative local
repository. Content consent is separate from existing intent settings and from
any earlier temporary pilot.

For a local checkout, install the code being tested with its owning installer.
For a pipx installation of this checkout:

```bash
pipx install --force .
```

From the repository whose sessions should be tested:

```bash
reflect history configure --workspace "$PWD" --include-content
reflect history sync --workspace "$PWD" --wait
reflect history sessions --workspace "$PWD"
reflect history search "a phrase from earlier work" --workspace "$PWD" --mode phrase
```

This uses 90-day retention and excludes tool excerpts. Do not add `--include-tools`
unless the operator separately chooses that broader content scope. Inspect readiness
with `reflect history status --workspace "$PWD"` and use the Sessions UI to check:

- complete user/assistant conversations and interleaved tool/result ordering;
- all-words, exact-phrase and literal-substring search, source links and revisions;
- parent/child navigation, filters, browser Back and narrow/mobile layouts;
- a fresh app launch and browsing/search during analytics refresh;
- metadata-only and unavailable-content states, plus revocation behavior.

To revoke indexed content for this workspace:

```bash
reflect history configure --workspace "$PWD" --no-content
```

Report aggregate observations and failures without publishing private conversation
text, credentials, account details or absolute personal paths. Keep legacy/static/
telemetry-only reader support until the relevant parity checks permit retirement.
See [History usage](../../history.md) for the complete contract.

## Then: one measurable Project Knowledge workflow

Choose questions from ordinary completed work **before** searching: an earlier fix,
a design decision and a validation procedure. Record the expected source session/
message or checked file location first.

For each question:

1. Find the earlier work and follow its source citation.
2. Check later messages for corrections; distinguish a proposal from an accepted
   decision or independently verified result.
3. Inspect the current repository location and freshness/lineage evidence.
4. Inspect an exact reviewed skill version when one exists. Retrieve candidates,
   assess applicability, select the exact version or abstain; a word match is not
   applicability proof.
5. Record retrieved facts, scope, freshness, response bytes, inspection/tool overhead
   and elapsed lookup time. Include irrelevant, conflicting, stale, wrong-workspace
   and no-match controls.

Improve the weakest measured stage. Prioritize useful coverage and relevant retrieval
over new labels, keyword classifiers, graph taxonomy or synthetic confidence.
A successful lookup is not yet evidence of cheaper or faster engineering work.

## Later: prove the learning/reuse benefit

Only after Project Knowledge supplies a real intervention, prepare a fresh bounded native
paired experiment. Freeze source work, exact reviewed skill/version, task sets,
baseline, order, metric, budgets and independent acceptance before execution.

The original value goal requires two successive learning/reuse cycles and at least
10% improvement in the same predeclared elapsed-time or verified-priced-cost metric
on two separate realistic held-out sets, without reduced correctness. Count learning,
consolidation, indexing, retrieval, inspection, execution and every failure.

Preserve [earlier evaluation results](../../evaluation-results.md) and their original
criteria. Earlier synthetic [History timings](../../history-validation.md) predate
the latest native-processing changes; do not present them as fresh measurements for
this head. Existing consumed provider/model scopes stay closed. This plan authorizes
no new paid model starts, merge, release or global instruction deployment.

## Completion checklist at publication

- [x] Implement and locally verify the snapshot-retention correction without
      weakening coverage.
- [ ] Verify the full current-head matrix and publish reviewable commits normally.
- [ ] Complete representative local conversation/search/refresh parity checks.
- [ ] Record bounded Project Knowledge results and controls, including abstentions.
- [ ] Choose the next change from an observed gap, retaining all old evidence.
- [ ] Obtain a fresh explicit bounded scope before any new paid/native value trial.
