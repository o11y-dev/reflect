# Diagnose recorded engineering work

`reflect diagnose` asks a configured model to propose explanations for recorded behavior. It freezes a bounded evidence packet, retains the response and checks its citations. Results are **unverified hypotheses**, with optional proposals to reuse an unchanged exact skill version, update an exact base, create a distinct procedure or abstain.

This adds AI diagnosis to Reflect's deterministic evidence checks. It does not implement an autonomous optimization loop or establish measured benefit. The model has no tools, workspace access or permission to change files. Diagnosis cannot stage instructions, select executable guidance or deploy skills.

## Prepare, inspect and run

Refresh Reflect's captured evidence first. Prepare a scope with an explicit model ID:

```bash
reflect diagnose prepare 'Investigate repeated failed checks and successful counterexamples.' \
  --project-root . --model MODEL_ID --max-output-tokens 2048 --json
reflect diagnose show DIAGNOSTIC_ID --json
```

Preparation uses no model calls or API key. It freezes the database identity, repository scope, literal question, evidence, system prompt, request configuration and hashes in a private directory beside the evidence database. Missing captured evidence or an unpublished canonical revision blocks preparation without creating a scope.

Inspect the frozen `plan.json`, `evidence.json` and `request.json` in `DATABASE.diagnostics/DIAGNOSTIC_ID/` before running. Starting a run sends the frozen question, captured prompt/tool excerpts, scoped skill reference text and repository facts to the selected API endpoint. The backend process must inherit `OPENAI_API_KEY`; restart an existing backend after configuring it. The key is not saved in the frozen request or report.

```bash
reflect diagnose run DIAGNOSTIC_ID --wait --json
reflect diagnose show DIAGNOSTIC_ID --json
reflect diagnose list --limit 20 --json
```

The default endpoint is `https://api.openai.com/v1`; `--base-url` explicitly selects another compatible service. HTTPS is required except for loopback test endpoints. There are no redirects, implicit environment proxies, model substitutions or retries. The response must identify the exact frozen model ID; aliases that resolve to a different ID fail closed. Live provider compatibility and diagnosis quality require separate evaluation.

Each prepared scope permits **one invocation**, including failed or interrupted starts. A missing key or changed evidence blocks execution before reservation. A spent scope cannot run again. Preparing another scope creates a new budget; it is not an automatic retry or authorization to spend. Output is bounded to 256–4,096 tokens, the complete request to 24,000 bytes and provider response retention to 256 KiB. The default whole-request deadline is 60 seconds, configurable up to 120 seconds.

## Evidence and decisions

The packet scans at most 48 recent repository-scoped execution units and retains at most 12, preferring available failed, unknown and passed examples before filling the recent sample. It includes bounded captured requests, tool excerpts, check results, source IDs and independent session roots. These are recorded observations, not independent task acceptance. Selection counts and truncation remain explicit; the sample is not a population success rate.

The packet can also include at most eight scoped current skill versions and three current source-checked repository symbol facts. This inventory is bounded and does not prove exhaustive retrieval or applicability. Oversized records are dropped whole rather than presenting incomplete prerequisites as complete instructions. All source, question and model text remains untrusted data with no instruction authority.

Before retaining a proposal as requiring verification and review, Reflect requires current closed evidence, three distinct independent roots with recorded passing checks, no reported/observed identity or verification conflicts and complete retained request/tool/check context. Updates additionally require a reviewed exact base with historical support. Unsupported historical baselines, weak or conflicting checks, unavailable versions and changed evidence abstain. An unchanged pending base may be proposed for reuse but remains pending review. Passing these structural gates does **not** verify the proposed cause, compatible prerequisites or usefulness.

Canonical publication freshness is checked before and after inference. The revision guard is conservative across the whole database, so unrelated captured changes can also cause abstention. Old reports remain inspectable after source changes or temporary evidence unavailability; source freshness is displayed separately from the original result. Editing frozen inputs or a retained result fails integrity checks.

Raw responses and malformed/error bodies stay in private files. Public reports expose guarded proposals and safe error codes. The Impact tab displays reports on demand, escapes model/source text and makes no model calls. Listing avoids repeated evidence scans; opening a report rechecks freshness.

## Shared inspection and limits

CLI and the dashboard share these authenticated local resources:

- `POST /api/diagnostics`: prepare without inference.
- `POST /api/diagnostics/ID/run`: explicitly queue the single attempt on the agent worker.
- `GET /api/diagnostics?limit=20` and `GET /api/diagnostics/ID`: inspect reports.
- MCP `reflect_diagnostics(identity, limit)`: read-only inspection, with no prepare or run operation.

Backend API 13 is required. An older running backend must be restarted with the current installation. This is a text-only Responses API transport, not a native Codex or MCP coding trial. Automatic evidence capture and completion assessments continue separately; automatic budgeted AI triggering, independent semantic verification and a diagnosis-to-reviewed-intervention loop remain future work.

Reports retain preparation, request/validation elapsed time and provider token buckets, including partial or unknown usage. Prices remain unavailable. These phase timings do not include every end-to-end operation and are not a savings measurement. Future paired evaluations must count source learning, diagnosis, inspection, indexing, retrieval and execution, retain failures and independently check correctness. Scripted transport tests establish mechanics only. Reflect's two-cycle, two-held-out-set value goal remains unproven.
