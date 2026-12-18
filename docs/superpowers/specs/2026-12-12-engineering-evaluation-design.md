# Engineering and team evaluation scenarios

The user approved the paired evaluation direction after the offline impact study and requested scenarios that make Reflect's value usable for engineers and teams. This document records that approved intent and the implementation choices below. No further approval is needed for routine implementation choices within this scope.

## Intent and success

An engineer should be able to discover a concrete use case, inspect its task and guidance, run the same task with and without additional scenario guidance, and inspect independent acceptance results. A team should be able to review a portable report without collecting everybody's private session transcripts. A benefit, tie, regression, timeout or incomplete measurement must all be valid outcomes.

The offline study at `4e5fd67` established why independent before/after cohorts and a 10% direction label cannot prove guidance benefit. Existing local-agent effectiveness tests instead check delivery of a hidden policy. Retain those as delivery tests; the new evaluations test engineering outcomes with equal task information.

## Approaches

- A scenario playbook is cheap to read but leaves execution, isolation and evidence collection manual.
- A local paired runner and portable team report reuse Reflect's local-first model and provide runnable, inspectable evidence. **Selected implementation choice**, within the user's approved paired-evaluation direction.
- A hosted multi-user experiment dashboard needs identity, shared storage and operations; it is a separate project.

This iteration is the local kit, with a browser-readable report rather than a new live dashboard subsystem. Normal telemetry, existing Impact endpoints, measurement policies and published snapshot schemas stay independent.

## Engineer flow

`reflect evaluate list` describes each scenario's engineering question, inputs and acceptance checks. `reflect evaluate show CASE` shows the common task, public repository information and exact extra guidance. `reflect evaluate plan --agent codex --model MODEL --scenario CASE --repeats 3` prints the two variants, invocation count, timeout, seed and hashes. `reflect evaluate run` takes those same settings plus a new output directory. Planning makes no model calls; running explicitly invokes the selected agent. `reflect evaluate demo` exercises the full workflow without an agent or model calls. `reflect evaluate report OUTPUT --format html|markdown|json` regenerates reports from retained SQLite evidence.

Default execution is one selected case and one pair; users explicitly request additional scenarios and repetitions. Require the model argument for a live Codex run. Record requested model separately from actual provider/model evidence; never present a CLI argument as an observed server model. Default per-invocation deadline is 180 seconds. Repetitions, cases, agent, model, order seed, guidance version and any rate card are frozen for an experiment. Run order is randomized within each pair and the seed/order are retained. Refuse to overwrite an existing experiment directory. No resume or pooled multi-study inference in this version; partial experiments remain inspectable.

## Scenario pack

Ship six small, standard-library Python tasks:

1. **Retry recovery:** diagnose a failing configuration path instead of repeating an unchanged failing command.
2. **Repository navigation:** locate and change the correct implementation while preserving unrelated behavior.
3. **Change and verification:** implement a bounded feature with edge cases and run the relevant checks.
4. **Security regression:** repair a path-validation bug while preserving valid nested paths.
5. **Team handoff:** extend a module using documented project conventions and compatibility requirements available in the repository.
6. **No-change control:** verify an already-correct implementation without introducing unnecessary edits.

Each case has a versioned JSON manifest, common task, public workspace snapshot/documentation, curated Reflect-style guidance, allowed edit paths, a trusted acceptance program and a reference solution for testing/demo only. The reference and acceptance program are outside the agent workspace. Both variants receive identical task requirements and repository files. Extra guidance describes a reusable procedure or points to existing project knowledge; it must not leak a hidden answer required only of the baseline.

Support a local scenario-pack directory with the same schema so teams can adapt cases to their own code. Such a directory supplies trusted local acceptance code; manifests have bounded regular files and normalized relative paths, with no links or path traversal. Keep this format small, not a general workflow language.

## Treatment and control evidence

Baseline means **no additional scenario guidance was delivered by this runner**, not absence of every possible provider instruction or global Reflect context. Guided means the exact recorded guidance content was included with the task. Delivery is known; agent adherence is not inferred. Record a manifest and input/guidance hashes per run, fresh workspace identity, agent command identity, requested model, effective isolation settings and the randomized order.

Do not write `observed_absent` into existing execution assessments merely because a run is assigned baseline. The experiment compares an explicit additional-guidance treatment and reports its scope. This implements a trusted record of the bounded control condition without inventing universal context coverage. Native adapter settings isolate known user-config/rules and previous sessions where supported; custom runners expose weaker isolation explicitly.

## Execution and adapters

