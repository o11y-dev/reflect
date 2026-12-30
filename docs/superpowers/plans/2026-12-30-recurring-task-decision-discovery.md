# Recurring tasks and decision discovery

**Implementation plan · 30 December 2026**

**First milestone** — An engineer confirms a recurring decision and uses the
Inbox suggestion to spot a problem they overlooked in a later task.

Start on `feat/guidance-efficiency`. Read [the repository conventions](../../../AGENTS.md)
and [how project intent analysis works](../../intent-delivery.md). Implement and
test the evidence rules before running the pilot on the computer that holds the
approved sessions. The pilot has not run yet.

## What the engineer sees

After project opt-in, the existing Intent agent analyzes completed work in the
background. Inbox shows **at most one suggestion per recurring task family**.
Keep the existing Preview and Analyze actions. Add no command or agent.

### Example card with fictional counts

> **Check whether older records must still load before changing a schema**
>
> In eight similar migrations, three conversations included an explicit
> correction about compatibility. One migration explicitly allowed a clean break.
>
> Check the compatibility requirements. If they leave this choice open, ask
> whether existing records need to survive the migration.
>
> View evidence · Useful · Dismiss

The evidence view should make it easy to inspect the original choice, the
correction and the case where a different choice made sense.

## Implementation order

1. **Find comparable work.** Start in `src/reflect/intent_analysis.py`. Today
   `coaching()` takes the first matching prompt or context suggestion. Add a
   regression showing that one task cannot establish recurrence and reversing
   input order cannot change the winner. Use current, eligible, closed execution
   units from one exact workspace and repository. Group by the requested goal
   and affected artifact scope. Use procedure signatures to find candidates.
   Require cited requests to support a shared objective. Similar tool sequences
   or a broad label such as “implementation” alone are insufficient.
2. **Link decisions across turns.** Extend the existing structured interpretation
   with the choice, observed alternative, relevant constraints, rationale and
   references to the session, execution and source message or tool event.
   Distinguish explicit clarification, repository evidence, a stated assumption
   and unknown rationale. Include a later user turn in the same conversation
   when it explicitly corrects that choice. Validate citation identity, role,
   order and revision locally. A later edit, a generic “corrected” session label
   or a passed check cannot establish the reason for rework.
3. **Select one suggestion.** Count each independent conversation root once per
   decision, even if the choice recurs across turns. Exclude duplicate captures,
   retries of the same task, benchmark replays and unresolved parentage.
   Count child sessions with their parent.
   Require at least **three independent roots**, **two observed alternatives**
   and **two roots with explicit corrections** about that decision. Preserve
   counterexamples. Abstain if different requirements explain the variation or
   the evidence cannot support the link. Compute counts locally. Rank by
   the number of roots with corrections, then total supporting roots, highest
   first. Break ties by stable decision ID. Keep the winner for each family.
4. **Publish and review.** Add `decision_suggestions` and `decision_coverage`
   to the existing `GET /api/enrichment/inferred` report. Include exclusions,
   evidence gaps and truncation. Replace the single-example prompt/context
   picks for this flow. Keep unrelated coaching, workflow eligibility and
   recorded Impact unchanged. Render escaped, source-linked cards in Inbox.
   Store Useful and Dismiss locally against the project, suggestion identity
   and evidence revision. Preserve dismissals on unchanged refreshes. Withdraw
   stale or revoked evidence. Reading Inbox never starts inference.

Use the existing enrichment worker, project policy, redaction, cache and daily
reservation ledger. Keep source and model text untrusted. Disable tools and
reject invented citations. A suggestion cannot install instructions, change a
skill, block Review or confer authority on archived text.

## Small pilot on real local sessions

1. **Freeze the sample before inspecting outcomes.** Use the most recent 12
   eligible independent conversations from one approved local project, ordered
   chronologically. Keep all turns and children of each root together. Use the
   oldest eight for discovery and seal the newest four for validation. Keep the
   split, source revisions and raw records private. Exclude all validation
   content and derived summaries from grouping, prompts and ranking. Stop with
   a coverage report if fewer than 12 qualify.
2. **Preview the exact input.** Extend Delivery's existing Preview for the
   pilot. The current preview only shows one chunk of one task. Show the entire
   bounded, redacted eight-session packet, omissions and configured model
   before sending anything. Respect existing native-content permissions. The
   configured Codex or Claude Code provider may receive the previewed excerpts.
3. **Analyze once.** Bind Analyze to that frozen preview. Recheck consent,
   budget and source revisions before launch. Reserve at most **one Intent
   invocation for the whole pilot**, including failed or interrupted starts.
   Skip the usual per-task calls for this sample. No retries, model fallback or
   automatic reruns. Freeze the result before opening validation work. A CLI
   invocation limit does not guarantee a provider request count or dollar cap.
4. **Test the added information.** Before showing any card, give the reviewer
   the four original requests and their initial constraints. Lock the unaided
   checks for all four. Then show the frozen suggestions and their evidence.
   Have the reviewer verify each pattern and record which checks they would
   add or why each suggestion does not apply. Lock those answers before
   revealing later turns. Compare both sets of answers with actual corrections
   and valid alternatives. Record every miss, false alarm and abstention.

**Promising result** — A reviewer confirms the pattern and identifies at least
one additional, specific check that anticipates an actual correction missed
unaided. The suggestion must leave a valid alternative alone and produce no
unsupported or harmful recommendation. Report insufficient evidence if the
sample lacks a relevant correction or valid control. Keep negative results.

Report coverage, model usage, available price estimates, failures and elapsed
time for preparation, analysis and review. Leave unpriced costs unknown. A
retrospective hit shows potential usefulness. Measuring fewer corrections or
lower cost requires a [subsequent prospective comparison](2026-12-15-engineer-learning-cycle.md).

## Verification before the pilot

- Cover cross-turn corrections, legitimate differences in constraints, unrelated
  follow-ups, duplicate and child sessions, mixed goals, wrong projects, missing
  evidence, ranking ties and abstention with model-free tests.
- Exercise preview isolation, hostile transcript text, forged citations, stale
  sources, policy changes, exhausted budgets, duplicate submissions and failed
  starts. Verify zero calls on preview, dashboard reads and unchanged refresh.
- Check Inbox evidence links, feedback persistence and empty states. Run the
  enrichment and procedure tests, dashboard contracts, Ruff and the full suite.
  Rebuild both dashboard artifacts from the authored frontend and verify byte
  parity. Update the intent guide and unreleased changelog with the implementation.
