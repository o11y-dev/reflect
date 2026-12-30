# Recorded evaluation results

Reflect has not demonstrated a reliable engineering time or cost benefit. This record preserves the unsuccessful pilot and the limits of later readiness checks; subsequent implementation changes do not change those measurements or their original criteria.

The proposed [component value evaluation](component-value-evaluation.md) compares
History, review guidance and skills against native harness capabilities and
simpler delivery, with explicit keep, merge and retire decisions. It is a protocol,
not a new measured result or authorization for paid runs.

## Recurring decisions — 30 December 2026

The three original one-shot pilots remain closed. None demonstrated a useful
check. The first crossed execution boundaries. The next produced nine proposals
and zero eligible suggestions. A review-only batch of ten stopped at an
unsupported quote, leaving its eligible count unknown. Keep all starts and
their original costs in the local ledger. This checkout contains no verified
cost breakdown for those runs.

The offline regressions exercise the failure cases with synthetic data.

| Synthetic case | Expected result |
| --- | --- |
| Choice and rationale from another execution | Reject the observation. A correctly ordered user correction in the same session can cross executions. |
| Nine unrelated proposals across eight conversations | Nine accepted observations and zero suggestions. |
| Ten proposals including an unsupported quote, a malformed item and a wrong speaker | Seven accepted, three rejected, one supported family with two corrections in three roots. The uncorrected alternative stays visible in either input order. |
| Potential counterexample with missing evidence | Withhold the affected decision. |

These checks use fake runners and no paid model calls. They establish that
validation can retain independent evidence. They cannot establish how often
that evidence will help a person.

### Offline validation at `509168f`

The repository run passed 3,186 tests and skipped 22 opt-in live-agent cases.
Two warnings concerned Starlette TestClient and OpenTelemetry log exporter
dependencies. A focused 452-test run and final decision and enrichment checks
covered changes made during the run. The counts overlap. Ruff, dashboard
parity, synthetic Chromium checks and Git whitespace checks passed.

Replacing a published source while keeping its excerpt and execution digest
unchanged consumed one simulated reservation and saved no proposal. Three
conversation-only sessions produced no check. Adding the same file inspection
to each made two explicit corrections eligible for one check. A local validator
update made zero additional calls.

Three synthetic History upgrades from schema 5 to 6 each retained 5,000 messages
and 10,000 receipts, added 20 KiB and created no retroactive offers. Upgrades
took 3.8–5.1 ms and first reads took 2.2–2.7 ms. The 50-page probes measured
649–1,269 pages/s before and 1,160–1,254 afterward. Publishing the first 5,000
messages took 0.74–0.80 s. Appending 5,000 after upgrading took 0.83–1.06 s.
SQLite used the expiry index for unclaimed offers. Database size and concurrent
load differed, so these are migration smoke checks only.

### Pending local evaluation

A new [local-only pilot](superpowers/plans/2026-12-30-local-only-decision-pilot.md)
requires verified offline operation on the computer holding the sessions, fresh
permission and twelve previously unused independent conversations from one
project, repository and comparable family. Stop below twelve. Inspect the
oldest eight in Preview, leave the newest four sealed and allow at most one
launch. Lock four unaided checks before reading suggestions. Lock additional
checks or abstentions before opening later turns. Record every miss, valid
alternative, harmful check and false alarm along with human time, calls,
failures, tokens and available prices. A promising result requires a confirmed
pattern and an additional check anticipating a missed correction while leaving
a valid alternative alone, with no harmful or unsupported advice. Missing
controls leave the result inconclusive. Savings require a prospective comparison.

## OpenTelemetry History audit — 28 December 2026

The [native History investigation](otel-history-evaluation.md) verified actual
retrieval and citation of a genuine earlier HTTPX resolution, followed by a
correct valid-change review: 96/96 independent observations and 182 upstream
regressions passed. The initial complete repair pair had no History source read
and guided cost 45.71% more / took 21.45% longer. Intermediate incomplete trials
remain retained. The final retrieval flow has an audited source-use result,
with engineering savings still unproven. Combined metered model cost, including
the earlier source and every failed attempt, was $0.970581.

