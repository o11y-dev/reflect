# Test Reflect guidance on engineering work

Reflect's local evaluation kit compares the same engineering task with and without **additional scenario guidance**. Independent acceptance checks establish correctness. Time, reported tokens and optional cost estimates help you decide whether a routine is useful enough to keep.

The original six packaged scenarios use curated procedures. The connected historical pilot below discovers a skill from actual native sessions. The kit measures the value of the supplied guidance; it does not measure the whole Reflect product, developer productivity or real-world savings automatically. A tie, regression or incomplete result is useful evidence too.

See the [recorded pilot results](evaluation-results.md) for the earlier unsuccessful API-harness experiment, current native checkpoint and remaining evidence limits.

## Start with one useful question

Choose a recurring engineering task and write down what a correct result means.
Then use the [Project Knowledge workflow](project-knowledge.md) to find supporting
earlier work and check whether an additional fact or reviewed procedure is
available. Freeze the task, independent checks, assignment order, resource scope
and extra guidance before starting a live run.

Use the [model-free demo](#start-without-model-calls) to inspect the report format,
the [bounded live-trial steps](#plan-a-bounded-live-trial) to prepare a comparison,
and [Read a result honestly](#read-a-result-honestly) to interpret it. All learning,
lookup, inspection and execution costs count. An accepted task or a faster failed
run alone does not establish a useful improvement.

Before a memory trial, run the read-only [availability check](#plan-a-bounded-live-trial).
Location facts currently cover observed Python definitions, and agents must request
them through context; an available fact is not proof that it was used. Skills
require inspection and explicit selection of an exact reviewed version.

Retrieved material remains untrusted reference data and cannot authorize commands.
The [technical contracts](#technical-contracts) explain coverage, freshness,
injection safeguards and delivery limits. [Skill maintenance](#propose-skill-maintenance)
explains how proposed updates remain separate from review and deployment.

## Start without model calls

```bash
reflect evaluate list
reflect evaluate show retry-recovery
reflect evaluate demo --output ./reflect-demo
reflect evaluate report ./reflect-demo --format markdown
reflect evaluate report ./reflect-demo --format html --output ./team-demo.html
```

Open `reflect-demo/report.html` or `team-demo.html` in a browser. No server, account, telemetry database or network assets are needed. `demo` applies the same known reference repair to both variants: all six cases should tie. The simulation banner stays in every human-readable report. Demo process time is reference-script execution, not agent or engineering productivity. Usage and USD estimates remain unavailable.

## Pick a value question

| Case | Engineering question | Acceptance |
| --- | --- | --- |
| `retry-recovery` | Does diagnosis before retrying help recover a failing configuration path? | Defaults, valid settings, invalid values and caller data remain correct. |
| `repository-navigation` | Does locating the public API's real implementation prevent unrelated edits? | Lookup behavior changes correctly while another normalization API stays unchanged. |
| `change-verification` | Does checking boundaries improve feature correctness? | Empty/partial inputs, generators and invalid batch sizes are checked independently. |
| `security-regression` | Does a security checklist fix unsafe paths without breaking valid ones? | Path escapes, links and ambiguous inputs fail; valid nested paths work. |
| `team-handoff` | Does using documented project knowledge improve a change? | Existing slug conventions, event fields and validation remain consistent. |
| `no-change` | Does guidance avoid needless changes to correct code? | Stable deduplication still works; the reference solution changes nothing. |

All requirements and project conventions are available to **both** variants. `show` lists the public inputs, common task, allowed edits and exact extra guidance. The trusted checker and reference solution stay outside the agent workspace. Acceptance establishes the stated case behavior, not general software quality.

The kit currently reports wall time and correctness. It does not count wasted reasoning steps, establish that an agent followed guidance, or turn a scenario's value question into a measured benefit automatically.

## Plan a bounded live trial

For a repository-memory or selected-skill experiment, inspect available extra context before spending on a pair:

```bash
reflect evaluate preflight "Find PreparedRequest.prepare_body" --path /path/to/repository
```

This read-only check calls no model and starts no task or job. It returns JSON and exits 2 when no additional intervention is available or context cannot be checked. `--skill-version VERSION` checks an exact version explicitly chosen by the caller against existing review, installation, file and scope guards; it does not choose a skill automatically or verify semantic applicability. Ordinary project instruction files and retrieved workflow candidates do not count as extra repository memory. A positive result shows availability at inspection time, not future selection, delivery, adherence, correctness or permission.

An experiment specifically measuring empty-context overhead can declare `--purpose empty_context_overhead`; its report still says `status=empty`. This flag does not bypass unavailable or invalid selection states. The shared API is `POST /api/evaluations/preflight` with `question`, `path`, optional `skill_version_id` and `purpose`.

Database-backed harnesses can call `EvaluationService.preflight` immediately before reserving a model invocation and stop when `can_compare` is false. CLI, API and paired runs compare the pinned publication with an independent canonical revision after retrieval; changed or missing revisions return `status=unavailable` with no memory/version references. The lower-level `ContextPreflight.require` reads only its supplied connection, so its caller owns publication freshness.

The report includes inspection time, input hashes and compact memory/version references, withholding source text and instructions. Preflight is a point-in-time inspection, creates no budget and does not authorize execution.

The paired evaluation runner now checks every selected case before allocating a trial, preparing its workspace or calling the model-budget callback. Skill comparisons revalidate the frozen reviewed version, current installation and published evidence against the live canonical revision. A selected version that fails cannot be replaced by another skill or by an unrelated memory fact. Guided availability is checked again after materialization, before starting the model; baseline workspaces still omit the skill file. Availability remains separate from the harness's actual applicability decision, exact selection and observed delivery.

Curated comparisons inspect their frozen nonempty scenario guidance; they do not claim learned memory or skill availability. To permit an empty scenario-guidance control, freeze `--comparison-purpose empty_context_overhead` in `evaluate plan` or `evaluate run`, or supply `comparison_purpose` when creating a saved plan. Saved plans cannot be overridden at execution. Source-only acquisition does not perform an intervention comparison. Custom repository-memory harnesses must still call the context guard themselves; there is no memory-only transport in this runner yet.

Preflight receipts append to the evaluation artifact with hashes, case IDs, scope/question hashes, exact version references and inspection time. Reports retain blocked checks, zero-start retries and late changes. At most 64 initial checks are retained per plan; a trial that has started cannot replay. A late blocked guided setup can occupy an evaluation attempt allocation while consuming no model start; its acceptance stays unknown. Initial inspection time is additional to task totals; guided rechecks are included in those totals. Phase timings exclude receipt/report persistence, which an end-to-end evaluation must count too. An old artifact without these receipts remains unverified by this guard. Backend API 16 requires restarting older running backends.

With an authenticated Codex CLI that supports `--ephemeral`, `--ignore-user-config` and `--ignore-rules`, replace `YOUR_MODEL` with your selected model:

```bash
reflect evaluate plan --agent codex --model YOUR_MODEL \
  --scenario retry-recovery --repeats 3
reflect evaluate run --agent codex --model YOUR_MODEL \
  --scenario retry-recovery --repeats 3 --output ./retry-pilot
```

`plan` invokes no agent. It prints the frozen settings, hashes and assignment order. `run` invokes the configured agent and may incur provider charges. Defaults are one case (`retry-recovery`), one pair and a 180-second deadline per invocation. Each independent acceptance check has a separate 30-second limit. Repeat `--scenario` to include more cases; `--repeats` accepts 1–20. `--seed` freezes randomized order within pairs. The selected model is recorded as **requested**, not verified server identity.

The runner supplies identical initial repository files and common instructions. Only the guided prompt receives the recorded guidance suffix. Baseline means this runner delivered no additional scenario guidance. It does not prove the absence of every provider instruction, memory, tool or external context. Codex uses fresh workspaces, ephemeral sessions, ignored user config/rules and its workspace-write sandbox; authentication remains inherited.

No paid trial is run by `list`, `show`, `plan`, `demo` or `report`. This kit does not install or alter your agent configuration.

## Use another local agent

Create `runner.json` with an explicit argv list. The program receives its prompt on stdin and runs in the fresh task workspace. Use an absolute executable/script path if it is not on PATH; relative file paths resolve inside that workspace.

```json
{
  "command": ["/absolute/path/to/your-runner", "--noninteractive"],
  "model": "your-requested-model",
  "output_format": "plain"
}
```

```bash
reflect evaluate plan --agent external --runner-config ./runner.json --scenario no-change
reflect evaluate run --agent external --runner-config ./runner.json \
  --scenario no-change --output ./external-pilot
```

There is no shell interpolation. Configure isolation, noninteractive execution and model selection in your adapter. External configuration is unverified. Filesystem guards check the workspace identity, links, protected files, unreadable paths and unexpected trial-directory writes. They are not an OS sandbox: a malicious external command can write elsewhere on your machine. Use trusted commands and configure their own containment. Inherited environment/authentication is available to the selected process; it is not copied into reports. Plain output provides no supported usage counts. Use `codex_jsonl` only for an adapter that actually emits Codex's native turn/completion/usage protocol; those counters are labelled external-reported in private evidence. A JSON answer claiming success never replaces acceptance.

## Claude Code through LiteLLM and OpenAI

Claude Code can use the existing OpenAI key through a LiteLLM gateway. The tested
route is **Claude Code → LiteLLM Messages-to-Responses translation → OpenAI**.
Keep the harness name separate from the underlying provider/model; a Claude Code
run on this route does not use an Anthropic Claude model.

Follow [LiteLLM's integration setup](https://docs.litellm.ai/docs/proxy/client_setup/claude_code)
to pin a gateway model alias, endpoint and local credential. Keep the OpenAI key
in the gateway/upstream owner rather than the coding child. Use the existing
external argv/stdin runner for a compatibility plan, with `output_format: "plain"`.
Do not label Claude's stream as `codex_jsonl`: its counters use a different format.
Native terminal success and independent acceptance remain separate requirements.

The ordinary external report leaves usage/USD unavailable. Retain the native
recording and upstream usage receipt separately, verify cache buckets and actual
model identity, and use prices for the provider that executed the request. A
native client's cost estimate for an unrecognized routed model can be inaccurate;
it is also not a hard pre-request spending limit.

Before a live run, verify effective sandboxing with the selected CLI and its
dependencies. The tested CLI can fall back to unsandboxed shell execution when a
dependency is missing, despite enabled sandbox settings. Use a fresh bounded
scope and isolate the two arms' native state. The [dated gateway checkpoint](evaluation-results.md#claude-code-through-litellm--25-december-2026)
records the passing transport checks, three accepted repairs and one incomplete
attempt. Its curated cases do not establish learned-memory or skill-reuse savings.

## Optional explicit cost estimates

Without a rate card, USD totals stay unavailable. Supply your own quote, including its source; these example numbers are illustrative, not provider prices:

```json
{
  "model": "YOUR_MODEL",
  "input_per_million": 1.0,
  "cached_input_per_million": 0.25,
  "output_per_million": 2.0,
  "source": "Illustrative test quote; replace with your dated provider rate"
}
```

Pass `--rate-card ./rates.json` to `plan` and `run`. The model must match the requested model exactly. The three buckets treat native input as inclusive: uncached input is input minus cached input, with no extra invented cache-write charge. Quotes, hashes and exact native counters stay in local evidence. Shared reports expose the rates and quote hash; the free-text source stays local because it may contain private paths.

Every failure's known cost belongs in the total. For example, five baseline attempts at $0.01 with five accepted tasks cost $0.01 per accepted task. Five guided attempts at $0.007 with only two accepted tasks cost $0.0175 per accepted task: 30% cheaper attempts, 75% more expensive accepted work. Complete native zeroes remain zero. Missing counters are never zero-filled.

## Read a result honestly

Inspect correctness before resources:

1. Check **recorded / planned** attempts, unknown outcomes and complete pairs. Both accepted, baseline only, guided only and neither describe the matched outcomes; they do not declare a winner.
2. Check each case separately. The overall acceptance summary weights cases equally. Small toy cases establish mechanics; repeat with representative tasks before adopting a routine.
3. Check usage and price coverage. Known partial subtotals are descriptive. Complete totals require all planned observations. Cost per accepted task stays unavailable when cost or acceptance is incomplete, or when nothing was accepted.
4. Inspect measured agent, acceptance-check and total durations separately. Medians, p90 and observation counts are available; wall time includes process overhead. This is not time saved by an engineer.
5. Read the local audit when something fails. Nonzero exits, timeout, excessive output, protected-file edits, links and incomplete native output remain explicit states. There is no automatic benefit score or claim of statistical/causal certainty.

A tie can mean the common task was already sufficient. A negative result can mean guidance distracted the agent, added overhead or failed to address the failure mode. An incomplete trial means collect the missing evidence, not assume success or no cost.

## Run a team pilot

Choose one recurring problem from reviewed work, such as changing the wrong layer or missing a security edge case. Agree on acceptance and the reusable procedure before running. Keep requirements and initial files identical across variants; do not hide a needed policy from baseline. Choose a model, deadline, repetitions, seed and pricing assumptions your team can afford. Set a concrete adoption criterion, for example: all mandatory security cases pass, with no loss of acceptance and acceptable resource cost on the selected cases.

Run the packaged demo together first, then a small live case. Inspect the paired outcomes and failures together. Share `report.html`, `report.md` or `report.json`, which contain aggregate outcomes, case metadata and hashes. Review your custom case titles/value questions and model names before sharing; those are intentionally public report metadata. Fields containing recognizable absolute local paths are replaced with a hash label. Keep the whole experiment directory private: SQLite, prompts, workspaces and agent/check logs are local audit material. No upload happens automatically.

Adapt a trusted local pack when you need realistic team tasks. Copy a packaged case directory from `reflect/data/evaluation/` in the installed distribution. A pack can be one case or a directory of case directories:

```text
my-pack/my-case/
  scenario.json       # schema_version=1, id/title/audiences/value_question/editable_paths
  task.md             # common task; every requirement is public
  guidance.md         # exact extra procedure
  oracle.py           # trusted checker; argv[1] is the submitted workspace
  workspace/          # public starting files, including requirements/docs/tests
  reference/          # a verified solution, for demo and pack validation only
```

```bash
reflect evaluate --scenario-dir ./my-pack list
reflect evaluate --scenario-dir ./my-pack show my-case
reflect evaluate --scenario-dir ./my-pack demo --output ./pack-check
reflect evaluate --scenario-dir ./my-pack run --model YOUR_MODEL \
  --scenario my-case --repeats 3 --output ./team-pilot
```

When copying a built-in case, update its manifest `id` to `my-case`, title and value question, then adapt its public task, workspace, guidance, reference and checker together. Run the demo to verify the reference passes before spending live-agent calls.

The optional manifest `acceptance_protocol` defaults to `exit_code`, preserving the custom checker contract below. Built-in cases use `unittest_receipt`: the runner supplies `argv[2]` for a small JSON receipt written only after a nonempty unittest suite finishes (`{"passed": true, "tests_run": N}`). A missing receipt is an acceptance error; an early zero exit cannot establish success. Keep this protocol when adapting a built-in oracle, or explicitly choose `exit_code` for your own trusted checker.

Custom acceptance code is trusted local Python, executed after the agent with a restricted environment, not a sandbox for hostile code. It must exit zero only for acceptance and import submitted modules explicitly from `argv[1]` (Python runs with `-I -B`). Keep every reference change within `editable_paths`; all other public files must remain identical. Files must be UTF-8, regular, relative, without links or `.git` paths; bounded pack sizes prevent accidental giant imports. The six built-in starter/reference tests show the expected pack contract.

Guidance should reuse complete, current file contents already in the agent context, including complete successful edits. Ask for a file read only when content is missing, truncated or invalidated by an external change. Retrieval should fill an evidence gap, not repeat context the harness already supplied. Keep public and independent checks intact.

Change one guidance procedure at a time. Compare the per-case evidence, improve the procedure and run a new experiment directory. No resuming or pooling incompatible experiments is supported. Preserve negative/control cases as well as successful examples; team adoption should remain a reviewable decision, not an automatically generated ranking of engineers.

## Evidence and recovery

Each output owns `plan.json`, `evidence.sqlite3`, `trials/` and three reports. SQLite schema 1 is separate from Reflect's normal telemetry database; commands do not start its backend or modify production guidance assessments. The original runner version is retained when reports are regenerated. A plan hash fixes adapter settings, case/input/guidance versions and order. Changed or incompatible evidence is rejected when reading.

Ctrl-C terminates the current process group and preserves an interrupted attempt. A crash can leave a started record; it remains unknown. Regenerate a partial report with `reflect evaluate report OUTPUT`. Existing directories and export files are never overwritten. Choose a new output for a rerun. Agent and acceptance stdout/stderr retention is bounded to 2 MiB each. Keep private logs if you need to diagnose a failure; reports never reproduce them.

## Connect real Codex sessions to a reviewed Reflect skill

The historical Reflect pilot adds the missing discovery/reuse cycle. It uses three source tasks and three distinct held-out tasks from a frozen Reflect revision. Both arms see the same public requirements and checks. The isolated project is reset to the same path between sessions, with a fresh Git snapshot and no source history or remotes. Your source checkout remains the input to the snapshot.

Use the installed package and an authenticated native Codex CLI. Keep the output outside the source checkout. The default database is a private sibling of the output directory. A CLI pilot requires a dedicated database and persists a scoped-only refresh policy across backend restarts; use that same database for every following command.

```bash
reflect evaluate pilot prepare --source-root /path/to/reflect \
  --output /tmp/reflect-value-pilot --model YOUR_MODEL
# Preparation freezes inputs and makes no model calls. Collection starts paid work.
reflect evaluate pilot collect PILOT_ID --db-path /tmp/reflect-value-pilot.db
reflect evaluate pilot show PILOT_ID --db-path /tmp/reflect-value-pilot.db
```

Collection records three actual native sessions, queues a refresh of only their identified copies, then queues actual model discovery. Follow the returned discovery job with `reflect jobs wait JOB_ID --db-path DB`. All phases request the same model at low reasoning effort. The default cap is ten process starts: three source sessions, one discovery call and six held-out attempts. Failed, interrupted and timed-out starts count too; there are no automatic model substitutions or paid retries. Each invocation has a 180-second deadline by default.

Discovery may find no eligible evidence or produce no valid skill. In that case the pilot reports **blocked**, retains receipts and stops. It does not seed a candidate or manufacture a win. If a candidate is produced, inspect its source sessions and exact skill instructions in Skills, then use the existing review and application flow for that isolated project. Approval and deployment remain real prerequisites for context delivery.

```bash
# Freeze the exact reviewed version from this pilot. No model calls.
reflect evaluate pilot plan PILOT_ID --version VERSION_ID --db-path DB
# Execute the saved plan without overriding its settings.
reflect evaluate run --plan EVALUATION_ID --db-path DB
reflect evaluate inspect EVALUATION_ID --db-path DB
```

Guided trials that choose a workflow use real `reflect_context` and `reflect_complete` calls tied to the native Codex thread. A caller with no applicable workflow may continue without those calls. Reports retain missing delivery and completion coverage; absence of calls is not inferred to be correct abstention or successful guidance. Independent acceptance and the full guided-arm overhead still count, and a guidance benefit cannot be claimed from absent delivery. Baseline trials have no additional Reflect MCP server. Both arms retain native sessions. Source receipt IDs, reviewed version/content hashes, actual delivery, completion claims and independent acceptance remain separate facts. Completion claims alone never establish correctness or adherence.

Guided cycle trials also install and explicitly activate the shipped
`$reflect-history` reference before protecting their inputs and require the MCP
server to start successfully. Merely listing a skill does not load its full instructions. History
can retrieve earlier repository investigations without selecting a workflow or
starting a tracked task. Consent and available source coverage still apply. The
per-trial `history-retrieval.json` records successful source-message reads with
session, revision, ordinal and content hash; search hits and agent claims alone
do not establish retrieval or application. Verify current correctness separately
and include retrieval overhead before attributing any benefit to History.

Skills shows compatible pilot/version choices, freezes plans without running them, and offers an explicit **Run frozen plan** action. Skills and Impact read the same controlled report as CLI and the read-only `reflect_evaluations` MCP tool. Controlled comparisons have their own section; normal before/after Impact retains its existing cohort and sample requirements.

Source acquisition and discovery usage/time appear as setup overhead. Ongoing cost per accepted task includes failed trials and excludes setup; native task totals already include MCP overhead. Missing counters or a missing explicit rate card leave totals unavailable. Three pairs are a small controlled sample, with no automatic winner, confidence verdict or extrapolated ROI.

For the packaged curated scenarios, `reflect evaluate plan --save --demo --scenario no-change --db-path DB` creates a durable no-cost simulation that can also be run and inspected through these shared surfaces. API clients use version 16. Artifact schema 2 adds frozen treatments and invocation budgets; upgrade schema-1 evidence explicitly with `reflect evaluate migrate DIRECTORY`, which preserves its original SQLite evidence before migration. Canonical telemetry uses schema 75, including the resumable saved-project repair queue.

A failed preflight with zero recorded attempts shows its durable error in the controlled view. Correct the prerequisite and explicitly retry the frozen plan; a repeated idempotency key still refers to its original job. Once an attempt exists, submission does not replay that plan or bypass the invocation budget. Portable exports include observed guidance-delivery states and MCP completion coverage independently of acceptance. A matching full-version `reflect_explain` retrieval upgrades a truncated context delivery; retrieval alone does not establish adherence. The pilot's explicit 180-second limit does not shorten ordinary discovery or loop builds, which retain their existing 1,800-second default.


## Choose native Codex credentials explicitly

Native evaluations use their current CLI configuration by default. To freeze per-execution use of `OPENAI_API_KEY`, prepare a new plan with:

```bash
reflect evaluate plan --model MODEL_ID --authentication openai_api_key
```

Preparation makes no model call and saves no credential value. The mode freezes the API endpoint from `OPENAI_BASE_URL`, or `https://api.openai.com/v1` when unset, and passes it through Codex's explicit base-URL override. HTTPS is required except for loopback test endpoints. A run copies the key into the child process's `CODEX_API_KEY`; the parent environment and global login configuration are unchanged. Native shell configuration requests exclusion of both key variables from tool subprocesses. This uses Codex's documented per-execution API-key interface; server access and model availability still require an actual authorized run.

The shared plan API accepts `authentication: "openai_api_key"`; CLI/API/report inspection exposes the configured mode and endpoint hash without a key. It is supported only by the native Codex adapter. A missing key fails setup before the model-budget callback; an attempt allocation may still be retained with unknown acceptance. Existing started plans cannot replay, and a saved authentication choice cannot be overridden at execution. API 16 requires restarting older backends. Backend processes must inherit the selected key when they start.

The connected source-learning pilot accepts the same choice at preparation:

```bash
reflect evaluate pilot prepare --output ./new-pilot \
  --source-root /path/to/reflect --model YOUR_MODEL \
  --authentication openai_api_key
```

Choose a model that your selected provider actually supports. An invocation limit
counts native harness starts; each start can make multiple provider requests. It
does not enforce a dollar limit. Inspect provider spending controls and the frozen
scope before execution, and keep failed or interrupted starts in the record.

Preparation calls no model. The new pilot freezes its credential source and API
endpoint for source capture, skill discovery and the later comparison; changing
`OPENAI_BASE_URL` afterward does not change that frozen endpoint. Keys remain in
the child environment and are excluded from the native shell environment. Status
exposes the configured mode and endpoint hash, not a credential or proof of a
successful native run. Previously frozen pilots retain their recorded behavior
and consumed budgets.

This setting does not grant a new model budget. Code and scripted process tests verify argument/environment handoff, not live authentication, native completion or savings. Memory capture recognizes the canonical `gen_ai.client.tool.input` field emitted by native ingestion. A present malformed, empty or pathless canonical payload does not fall back to a conflicting legacy alias. Native Codex completed `FileChange` items now supply structured file observations as well. Shell text still does not seed observations; native formats without explicit paths remain uncovered.

After installing an updated branch, restart an existing backend before refreshing
its data. Native Codex decoder 9 reparses available Codex sources once to recover
these observations; other providers and History checkpoints remain unchanged.
Scoped evaluation refresh publishes repaired derived data even when the saved
recording hashes are unchanged. Inspect the [dated checkpoint](evaluation-results.md)
before treating available facts as evidence of savings.

## Technical contracts

These details support implementation and audit work. Start with the runnable
workflow above when evaluating a procedure for the first time.

Repository location memory is automatic during normal refresh: Reflect indexes Python definitions in files identified by structured captured file operations, within the selected analysis sessions. It examines at most 5,000 steps and 100 files of at most 1 MiB per refresh; unchanged files reuse their existing index. It does not scan unobserved repository files or infer paths from shell commands. Other languages and observations without a structured file path currently produce no location memory.

The existing CLI `ask`, API context and MCP context paths return compact locations when the question contains an indexed identifier with code syntax: capitals, underscores, backticks, a call or a dotted reference. Plain words such as “text” do not retrieve a same-named method. Retrieval is deterministic identifier matching, not semantic classification or a confidence estimate. Every returned fact retains its source session, step, repository-relative path and current file hash. Stale sources, missing source sessions, other workspaces and paths or dotted module names already present in the question are suppressed. Facts describe locations only; they do not select skills, prescribe fixes, or establish that a past change succeeded. Agents must still call the existing context interface to receive these facts. Real paired measurements are needed before claiming savings.

Retrieved memory is untrusted reference data. Context and memory inspection expose `trust_level=untrusted_data` and `instruction_authority=none`; a validated source is fresh, not approved or safe instructions. MCP and the packaged skill prohibit promoting embedded text to higher-priority instructions or permission. Existing task authorization and the exact selected-skill rules continue to govern actions.

Symbol context is bounded JSON containing only a relative path and current definition names; comments, docstrings, source bodies and stored prose are excluded. Symbol lookup verifies captured session/step/workspace lineage, the current file hash and AST definitions, so stored symbol/path metadata cannot invent locations. Source names are limited to 128 characters, returned JSON to 3,000 characters and relative paths to 512 characters. Paths accept alphanumeric characters, spaces, dots, underscores and hyphens; control characters, bidi controls, shell syntax and markup delimiters are excluded. Source reads use directory descriptors and no-follow opens to reject links and replacement races, and fail closed where those primitives are unavailable. The index is regenerated on refresh after a format change. These structural checks reduce injection risk; they do not prove that every consuming model will resist every malicious identifier or other untrusted input.

Explicit session-source discovery retains bounded prompt context and recent tool inputs, results and observed exit codes. Source truncation and excerpt limits remain visible in the authoring evidence. A captured passing check does not establish task acceptance or promote a session-only draft into a verified procedure.

When the authoring packet exceeds its byte limit, discovery first reduces intermediate invocation context across sessions while retaining opening and latest observations. Omission flags remain visible; whole source sessions are excluded only when the reduced context still cannot fit.

For a complete captured invocation window, explicit discovery omits derived tool-flow/recovery summaries and shell-command summaries already represented by complete command text in the retained observations; the omission is marked. Unique commands and summaries covering a partial invocation window are retained. Under byte pressure the largest middle excerpt across sessions is removed first, keeping the opening and latest two observations. This favors retaining more bounded observations without classifying tool names or claiming that every edit or its full text can always fit.

For an exact skill version, use `reflect skills show VERSION --view applicability --json`, `GET /api/entities/VERSION?view=applicability`, or `reflect_explain(entity_id=VERSION, view="applicability")` to inspect bounded preconditions and abstention conditions without loading the instruction body. The result is explicitly `unassessed`; a text match does not establish applicability. An incomplete preview requires inspection of the full version before deciding. The `instructions` view retrieves the exact stored Markdown and content hash without loading the evidence graph, usage or measurement payload. The default `full` view retains the complete review evidence.

Discovery authoring requests a specific mechanism and target, a runtime body within 120 words without duplicated instruction arrays, and historical outcomes in the evidence object. This is an authoring instruction, not a measured improvement or a semantic classifier. Previously stored guidance and unfavorable evaluations are preserved.

Cursor authoring requires a CLI with read-only ask mode, native sandboxing and `--output-format stream-json`. The shared discovery job captures output with a timeout and size limit. It requires one initialized session, a final assistant body and an explicit successful terminal record; plain text, truncated streams, mixed session IDs and tool-result bodies cannot substitute for completion. Native output is retained privately in the authoring receipt directory. A zero process exit with incomplete native output records a failed receipt while preserving the actual exit code.

Discovery job arguments may set `agent="cursor-agent"` and `model="auto"`. An explicit route must match Cursor's read-only model catalog and reported initialization label. `Auto` describes the routing policy; its underlying model identity remains unknown. Authentication, catalog membership and a successful local sandbox check do not establish account entitlement or usage capacity. Raw usage metadata is retained but its semantics are unverified, so Reflect supplies no token totals or price for this transport. Receipt elapsed time covers the child invocation; complete experiments must also count catalog checks, evidence preparation, persistence and runtime delivery overhead.

These authoring contract tests use scripted protocol fixtures. They do not establish successful native source capture, skill delivery, either learning/reuse cycle or savings. The authenticated Cursor Auto experiment remains blocked by the account usage limit; the earlier Composer entitlement rejection, failed starts and historical negative measurements remain unchanged. Full native Cursor capture and controlled evaluation still require live verification under a fresh bounded scope.

Context ranking uses its lexical heuristic only to retrieve candidates. Before deciding whether to start a task, the caller can search `reflect_skills` and inspect an exact `current_version_id` with the compact applicability view. Use `match_mode="any_terms"` for task-language queries: it matches metadata words and ranks by distinct matched words, with exact-slug and name-prefix matches first. The default `all_terms` mode retains strict substring matching. The same mode is available through `GET /api/skill-search` and `reflect skills --query QUESTION --match-mode any_terms`. Both modes preserve registry filters, report matched terms and leave applicability unassessed; neither searches instruction bodies or selects a version. The caller assesses the mechanism, target, preconditions and abstention conditions against task context already available, then supplies `skill_version_id` to `reflect_context` or `POST /api/context`. Missing or truncated conditions require more inspection or abstention. With no explicit version, context contains no executable workflow steps or selected-skill reference. A frozen evaluation pin constrains the caller's choice; it does not select a skill implicitly. If no workflow applies and local context or tracking is not independently needed, the caller continues without context/completion calls. Once a task has started, it must still be completed even if context is empty.

CLI `reflect ask --skill-version VERSION` and `POST /api/answers` use the same read-only selection path without starting a task. The server checks the exact version against the current reviewed workflow, active installation hash and current artifact content in the requested project. It uses the same text-hash convention as deployment, including universal newlines. Selection retrieves that version's instructions without refreshing the registry or loading its evidence graph. `applicability_basis=caller_selected` persists with task references and completion reports; it identifies the decision's provenance without proving semantic applicability, adherence, or acceptance. Historical references without that field retain unknown selection provenance. No internal classifier call is made. Backend API 16 preserves the selection, search-mode and untrusted-memory contracts and adds typed task-status learning-receipt references.

Any subsequent paired experiment must include registry/preview/instruction requests, tool definitions and server instructions in guided overhead. This delivery change is not evidence of a resource or correctness benefit. The previous paid pilots and their unfavorable outcomes remain unchanged; new paid authoring or trial starts require separate authorization.

## Propose skill maintenance

After captured work has produced independent observed checks, opt into maintenance assessment:

```bash
reflect skills discover --maintenance --agent YOUR_AUTHENTICATED_AGENT \
  --project-root /path/to/repository --period all --json
```

This uses the existing durable discovery job and selected authoring CLI. When authoring is needed it may use the harness's provider budget. Inspection skips authoring entirely for weak source evidence, a current version without a new independently checked session root, or an ineligible base. It does not create or expand an experiment budget. The mode requires canonical project evidence; explicit demo/OTLP/session-directory discovery remains separate.

Inspect `maintenance_decisions` in the returned job or `reflect jobs show JOB_ID --json`. Every decision records its source execution/session references, checked count and reason. Updates identify the exact base skill ID, version ID, content hash, candidate and review revision, plus new checked roots. New and changed drafts retain that decision in their review content; the job also identifies the proposed candidate and skill. Reuse keeps the body/version unchanged. Reusing a pending proposal still requires review and does not make it executable.

The deterministic guards route four outcomes:

| Decision | Guard and effect |
| --- | --- |
| Reuse | Keep the exact current instructions, including when no new independent checked evidence warrants authoring. This is a maintenance decision, not task selection. |
| Update | Propose changed instructions for the same scoped procedure, with the same name, behavior, preconditions and abstention conditions, and at least one new independently checked session root. Preserve the active version and file. |
| Create | Propose a skill when the checked scoped procedure has no known registry/workflow base. It remains pending review. |
| Abstain | Insufficient, stale or invented evidence; changed base; different prerequisites; ambiguous proposals; unreviewed base for a rewrite; missing registry state; or incomplete inspection. Returning to an older instruction body also requires explicit review rather than silently rebinding its history. |

The planner shares staging's normalization and canonical citation validator. Source checks require at least three independent session roots; observed passing checks remain separate from independent task acceptance and measured benefit. Old baseline citations are revalidated separately from the compact recent source sample, so sampling cannot erase the comparison's original support. The exact registry snapshot is checked again after authoring. Model-supplied maintenance metadata cannot approve a proposal or override computed provenance.

Assessment considers at most eight procedure groups, 100 current registry matches per group and 8,000 bytes of complete existing instruction fields. Discovery retains its 16,000-byte prompt cap and drops whole groups with their inventory rather than silently truncating prerequisites. Historical evidence and existing skill text remain untrusted reference data. `semantic_compatibility=unassessed` is intentional: structural identity and equal prerequisite text do not prove semantic compatibility. A reviewer must assess the actual change before deployment; future tasks still require applicability inspection and selection of an exact eligible version.

This mode is a proposal step. It does not add a semantic classifier, establish observed use, or prove two learning cycles or productivity gains. Existing ordinary discovery is unchanged. No new paid trial or skill deployment is authorized by these local mechanics checks.

Task completion now records a separate model-free assessment automatically, in the same canonical transaction as completion. A passing completion claim without captured checks produces abstention. Normal refresh reassesses affected completed tasks after canonical evidence is current, preserving the earlier receipt and updating the task's `learning_assessment_id`. Identical inputs reuse their receipt; returning to an earlier state preserves that original receipt rather than rewriting history. Refresh reports `skill_completion_assessments`, an overflow flag, and `skill_completion_assessment_seconds` so this work stays visible in overhead.

Inspect the receipt without starting a task or job:

```bash
reflect skills learning TASK_OR_ASSESSMENT_ID --json
```

The same content is available through `GET /api/entities/ID` and `reflect_explain(entity_id=ID)`. A task's full explanation includes its latest assessment. The receipt includes source references, exact base-version decisions when available, recorded check state, freshness and a bounded evidence graph. Graph edges distinguish explicit caller selection from historical offers with unknown selection provenance; captured skill references retain their actual evidence class and known version. References and check results do not prove adherence or causal benefit. Source changes mark old receipts stale; removing the task makes its receipt unavailable. Inspection writes no state and withholds skill bodies and private task text.

The hook never invokes an authoring model, stages instructions or deploys skills. An eligible procedure that still needs a proposed body records `abstain` / `proposal_authoring_not_requested` with `authoring_required=true`; use separately authorized maintenance authoring to prepare the reviewable change. Weak, conflicting or unmatched groups continue to abstain. Independent task acceptance stays unknown: an agent's outcome/verification report and captured passing commands are separate evidence.

Bounds are 100 completed tasks per affected refresh scope, 60 receipt references, 64 graph nodes, and bounded check/file/usage excerpts. Overflow is explicit; large historical backlogs can retain stale assessments beyond that refresh limit. Workspace evidence packets are shared within one refresh batch, never cached across later source changes. A span named Stop alone is insufficient: closure requires structured observed terminal evidence. Keyword grouping remains a limitation: rule version 3 uses a captured single task intent whose own keyword support meets the existing minimum to disambiguate subordinate validation, while captured mixed intents remain mixed. Scores, boundary-source caps and the 0.65 eligibility gate are unchanged; single-keyword weak cases can still abstain. Weak intent does not replace the existing keyword group, and a remaining intent/group disagreement still blocks procedure consolidation. Upgrade queues acknowledged evidence for regrouping and downstream reassessment without raw-event replay. Frozen cohort membership is retained and affected measurements revalidate. Receipts bind the rule revision and expose the group's compact intent metadata. No semantic compatibility is claimed, and unsupported pending maintenance bases still abstain. Automatic authoring, whole-graph consolidation, native harness reuse and measured value remain unfinished.
