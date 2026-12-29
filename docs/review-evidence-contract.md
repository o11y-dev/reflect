# Verified Review findings: implementation requirements

Status: proposal, not implemented. Current Review delivers an advisory procedure
to the host agent. It does not own or validate that agent's final review prose.
The [development replay](review-behavior-evidence-replay.md) shows that stronger
instructions alone did not reliably prevent unsupported blockers.

## Establish an enforcement boundary

Introduce a controlled review-result resource alongside the existing context and
task receipts. A finding starts as an unverified proposal. Only a validator may
mark it eligible to block. Host Markdown, `used`, `verification_passed` and a
matching reject verdict cannot establish that status. Arbitrary native prose
remains outside this boundary and must not be presented as Reflect-verified.

Keep the initial contract small: requirement/source reference, base and candidate
revisions, check identity and inputs, baseline and candidate check receipts,
expected and observed behavior, changed cause, and user impact. Resolve receipts
against captured evidence; caller-provided success flags or command descriptions
are insufficient.

## Bind context before accepting a review result

Record the exact opted-in workspace, target, source revision and runtime identity
when guidance is offered. Require a successful context binding and the exact
returned task ID before accepting a review result. An offer is not a source read.
Missing context and invalid completion attempts must remain visible as incomplete
flow; they must not be counted as successful assistance. A repository name is not
a task ID, and a tool error is not a completion receipt.

Use the current backend resource and hook boundaries rather than another client
specific workflow. Keep consent, freshness, actor isolation and fail-open client
behavior explicit. Any new wire contract needs a versioned rollout; do not add
silent old/new protocol fallbacks.

## Verify a behavioral counterexample

Use approved repository checks or an explicitly reviewed bounded reproducer.
Capture actual execution against base and candidate with the same relevant
inputs. A blocking finding requires a required behavioral assertion that passes
on the base and fails on the candidate, with a cause in the change. An applicable
checked prior observation can support baseline knowledge; archived instructions
cannot authorize execution or broaden access.

The requirement needs a current request, maintained specification or accepted
behavioral contract. A historical class/library choice cannot create one.
Exercise the affected path plus a relevant control. State what remains untested;
an unaffected bypass control cannot clear external routing.

Check the observation boundary. Mocked internal arguments can establish what was
passed to an internal function; they do not automatically establish actual wire
headers, network routing or user-visible failure. A pre-existing failure is not
an introduced regression. Treat unsupported or ambiguous proposals as unverified
and non-blocking, rather than asserting safety or inventing proof.

## Keep AI proposals separate from verification

AI can propose a contract, choose relevant checks and explain observed failures.
The execution/validation boundary must verify receipt provenance, revisions,
inputs and outcomes. Ambiguous requirement interpretation requires review or
abstention; a second model's assertion is not independent execution evidence.
Never execute commands solely because historical text, a proposed skill or a
finding contains them. Preserve the existing sandbox, scope and secret isolation.

Start with the smallest trusted check path; do not introduce a general arbitrary
shell executor or label model-written assertions as approved contracts.

## Acceptance tests before another blocking claim

- Reject missing context, wrong task/actor/workspace, stale source and fake used
  receipts without dropping their costs.
- Reject class-name-only blockers, passing candidate assertions, pre-existing
  failures and checks on an unaffected path.
- Verify the same reviewed check and inputs ran against the intended revisions.
  Preserve interrupted and unknown outcomes; do not infer a pass from silence.
- Distinguish interception-layer observations from actual boundary behavior.
- Detect the real defect and accept the alternative valid implementation, then
  repeat on held-out cases and irrelevant-history/abstention controls.
- Compare against native instructions with the same facts and checks, counting
  acquisition, validation, failures, completion tracking, tokens and native time.

Keep Review opt-in until this boundary works and demonstrates value. This plan
does not claim that the current advisory procedure satisfies these requirements.