Use small adapters for native Codex and an external stdin/stdout runner contract. Codex uses supported noninteractive flags, ephemeral sessions, ignored user config/rules and the agent's workspace-write sandbox. Authentication remains inherited without copying credentials into outputs. The common task is supplied through stdin; the guided variant adds a clearly delimited guidance section. Do not alter the public task across variants. External runners receive the same prompt and workspace through a documented command configuration; usage is unknown unless their configured output protocol provides supported native evidence. No shell interpolation.

Capture native completion/usage/tool events, exit status, stdout/stderr log paths and monotonic process elapsed time. Use bounded output retention and terminate the process group on timeout/interruption. Preserve incomplete and failed attempts. An interrupted record is incomplete, never a successful zero-cost run.

Independent acceptance runs after the agent has exited, outside the mutable workspace. A completed invocation passes only when the trusted checks pass and protected input/edit-scope guards hold. Agent self-reports do not establish acceptance. Timeouts and agent exits/errors are separate recorded states; setup failures never masquerade as completed trials. Store acceptance output separately from agent output. Reject symlinks/escaping paths and protected-file edits before running acceptance.

The deterministic demo/reference runner repairs both variants identically. Its reports are explicitly **simulation/demo** and cannot be interpreted as live-agent value. Tests must never assert that guidance necessarily wins.

## Usage, time and pricing

Preserve native reported zeroes and missing values. Codex terminal usage records use inclusive input, cached input and output; normalize only supported fields and retain native source metadata. Reuse/refactor the existing native output decoder where this removes real duplication with skill authoring. Missing or truncated usage stays unavailable.

Live reports always show measured process and acceptance durations, named separately. Token totals are shown only with complete required counters. Optional explicit rate cards provide estimates, with a recorded source/hash and units; use the existing pricing calculator. For a three-bucket inclusive-input rate card, cached and uncached input account for all input; no extra cache-write charge is silently invented. No rate card means no USD estimate. Requested model/provider identity and the supplied pricing assumptions remain visible. Failed-attempt costs belong in variant totals. Withhold cost per accepted task when any attempted run has unknown cost or when no run was accepted; expose partial subtotals and coverage separately.

## Storage and reports

A benchmark output directory owns its own versioned SQLite evidence store, manifest, per-run workspaces and logs. It does not mutate the user's normal telemetry database or derive anything from shaped session cards. SQLite is the source for typed evaluation read models and all CLI/HTML/Markdown/JSON renderers. This is a local evaluation artifact command, analogous to local administration; no backend API version or canonical telemetry migration is needed for this isolated evidence store.

Reports group by scenario, agent/requested model and guidance/scenario hash. Show attempted/completed/accepted/failed/incomplete counts, matched pairs and guided-only/baseline-only/both/neither acceptance. Show actual case outcomes, measured duration distributions, complete token observations, estimated totals and cost per accepted task with denominators and coverage. Overall comparisons weight task cases equally and do not mix incompatible manifests. Do not synthesize a benefit score or declare statistical/causal certainty. Preserve the descriptive per-case results; calibrated sampling intervals can follow actual trial data and a separately validated statistical design.

The portable HTML/Markdown team report contains aggregate outcomes and version identifiers, without raw agent output, absolute local paths, environment variables or private transcripts. Local SQLite/logs retain audit detail. The default report needs no server, network assets or telemetry upload. Its visual style follows the current sharp orange/off-white/graphite product palette. Mark demonstration data prominently. Provide an engineer quickstart and a team pilot playbook with success criteria, neutral/negative outcomes, cost/time interpretation and escalation of incomplete evidence.

## Architecture and verification

Implement a small evaluation package for typed models, scenario loading, agent adapters, runner/evidence-store lifecycle and shared report generation; a thin Click command is registered in core. Package scenario assets into the wheel. Keep pure aggregation/pricing transformations independent of process execution. No generic plugin framework, session taxonomy, classifier, hosted service, rollout automation or developer ranking is required.

Verify public scenarios with their buggy starters and reference solutions, including the no-change case. Test matching/equal inputs, seeded order, protected-file/oracle integrity, timeout cleanup, missing usage/price and real zero, partial records, failure-inclusive cost, clean team exports and packaged assets. Run an installed-wheel CLI demo and inspect the generated HTML on desktop/mobile using the project's headless browser mode. Run the required full source suite, lint and release-note checks before completion. An actual authenticated agent comparison may be run only with an explicit selected model and bounded scope; do not invent real benefits when only demo mechanics have been executed.
