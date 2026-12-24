# Reflect continuation and computer handoff

## Goal

Continue the engineer/harness learning cycle: work → capture → consolidate →
retrieve and assess → use or abstain → verify → measure → refine or retire.
Prioritize one useful repository-recall workflow before adding more classification,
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
5. Continue with the representative workspace and recall checks below.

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
  H --> R[Source-backed recall]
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

Investigation hypothesis, **not a confirmed diagnosis**: macOS `clonefile` can
preserve the source file's modification time. `_collect` currently sorts snapshot
files by `st_mtime_ns`; equal or preserved times may select the wrong predecessor.
Check lease behavior too. Do not weaken the retention assertion or add sleeps to
hide ordering problems.

### Implemented correction; closing validation pending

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
upgrade. Keep the original macOS contract and complete the current-head validation;
the preceding CI failure describes the baseline rather than a completed fix claim.

Execution steps:

1. Reproduce the failing test on macOS. Add a portable deterministic regression
   for equal/preserved file times or the actual cause found during diagnosis.
2. Establish which generations are logically current, previous and leased.
   Verify that all active leases protect their snapshots.
3. Make the smallest correction to publication/collection ordering or lease
   handling. Keep current/previous retention and crash/partial cleanup intact.
4. Run the complete snapshot tests, then the full suite and required checks from
   AGENTS.md. Test both clone and backup paths; do not replace a logical ordering
   guarantee with incidental UUID or directory iteration order.
5. Push normally to the existing branch. Recheck the latest head's complete CI
   matrix. Retry an allocation-cancelled job only after its run is complete and
   only if that run still validates the current head. Do not rerun successful jobs
   or keep retrying an actual test failure unchanged.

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

## Then: one measurable repository-recall workflow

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

Improve the weakest measured stage. Prioritize useful coverage and relevant recall
over new labels, keyword classifiers, graph taxonomy or synthetic confidence.
A successful lookup is not yet evidence of cheaper or faster engineering work.

## Later: prove the learning/reuse benefit

Only after recall supplies a real intervention, prepare a fresh bounded native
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

## Completion checklist for this continuation

- [ ] Resolve the macOS snapshot-retention failure without weakening coverage.
- [ ] Verify the full current-head matrix and publish reviewable commits normally.
- [ ] Complete representative local conversation/search/refresh parity checks.
- [ ] Record the bounded useful-recall results and controls, including abstentions.
- [ ] Choose the next change from an observed gap, retaining all old evidence.
- [ ] Obtain a fresh explicit bounded scope before any new paid/native value trial.
