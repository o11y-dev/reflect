# Which Reflect components earn their overhead?

The [proxy-compatibility screen](proxy-compatibility-use-case.md#live-codex-screen--29-december-2026)
has completed. The broader comparisons below remain proposed; transport probes
and case reproduction are recorded separately.
The aim is to decide which Reflect interventions improve engineering work beyond
the native harness and ordinary repository instructions. A working integration
does not establish value. A redundant component is a candidate to merge or retire.

## What the code and existing trials establish

| Component | Current behavior | Evidence limit |
| --- | --- | --- |
| History | Consent-scoped retrieval of earlier conversations with revisioned citations | Native retrieval and a correct review are verified; repair savings are unproven. |
| Review Agent | Routes an enrolled, reviewed History summary and citation, adds a fixed checklist, and records disposition | It does not invoke an independent code-review model. Its useful distinction might be automatic delivery, freshness and auditability. |
| Skills | Reviewed versions, project deployment, caller selection, instruction retrieval and completion receipts | Selection, reported use, observed checks and independent correctness are different evidence. The current native skill comparison also activates History. |
| Learning and graph | Retains observed relationships and assessments; separate authoring can propose skills or updates | A completion receipt or graph edge is not proof of better future work or a newly generated skill. |
| Accounting and UI | Measures and explains captured activity | These support diagnosis; their existence does not prove that guidance improves a task. |

In the small corrected Review Agent pilot on 28 December, both primary baseline
and assisted reviews passed, while assistance added 54.27% model cost and 44.54%
task time. Source-inclusive model cost increased 113.09%. The original flawed
control also contained a real bug found by baseline and missed by assistance;
that adverse outcome remains retained. This is evidence against assuming benefit,
not a representative estimate for all repositories.

The [History checkpoint](otel-history-value-checkpoint.md) has no completed repair
comparison. Its missed HTTPX exception-metric condition is now a development
fixture. It must not become a supposedly unseen effectiveness test after guidance
has been tuned against it. Existing negative and incomplete results stay intact.

The 29 December proxy screen completed one fresh source and eight target reviews
for a $0.35492490 generation quote. Review alone made both control decisions
correctly; Native made neither correctly, while History and Combined each made
one correctly. Review added 17.95% target generation cost and 10.92% native time.
None of the target reviews reproduced proxy routing, and the History reader
stopped before the source's final resolution. This is a small decision-quality
signal for targeted guidance, with no demonstrated efficiency or causal advantage
over ordinary instructions carrying the same facts. Keep it opt-in while testing
that simpler control. The [recorded results](proxy-compatibility-screen.json)
include false alarms, source expense, exact usage reconciliation and limitations.

The subsequent [matched cited-context replication](proxy-compatibility-use-case.md#matched-cited-context-replication--29-december-2026)
did not establish extra Review value. Across four starts per profile, Native
with the same facts completed three and made two correct decisions; Review
completed four and made two correct decisions. Review falsely rejected both
valid controls, compared with one Native false alarm. Each reproduced the broken
proxy path once. New generation quotes were $0.29122080 including the priced
native output-limit failure, or $0.33152745 including the prior source allocation.
Review cost 4.35% more; valid-control time increased 17.13%. The efficiency screen
was not met, and the failed cell prevents a clean complete-pair comparison.
Canonical accounting retained that failure's usage exactly. These results support
keeping Review opt-in and testing behavioral evidence, rather than promoting the
earlier small positive screen into a general claim.

The [behavior-evidence policy replay](review-behavior-evidence-replay.md) tightened
Review guidance and fixed an inline-policy routing interaction, then retained
16 completed development runs for a $0.68562330 source-inclusive allocation.
Unsupported blockers and two skipped-context runs remained; the advisory policy
did not reliably enforce the requested gate. Matching reject verdicts sometimes
had unrelated or misleading findings. Both iterations failed the efficiency
screen. Keep Review opt-in; [verified result/evidence validation](review-evidence-contract.md)
is an implementation requirement, not a capability established by current receipts.

## First remove comparison ambiguity, without model calls

1. Inventory the actual prompt, hooks, native skills, MCP instructions and tools
   exposed by each arm. All arms receive the same native harness, repository
   instructions, ordinary review step, model, reasoning setting and dependencies.
   Post-run measurement is identical and supplies no live guidance to baseline.
2. Add only the smallest explicit component controls needed by the evaluation.
   `CycleCodexAgent` currently installs History in every guided cycle, and the
   runner activates it before skill selection. A skill-only arm cannot reuse
   that behavior unchanged. Review-only means no general History browsing tools,
   while still retaining the cited source behind the review decision.
3. Prove delivery through the real hook/MCP boundary using scripted native probes.
   Review hooks now pass an explicit `background_target` separately from the MCP
   question. API 18 also carries the single-use `background_offer` from the hook.
   The backend requires the target with `background_agent` and records direct
   context without an offer separately.
   This replaces re-extraction from rewritten questions, which could lose the
   repository found by the hook. A missed offer must still be recorded as a routing
   failure, distinct from correct abstention.
   Fixes and changed product revisions require a new freeze before paid work.
4. Verify matching environments, protected inputs, independent before/gold checks,
   exact source permissions and unchanged source revisions. Test unrelated,
   expired, superseded and wrong-workspace decisions without paid model calls.
   Archived text remains untrusted evidence, never execution authority.

This preflight must inspect actual delivered instructions, not just a tool
allowlist. MCP server instructions and local skill files can otherwise expose
disabled components or ask the model to call unavailable tools.

### Native transport checkpoint — 29 December 2026

Four real Codex processes completed against local scripted Responses fixtures:

| Profile | Reflect tools exposed | Complete History source windows | Review receipt |
| --- | ---: | ---: | --- |
| Native | 0 | 0 | None |
| History | 4 | 1 | None |
| Review | 2 | 0 | Recorded |
| Combined | 6 | 1 | Recorded |

All four executed the same project-local Python import check. Review and Combined
received the enrolled citation even though the MCP task question omitted the
repository. History source identity, revision, ordinal and content hash matched
the fixture. Recorded dispositions are scripted transport checks, not evidence
of semantic review, adherence or engineering benefit.

Seven native tool capabilities remained common. MCP profiles additionally exposed
three generic resource helpers; those are intervention overhead. The initial
aggregate assertion incorrectly rejected those helpers. Its failure is retained;
a corrected post-run audit verified the common capabilities and counted the
helpers separately without changing native results. A subsequent fresh four-profile
preflight passed both native execution and the corrected aggregate checks.

The thin experimental server registers unchanged product functions, signatures,
descriptions and annotations. Neutral server instructions replace the default
all-component instructions to isolate profiles. This tests configured component
delivery, not default-server performance. Earlier unsuccessful probes retained
configuration and transport-fixture failures. All were local scripted tests:
**zero real model calls and zero provider spend**. Controller and hosted compute
costs are unpriced. No effectiveness comparison or new paid scope has started.

### Fresh case preparation

An initial candidate was OpenTelemetry Python Contrib
[issue 3217](https://github.com/open-telemetry/opentelemetry-python-contrib/issues/3217),
fixed by [PR 3226](https://github.com/open-telemetry/opentelemetry-python-contrib/pull/3226):
content events missing when spans are not sampled. The pinned before revision is
`6b3a11beb29074a24289a551411b17c30d51dbd6`; the maintainer fix is
`cca571ab72e141a69462ebd9d9b5e63c4c2e2e11`. Downloaded source files match their
upstream Git blob identities.

A local matrix exercises actual instrumented OpenAI SDK calls through sync/async,
streaming/non-streaming, sampling on/off and content capture on/off. HTTP uses
MockTransport and real socket connections are rejected. The original code passes
8/16 cases; the maintainer fix passes 16/16, preserving responses, sampling,
content privacy and event trace correlation. This is an independent behavior
matrix, not the full upstream regression suite or an agent effectiveness result.

The case uses isolated OpenTelemetry SDK 1.28.0, instrumentation 0.49b0, OpenAI
1.54.3 and HTTPX 0.27.2. The product's newer SDK lacks the old events API, so the
case cannot use the product runtime as its test environment. No target agent has
run on this candidate. Its final native environment, task, control and spending
scope still need an execution freeze; existing target attempts must not become
its prior History evidence.

The user requested another use case. The recommended alternative is
[retaining deployment compatibility during a transport refactor](proxy-compatibility-use-case.md).
It has a reproduced proxy regression and two passing controls, including a safe
implementation using the same library as the earlier broken implementation.
It needs a fresh genuine source session; the unrelated HTTPX source cannot be
reused. The initial candidate and all previous costs remain retained.

## Compare History and review guidance first

Use this two-by-two comparison with the same native review workflow in every arm:

| Arm | Earlier conversation retrieval | Enrolled review guidance |
| --- | --- | --- |
| Native | Off | Off |
| History | On | Off |
| Review | Off | On |
| Combined | On | On |

Start with one fresh repository-specific defect and one genuinely valid-change
control: eight task starts, a screening study rather than general proof. Select
and independently validate the cases before exposing targets to an agent. The
earlier thread must contain a relevant lesson unavailable in the target prompt;
no target solution or hidden-check feedback may be enrolled as prior knowledge.

Before execution, freeze the exact cases, source/version hashes, native review
procedure, arm instructions, counterbalanced order, checks, limits, price quote,
spending scope and stop conditions. Estimate the complete affordable study first.
No such new paid scope is established by this protocol. Previously closed scopes
stay closed; the pending History-only pair is deferred in favor of this component
question and is not an automatically scheduled run.

Compare Review against Native, and Combined against History. If Review appears
useful, test simpler matched-information alternatives before retaining a separate
layer: the same checklist as ordinary instructions, then the same reviewed summary,
citation and checklist supplied directly. This separates the value of information
or an extra reminder from the value of routing, freshness and receipt machinery.
Include no-history and unrelated-history tasks in a follow-up to measure abstention
and recurring overhead. Confirm promising results with new cases and repeated,
counterbalanced starts; never retry a negative case until it becomes positive.

## Evaluate skills against ordinary native skills

Keep History and review guidance equal in both arms. Compare an ordinary native
skill workflow against Reflect's registry, applicability inspection, exact-version
selection and completion flow. Both arms get the same pool of actual reviewed
skills, including plausible unrelated candidates, with identical instruction bytes
and version hashes. Neither arm is handed only the correct skill. Where the native
harness already supports discovery and selection, retain those capabilities.

This tests delivery and management. Test authoring quality separately: use genuine
source sessions and unchanged generated instructions on fresh held-out tasks,
compared with existing repository guidance. Count acquisition, discovery, review,
deployment, selection and maintenance. An inapplicable or absent generated draft
is a valid negative result, not permission to hand-write the expected lesson.

Only after useful reuse is observed, evaluate the complete cycle: capture source
work, discover a candidate, review and deploy its exact version, select it on a
later task, verify the result, assess completion, propose a justified update or
new skill, review that change, and test another fresh task. Record each stage's
actual artifact or abstention. Current pilot support ends at comparison; maintenance
proposals, changed versions and later reuse need their own observed evidence.
General test authorization does not automatically approve generated instructions.

## Measure outcomes and make a removal decision

- **Correctness first:** independent behavior checks and fixed regressions; missed
  defects, false alarms, unnecessary edits, protected-file changes and clean native
  completion. A passing saved patch is not a completed turn.
- **Mechanism:** actual offer, complete returned source, exact citation/version,
  selection and reported disposition. These explain a result; they cannot replace
  independent correctness or prove that the instruction caused the outcome.
- **Cost and time:** all provider requests, tokens, quoted dollars and native elapsed
  time, including failed attempts and selection/completion work. Report source and
  maintenance expense once, separately from recurring task cost. Do not add hook
  subtimings to a native duration that already includes them. Unavailable human,
  supervising-model and host costs remain unknown, not zero.
- **Operational value:** freshness, revocation and wrong-project isolation, plus
  measured effort to maintain and audit a decision or skill versus ordinary files.
  Any safety or governance requirement must be stated before the comparison.

For a new screening study, freeze a prospective 10% efficiency target: with no
correctness loss on either case, the defect pair and aggregate must improve at
least 10% in the same task-time or model-cost metric. The other metric and the
valid-change control must be no more than 10% worse. Also report all other metrics
and regressions. Report setup-inclusive cost and measured reuse counts;
speculative future reuse does not establish payback. A confirmed unique defect
finding is a separate quality result requiring broader controls, not an efficiency
pass. These criteria do not rescore older experiments.

| Finding | Decision |
| --- | --- |
| Unique, repeatable correctness, efficiency or required governance benefit | Keep the smallest component that supplies it; expand validation before default enablement. |
| Same benefit from native skills, direct cited context or an ordinary checklist | Prefer that simpler path; merge the useful behavior and retire duplicate orchestration. |
| No demonstrated benefit, or recurring harm | Leave the component opt-in or disable it while deciding whether to retire it; stop adding features to justify it. |
| Incomplete turns, missing delivery, contaminated profiles or insufficient samples | Mark inconclusive or failed; preserve costs and fix the mechanism before another claim. |

UI and graph additions should follow a concrete engineer decision supported by
these results. Telemetry and historical evidence are not disposable merely because
an intervention fails. Any removal needs a scoped migration that preserves useful
source records, reviewed instructions and historical outcomes.
