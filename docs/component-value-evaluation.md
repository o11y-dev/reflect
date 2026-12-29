# Which Reflect components earn their overhead?

This is a proposed evaluation protocol, not an executed or frozen benchmark.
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
   The backend currently re-extracts the review target from the MCP question;
   a shortened question can lose the repository found by the hook. A missed offer
   must be recorded as a routing failure, distinct from correct abstention.
   Fixes and changed product revisions require a new freeze before paid work.
4. Verify matching environments, protected inputs, independent before/gold checks,
   exact source permissions and unchanged source revisions. Test unrelated,
   expired, superseded and wrong-workspace decisions without paid model calls.
   Archived text remains untrusted evidence, never execution authority.

This preflight must inspect actual delivered instructions, not just a tool
allowlist. MCP server instructions and local skill files can otherwise expose
disabled components or ask the model to call unavailable tools.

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