The [29 December value checkpoint](otel-history-value-checkpoint.md) retains the
next invalid and incomplete phases. The native environment was corrected and
verified, but there is still no completed repair comparison or demonstrated
savings. The corrected partial patch missed exception metric attributes with
tracing disabled; the local guard stopped native completion. Source citations
also lacked complete-window corroboration. New API cost was $0.66783195, with
previous source acquisition reported separately.

## Public Requests pilot

The API harness completed two source tasks and two paired target cases, for six model starts and 37 unique responses. All six submissions passed their final regression and independent related checks: 1,578 passing test executions, with upstream skips retained. Protected-file guards passed. This was an API-harness experiment, separate from native Codex/MCP delivery.

The targets were [delegated stream redirects](https://github.com/psf/requests/pull/7433) and [temporary-file multipart upload](https://github.com/psf/requests/pull/7502). Both arms received the same task, tools, source permissions and regression tests; maintainer fixes stayed outside agent access. Public-model memorization was uncontrolled, and this was not an official SWE-bench evaluation.

| Target | Baseline tokens | Memory-arm tokens | Baseline seconds | Memory-arm seconds | Facts delivered |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stream redirect | 13,264 | 13,401 | 15.359 | 14.382 | 0 |
| Multipart upload | 7,186 | 7,529 | 14.002 | 13.554 | 0 |
| Aggregate | 20,450 | 20,930 | 29.361 | 27.935 | 0 |

The frozen rule required both pairs and the aggregate to improve at least 10% in the same elapsed-time or total-token metric while preserving correctness. It failed: aggregate token usage increased 2.35%, while aggregate elapsed time decreased 4.85%. Neither memory arm received a fact, so timing differences cannot be attributed to Reflect. Token usage is not dollar cost; verified prices were unavailable.

The source observations covered nine successful file operations in `src/requests/utils.py` and `src/requests/compat.py`. Both targets required `src/requests/models.py`, which neither source task observed. Retrieval correctly returned nothing. Scripted positive controls had visited that file, but their observations were isolated from the paid pilot. No facts were added to repair the result and no model call was repeated.

The source tasks consumed 50,131 tokens and 45.715 measured seconds. All six starts consumed 91,511 tokens in total. Source work also completed useful tasks, so its entire runtime is not a measured incremental learning-only cost. Observation serialization was not separately timed. Each memory target included indexing and retrieval, approximately 0.445 and 0.478 seconds respectively. Whole-cycle savings were not established.

## Native feasibility and implementation checks

A later one-start native Codex feasibility probe was provider-rejected before tool execution or task edits. Independent acceptance did not run; generic unsuccessful-attempt flags do not mean an oracle rejected a repair. Provider request count, token usage and USD are unknown. The consumed scope was not retried, and no fallback, authoring or deployment followed.

That retained failure exposed a reporting bug: native `task_complete.error` was discarded and the session appeared successful. Commit `db3bceb` preserves bounded error metadata and repairs retained Codex projections on refresh. Separate offline replays report the actual failure; they do not establish successful native engineering work.

Commit `fe347b5` shares publication freshness checks across CLI/API preflight and paired runs. Stale or missing revisions clear references and block comparison, including declared empty-context-overhead controls. Paired checks still validate the exact reviewed version and recheck before guided execution. Availability is a point-in-time inspection with unassessed applicability, not authorization or proof of selection or delivery.

Runtime validation at `fe347b5` recorded **2,762 passed / 22 authenticated-agent skips**. Source, wheel and installed runtime matched across 325 packaged files; Ruff, release-note generation, whitespace and generated dashboard parity passed. These local and scripted checks establish implementation behavior. They do not establish model reasoning quality, semantic skill selection or productivity gains.

The value goal is blocked and unproven. It still requires two successive actual learning/reuse cycles, independent relevant/irrelevant/conflicting/stale/no-match checks, and two separate frozen realistic held-out sets each achieving at least 10% improvement in the same predeclared elapsed-time or verified-priced-cost metric without reduced correctness. Learning, consolidation, indexing, retrieval, inspection and execution overhead and all failures must count. A new live experiment requires a fresh bounded approved scope and an eligible provider configuration; this record grants no execution or deployment approval.

## Native Codex regression checkpoint — 25 December 2026

A new isolated run ([aggregate report](evaluations/native-codex-2026-12-25.json)) used native Codex with GPT-5.4 mini
(`gpt-5.4-mini-2026-03-17`, low reasoning) on the bundled iterable-feature and
configuration-recovery cases. Both baseline and guided repairs passed protected
input guards and independent acceptance: four accepted submissions, two complete
pairs. This used existing curated guidance, one repetition and previously exposed
small scenarios; no skill was learned, selected through MCP or deployed.

| Final comparison | Baseline | Guided |
| --- | ---: | ---: |
| Accepted submissions | 2/2 | 2/2 |
| Observed task time, including acceptance | 32.041 s | 32.987 s |
| Native tokens, input plus output | 63,572 | 65,940 |
| Estimated cost from verified provider counters and dated rates | $0.0169321 | $0.0177667 |

Guidance cost **4.9% more** and took **3.0% longer** in this comparison. The single
observations do not establish a reliable performance difference. The 22 provider
responses cost an estimated $0.0346989; per-attempt native input, output and cache
counters matched the provider receipts. The complete final run, including local
report persistence, took 65.44 seconds. Historical instruction-authoring effort
was not measured, so this is not a whole-cycle cost estimate.

Both arms used the same restricted local tools, a 1,024-token response limit and
isolated Git snapshots. Model-metadata and WebSocket fallback warnings remained
visible. Earlier setup scopes retained zero-generation catalog rejections and one
response that performed a local read but did not complete a repair. Their failures
remain separate from the final comparison; they cannot be omitted from a claim
about total learning cost. A conservative model-window reservation replaced the
preflight token count as the request budget bound after billed input differed
from the count endpoint. This experiment's private gateway is not a product-wide
dollar-budget feature.

Reflect ingested the four new native sessions and 18 tool calls. History search
found both task subjects and linked all four records to the exact canonical
sessions. The initial source-checked memory preflight returned **empty**. Later
inspection found three structured native `FileChange` items that the decoder had
ignored. The initial shell-only explanation was incomplete; shell command text
itself still does not establish file observations.

An offline upgrade replay over exact copies of those recordings now produces
three file observations and one current source-checked Python location
automatically. Physical tool count and all token totals stay unchanged. The
relevant lookup returns one fact; already supplied, unrelated and wrong-workspace
queries return none. The four-source repair took 0.70 seconds and an unchanged
refresh took 0.27 seconds on this runtime, with no model calls. These are small
data-repair measurements, not production latency targets or a new live comparison.

The replay also exposed stale scoped publication: recording hashes stayed the
same when derived data changed. Scoped capture now shares the backend's canonical
revision publisher. Quiet bulk validation preserves the published generation;
actual stale state and explicit operator inspections still update. Original
recordings, frozen trials, usage receipts and the negative comparison above remain
unchanged. A repaired fact is not proof of agent selection or time/cost savings.

A separate synthetic decoder-upgrade check used 65 sessions and 8.49 MB of
recordings, including one 8.43 MB session. The old-decoder baseline took 1.84
seconds (4.61 MB/s); the one-time upgrade took 1.22 seconds (6.96 MB/s), recovering
128 file observations without changing 65 sessions or 128 physical tool calls.
An unchanged refresh took 0.48 seconds and reused the published generation.
These single Linux measurements exercise different decoding work and are not a
speedup claim, production latency target or engineering-benefit result. Per-source
event lookup used the existing source-hash index; no model was called.

This checkpoint establishes native coding, capture and reporting feasibility.
It provides no positive evidence for generic guidance or the full learning/reuse
goal. The next test must first establish an actual additional intervention from
covered source work, then freeze fresh representative targets and account for all
learning and setup costs.

One subsequent text-only diagnosis used a frozen packet of four selected
executions from these new recordings. It returned one cited hypothesis and an
**abstain** proposal: isolated successful fixes did not establish a reusable
cross-task mechanism. Reflect validated the cited IDs and retained the proposal
without selecting executable guidance. The packet was truncated and some recorded
checks were unknown; independent acceptance from the separate evaluator was not
part of the model's evidence.

This single diagnosis used 4,222 input and 546 output tokens, an estimated
$0.0056235 at verified standard-tier rates. An earlier direct connection failure
remains a separate spent scope without usage. The successful run used an explicit
managed-cloud relay with a frozen one-request limit. It checks provider
compatibility and one evidence-cited abstention, not general diagnosis quality,
semantic applicability or measured engineering value.

## Claude Code through LiteLLM — 25 December 2026

Claude Code 2.1.358 ran through LiteLLM 1.115.1 to the pinned OpenAI
`gpt-5.4-mini-2026-03-17` model, using the existing OpenAI key. This tests the
Claude Code harness with an OpenAI backend. A separate Anthropic sign-in was not
needed. The [aggregate receipt](evaluations/claude-code-openai-2026-12-25.json)
retains the measurements and their limits.

A fresh scope allowed at most $1, 40 provider requests and five native starts,
including a tool-free feasibility check. The request boundary reserved the full
model window before each generation and retained actual usage. Native sandbox
checks confirmed successful repository edits/test execution, blocked outside
writes and blocked host-loopback access. The scope is closed. There were 29
provider responses, an estimated **$0.0562569 including feasibility**; usage and
cache counters match the native stream for all five starts. These are rate-based
estimates, not provider invoices.

The same two exposed curated cases were run once per variant with independent
acceptance. Both variants had the same inputs, tools and limits. Guidance was the
existing scenario procedure, rather than learned memory or a selected skill.

| Case | Baseline | Guided | Baseline task seconds | Guided task seconds | Baseline USD | Guided USD |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Change verification | Accepted | Accepted | 9.910 | 8.157 | 0.0125541 | 0.0108477 |
| Recovery | Accepted | Turn limit; acceptance unavailable | 10.330 | 11.643 | 0.0177996 | 0.01392375 |

Three attempts passed independent acceptance; only one pair completed with both
accepted. Guided recovery ran a successful public check, then used `python -I`
with a stdin script that could not import the local module, and reached the
eight-request turn limit. The original incomplete result remains unchanged. No
model or native attempt was repeated to repair it. Failed-attempt cost is included;
its missing independent-check time and acceptance remain unknown. The positive
verification pair does not establish a benefit across the two cases or the full
learning/reuse goal. Task times exclude earlier bridge preparation, proxy startup
and later inspection; the 61.22-second scope lifetime also excludes initial import
and Git setup. Complete engineering productivity overhead remains unmeasured.

Reflect ingested only the four new coding recordings: four sessions, 25 physical
tool calls and 28 model requests. Canonical usage is 38,675 uncached input, 177,792
cached input and 2,841 output tokens. Canonical and session API costs both match
the separately priced OpenAI receipt: **$0.05512515**, excluding feasibility.
The native CLI's unsupported routed-model cost estimates total $0.353296 for
those coding starts; they are not used as the verified price.

All four History sessions link to canonical evidence. Refresh created two current
source-checked Python location facts automatically. A relevant lookup delivers
one; already supplied, unrelated and wrong-workspace lookups remain empty.
CLI/API and scripted MCP delivery agree, and the installed desktop/mobile UI
shows both facts. This proves availability and interface delivery; no native agent
reused those facts in this comparison. Capture/publication took 1.49 seconds and
an unchanged refresh 0.23 seconds, reusing its generation. Original recordings
remain unchanged, and inspection made no model calls.

The final summary writer hit an instrumentation field-name error after all trials
and reports were persisted. A separate read-only extractor recovered the saved
receipts; the failure and original artifacts remain retained. These results support
the gateway route and data accounting, while leaving the original benefit goal open.

## Retained evidence identifiers

Full private traces and exact case/runtime inputs remain in the local experiment archives. These SHA-256 identifiers bind the Requests summary to its retained evidence; they do not make the private artifacts available from this repository.

| Artifact | SHA-256 |
| --- | --- |
| Measurements | `39f800cd6e09e3e1f10bef7786e2a0947de24dd6e7ad97a28cd706170e9cb0d7` |
| Result attestation | `de6bf6cad7fe24d7ebe364f3ec4e345a1242b172c987bff7d247042907cdfb64` |
| Input freeze | `aaf7dbf68c09d683c96f39d98ed16a8ff24104a8cb581f3891b4d6437617a4ff` |
| Runtime/case archive | `925c3713e93e2785b9797004da0fee30f747a66aaeef4a3082e106e1e8797b4f` |

See [evaluation behavior and limits](evaluation.md) for the implementation contracts.
