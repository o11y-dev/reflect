# Engineering Evaluation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give engineers and teams runnable, fair paired scenarios and inspectable reports for the value of additional Reflect guidance.

**Architecture:** A local evaluation artifact owns versioned SQLite evidence and isolated workspaces. Typed SQL read models feed CLI and portable HTML/Markdown/JSON reports; live execution uses native Codex or an explicit external runner. The normal telemetry store, Impact API and descriptive policies are untouched.

**Tech Stack:** Python 3.12+, Click, Pydantic, SQLite, subprocess, existing pricing calculator and native output parsing; static HTML/CSS; no new runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-12-12-engineering-evaluation-design.md`

## Global Constraints

- Baseline means no additional scenario guidance was delivered by this runner, not absence of every possible provider instruction or global Reflect context.
- Both variants receive identical task requirements and repository files.
- Agent self-reports do not establish acceptance.
- Preserve native reported zeroes and missing values.
- Default per-invocation deadline is 180 seconds.
- No rate card means no USD estimate.
- The deterministic demo/reference runner repairs both variants identically.
- Do not synthesize a benefit score or declare statistical/causal certainty.
- The portable HTML/Markdown team report contains aggregate outcomes and version identifiers, without raw agent output, absolute local paths, environment variables or private transcripts.
- No new runtime dependencies, live dashboard/API contract or normal telemetry database changes.

## Review Focus

- A live agent times out or leaves subprocesses: kill its process group and retain an incomplete/failed attempt with measured elapsed time.
- An agent edits protected inputs, replaces a file with a link or writes an escaping path: reject the run before acceptance, preserving audit output.
- Usage or pricing is missing for a failed attempt: keep it in denominators and withhold complete cost comparisons.
- Interrupted/corrupt or incompatible experiment evidence: report partial/incompatible evidence, never an invented complete paired result.
- A wheel lacks scenario resources or a report leaks local paths/output: installed CLI must find every case and aggregate reports must omit local audit details.

## Files and ownership

- `src/reflect/evaluation/models.py`: manifest, scenario, usage/rate-card, attempt and report contracts.
- `src/reflect/evaluation/scenarios.py`: packaged/custom scenario validation, hashing and workspace materialization.
- `src/reflect/evaluation/agents.py`: native/external/demo adapters, shared native result decoding as warranted.
- `src/reflect/evaluation/runner.py`: frozen seeded plan, process lifecycle, edit/oracle guards and attempt recording.
- `src/reflect/evaluation/store.py`: owned SQLite artifact schema and typed reads/writes.
- `src/reflect/evaluation/report.py`: aggregation, estimates and all portable output renderers.
- `src/reflect/cli/evaluate.py`: thin list/show/plan/run/demo/report commands.
- `src/reflect/data/evaluation/`: six scenario manifests, public files, guidance, trusted acceptance and reference fixtures.
- `docs/evaluation.md`, README and changelog: engineer quickstart and team pilot.
- `tests/evaluation/`: scenario, runner, evidence and report regressions; `e2e/test_installed_evaluation.py`: installed CLI and report/browser checks.

---

### Task 1: Versioned scenarios and fair acceptance

**Files:** models/scenarios package, six packaged case directories, package-data declaration; `tests/evaluation/test_scenarios.py`.

**Interfaces:** `ScenarioCatalog(root: Path | None = None).list() -> list[Scenario]`; `.get(case_id: str) -> Scenario`; `Scenario.materialize(workspace: Path) -> None`; scenario exposes task, guidance, files, reference files, oracle code, allowed edits and content hashes.

- [ ] Write tests named `test_starters_fail_and_references_pass`, `test_no_change_reference_is_identical`, `test_task_and_repository_inputs_are_equal`, `test_case_rejects_links_and_escaping_paths`. Assert five buggy starters fail, every reference passes, no-change starter passes without edits, and both variants start from the same hashed public inputs.
- [ ] Run the scenario tests; confirm missing implementation fails.
- [ ] Implement strict, bounded regular-file scenario loading with normalized relative paths. Keep task information in public repository docs; guidance supplies a reusable procedure, not an oracle answer. Acceptance executes outside the mutable workspace.
- [ ] Run scenario tests and lint. Inspect every case's stated value question against its acceptance program.
- [ ] Commit the usable case catalog and its package resources.

### Task 2: Paired runner and durable evidence

**Files:** agents/runner/store modules, native decoder reuse if needed; `tests/evaluation/test_runner.py`, `tests/evaluation/test_store.py`.

**Interfaces:** `EvaluationRunner(catalog: ScenarioCatalog).plan(...) -> EvaluationPlan`; `.run(plan: EvaluationPlan, output: Path, adapter: EvaluationAgent) -> EvaluationReport`; `EvaluationStore(path: Path).read_report() -> EvaluationReport`. Named plan settings are case IDs, repeats (default 1), seed, requested model, adapter identity, timeout (180), mode and optional rate card. `EvaluationAgent.command(prompt: str, workspace: Path) -> list[str]`; native interpretation returns typed nullable `EvaluationUsage`. Demo is its own adapter/mode.

- [ ] Write failing integration tests for seeded order, equal task snapshots, known delivery scope, protected-file and symlink edits, timeout descendant cleanup, nonzero exit, interrupted records, and missing/zero native counters. Validate the reference/demo adapter succeeds equally in both variants and is tagged simulation.
- [ ] Run those tests; confirm missing runner/store/adapter behavior fails.
- [ ] Implement the owned SQLite schema, frozen manifest/hashes and immutable plan identity. Refuse existing nonempty output. Persist each started attempt before execution; finish with exit/state, observed process/oracle durations, logs, native counters and independent acceptance outcome. Records left running are incomplete in read models.
- [ ] Implement native Codex command settings from the spec and a shell-free external argv/stdin adapter. Capture logs to bounded files; kill the process group on timeout/interruption. Preserve inherited auth without archiving environment values. Run trusted oracles only after path/protected-input guards pass.
- [ ] Run runner/store regressions; use genuine child processes for timeout, output and acceptance tests, with no paid agents.
- [ ] Commit runnable local paired experiments with durable audit evidence.

### Task 3: Honest metrics and team reports

**Files:** shared report module and typed report models; `tests/evaluation/test_report.py`.

**Interfaces:** `build_report(store: EvaluationStore) -> EvaluationReport`; `render_report(report: EvaluationReport, format: Literal['json','markdown','html']) -> str`. Reports consume only SQLite evidence. Optional `EvaluationRateCard` maps inclusive input/cached input/output into `calculate_cost(..., aliases={})` with explicit rate provenance.

- [ ] Write failing tests that retain all failed/unknown attempts, compute complete-only pair counts, preserve zero cost/tokens, withhold cost per accepted task for any unknown cost or zero accepted tasks, and refuse incompatible pair manifests. Pin the example where 30% cheaper runs but 2/5 accepted tasks cost 75% more per accepted task.
- [ ] Write `test_team_renderers_exclude_paths_prompts_and_output` and `test_partial_experiment_stays_partial`. Insert distinctive local paths, output text and unknown counters; assert aggregate HTML/Markdown omit them and incomplete attempts never become successful zeros.
- [ ] Implement per-case variant counts, paired acceptance table, measured duration distributions, usage/estimate coverage and failure-inclusive cost. Aggregate equally by task case and show the selected-case scope. No benefit score, invented uncertainty percentage or automatic winner.
- [ ] Implement portable HTML using the current palette and readable responsive tables; include simulation banner and version/source details.
- [ ] Run report tests, lint and a generated report parse/readback.
- [ ] Commit the shared read models and report renderers.

### Task 4: Engineer/team commands, documentation and installed validation

**Files:** Click command, core registration, package metadata, README, `docs/evaluation.md`, changelog, CLI and installed e2e tests.

**Interfaces:** `reflect evaluate list|show|plan|run|demo|report`. `run` requires case/model/adapter settings and a new output directory; `demo` defaults to all six cases with simulation tagging. `report` supports JSON, Markdown and HTML. Local commands do not start the telemetry backend.

- [ ] Write failing CLI tests for list/show help, plan with zero invocations, missing model or runner, refusing overwrite, custom scenario packs, and demo/report output. Verify the exact documented quickstart commands work.
- [ ] Register the thin command and package every scenario asset. Add the engineer quickstart, a team pilot playbook and interpretation examples, including neutral/negative and incomplete results.
- [ ] Build the wheel, install it into the isolated validation environment, run all packaged scenarios via demo, regenerate all report formats, and inspect desktop/mobile HTML. Verify local paths/raw logs are absent, native counters unknown remain unknown, and no network assets are required.
- [ ] Run focused suites, full `pytest -q --no-cov`, Ruff and release notes for 0.9.8. Keep enough temporary disk space for the existing publication reserve; retain logs/screenshots, remove completed test databases when needed.
- [ ] Obtain fresh whole-change code review using the requesting-code-review skill; reproduce/fix important findings, rerun affected checks and complete the required final gates.
- [ ] Commit the finished feature locally. Update the office roadmap and final implementation evidence; offer a preview without opening a browser unless requested.
