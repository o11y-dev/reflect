# Project Knowledge: put earlier work to use

Use earlier engineering work to find a decision, locate current code or reuse a
reviewed procedure. Follow the supporting source, check whether it is still
current, and measure whether using it helps the next task.

| Your question | Start here | Check before acting |
|---|---|---|
| Where did we discuss or fix this? | Sessions and workspace History search | Open the source citation and read later corrections. |
| Where is this implementation now? | Explore → Context & system → Memory | Check the repository, source lineage and current file hash. |
| How did we handle this procedure? | Skills and Workflows | Inspect the exact version, prerequisites, evidence and review state. |
| Does this procedure save useful work? | Impact | Check independent outcomes and comparable time/cost, including setup. |

## Find an earlier decision

From the repository whose saved sessions you want to search:

```bash
reflect history status --workspace "$PWD"
reflect history configure --workspace "$PWD" --include-content
reflect history sync --workspace "$PWD" --wait
reflect history search "a phrase from earlier work" --workspace "$PWD" --mode phrase
```

Content indexing is an explicit workspace choice. The default retention is 90
days and tool excerpts remain excluded. In Sessions, select the workspace, open
the result and follow its source citation. Read later messages before treating a
proposal as an accepted decision or a successful fix. The read-only History MCP
tools expose the same workspace-scoped records; see [History](history.md).

To revoke the indexed content:

```bash
reflect history configure --workspace "$PWD" --no-content
```

## Check current code and reusable procedures

Memory can supply compact Python definition locations from structured file
operations captured during earlier work. It indexes observed files, checks their
current hash and source lineage, and suppresses locations already supplied in the
question. Unobserved files, other languages and ordinary prose queries can yield
no extra context. See the [availability check](evaluation.md#plan-a-bounded-live-trial)
before planning a memory comparison.

Completed native Codex `FileChange` items supply file observations automatically
on refresh. Their current Python definitions can become source-checked locations;
patch text does not become instructions. Failed changes and unsupported shapes do
not seed facts. Some shell-only edits still have no structured file event. History
can search opted-in text, but commands alone do not establish file locations.

An empty memory check means there is no additional file context to test; it does
not mean earlier conversations are unavailable. A supplied filename or module
location is also withheld as redundant context.

Skills hold exact procedure versions with supporting evidence. Inspect the
mechanism, target, prerequisites and abstention conditions before choosing one.
Review and installation are explicit. A candidate match or an instruction read
does not establish that the procedure applies, was followed or improved the result.

Retrieved text and memory remain untrusted reference data. They do not authorize
commands or override the current task's instructions. Check current source and
independent validation before reusing a procedure.

## Check whether review history has reusable references

From the Reflect checkout, set `WORKSPACE` to one project that already permits
History content. Run the local diagnostic against an existing report snapshot.

```bash
poetry run python scripts/evaluate_project_knowledge.py --workspace "$WORKSPACE"
```

The script reads at most 1,000 recent native root sessions. It examines the first
retained request and the last assistant reply before a follow-up, skipping
untimed, expired, truncated or incomplete pairs. It considers up to 64 messages
in the exchange and the first 16,000 characters of each selected text. Explicit
PCR mentions and change-review wording are sampling heuristics. A first retained
request may be a follow-up if earlier messages expired.

For each workflow, the older half supplies examples. For each later request,
only prior replies that ended before it started are eligible. Exact duplicate
questions are excluded from retrieval. Different sessions may concern the same
work. The diagnostic prints counts only and invokes no model.

- `scorable` counts replies with a ticket key or supported file path absent
  from the request. These are historical references of unknown correctness.
- `any_prior_hits` counts targets where at least one earlier example contained
  such a reference. Zero means the sample cannot distinguish ranking methods.
- `recent_hits` and `matched_hits` compare the latest eligible example with the
  one sharing the most distinct request words. Neither uses target answers to rank.
- `current_context_*` checks today's source-validated repository symbol lookup
  separately. It cannot establish what knowledge was available in the past.

This exploratory check does not measure procedure reuse, engineering quality or
savings. Keep these examples separate from fresh controlled tasks.

## Test one useful change

Choose a repeated task before looking at its outcome. Freeze the same requirements
and independent acceptance checks for work with and without the additional
guidance. Keep source work separate from the held-out tasks and record exactly
what extra context the guided run receives.

Use [the evaluation guide](evaluation.md) to prepare the comparison. Preparation
and availability inspection call no model. Live runs require an explicit bounded
scope and can incur provider charges. Include failed and incomplete attempts,
source work, consolidation, indexing, lookup, inspection and execution overhead.

In Impact, inspect saved controlled tests separately from workflow cohort
comparisons. Check correctness first, then compare the predeclared time or
verified-priced-cost metric. Missing checks, usage or prices remain unknown. A
faster failed task is not a useful improvement.

## What is established today

History, current-source checks, exact skill versions and controlled comparison
reports are implemented. Successful browsing or a passing model request alone
does not establish engineering savings. [Recorded evaluation results](evaluation-results.md)
retain the earlier unsuccessful experiment and the evidence still needed for the
full learning/reuse goal.

For a team pilot, start with one repository and a recurring task. Keep the
procedure only when its checks pass and the complete comparison supports a useful
improvement; record ties, regressions and abstentions too.
