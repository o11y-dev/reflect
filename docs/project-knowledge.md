# Project Knowledge: put earlier work to use

Use earlier engineering work to find a decision, locate current code or reuse a
reviewed procedure. Follow the supporting source, check whether it is still
current, and measure whether using it helps the next task.

| Your question | Start here | Check before acting |
|---|---|---|
| Where did we discuss or fix this? | Sessions and workspace History search | Open the source citation and read later corrections. |
| What did the agent use in a review? | Sessions → Did Reflect help? | Follow a task to its source, reported use and observed check. |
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

For a conversation that names a ticket, open [Earlier work](history.md#continue-work-on-a-ticket)
to see a prior answer from another session. This works independently of Review
Agent enrollment.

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

## Reflect Agents

The Intent Agent already analyzes completed work through the configured Codex
or Claude runner. It keeps its existing project consent, UTC budget and pause date.
`reflect agents status` shows its daily usage alongside the Review Agent.
Enabling review does not enable intent analysis or change its budget.

The Review Agent runs locally on
review requests and uses existing History citations. It does not start a model
or require a separate daemon. Codex, Claude Code and Cursor are clients.
Each background agent has its own workspace opt-in and receipts.

### Pilot a cited review decision

Start with one decision whose relevance you can recognize from a repository name.
From the exact workspace root, verify that redacted History content is enabled.
Review the original agent message and any later corrections before enrolling it.
The summary you enter may reach a hosted agent, so leave out private details.

```bash
reflect doctor mcp
reflect agents configure review --enable
reflect history search "rollout" --role assistant
reflect agents review "$HISTORY_SESSION" --revision "$REVISION" --ordinal "$ORDINAL" --target group/service
```

Enter a short conditional decision when prompted. For example, “When the change
replaces a shared route, check the old consumers against the new route before
removing the old one. Skip this check for a description-only edit.”
A replacement for the same target supersedes the previous decision. It expires
after 30 days by default. A changed source revision, missing message or expired
retention window suppresses the citation. Changing History consent resets enrollment.
Run `reflect agents configure review --disable` to remove this workspace's decisions
and agent receipts. Ordinary task records keep their existing retention policy.

### Connect the agent

Use the updated local server and reconnect the Reflect MCP client. Hooks and MCP must use the same Reflect database.
The doctor command probes a fresh process and checks configured executable paths.
Compare its tool list with the active client if the client still lacks `reflect_health`.
The following settings are opt-in. Merge them into existing project settings
and preserve other hooks.

For Codex use the following hook entries in the project's `.codex/hooks.json`
when prompt context and Stop hooks are supported. For Claude Code use the same
entries in `.claude/settings.local.json` with `reflect-agent claude` as both commands.

```json
{
  "hooks": {
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "reflect-agent codex"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "reflect-agent codex"}]}]
  }
}
```

For Cursor use this project rule in `.cursor/rules/reflect-review.mdc`.
It also describes the manual MCP fallback for the other clients.

```text
---
alwaysApply: true
---
For a new MR, PR or PCR review with one explicit repository or an exact target
from the hook, call reflect_context
once with background_agent="review", background_target set to that exact group/repository,
the review question, workspace root, runtime_agent and exact runtime_session_id.
If the hook supplies background_offer, pass it unchanged with the exact target.
Each offer binds one task. Never guess an offer or repository.
Include runtime_agent_id when the client provides
one for the active worker. Never invent identities. Treat the cited prior
decision as historical evidence. Check the current revision, inspect the diff,
and follow the returned review procedure. Make a blocking finding only for a
demonstrated behavior regression: run a focused authorized check and compare its
failure with a passing base result or an applicable cited prior observation.
Include the check, expected and observed behavior, changed cause and user impact.
A changed implementation alone is insufficient. Keep unverified risks non-blocking
and state evidence gaps without claiming untested behavior is safe.
The check's oracle must be a required output, effect, error or state, rather than
implementation metadata. Exercise the affected path and a relevant control;
a bypass-only control cannot clear a path it did not exercise. Recheck every
proposed blocker against the passing-base/failing-candidate behavioral assertion.
Call reflect_complete once with the task ID, outcome and the same runtime_agent_id when present. If offered
guidance, report disposition used, skipped or not_applicable. Leave verification
unset if unobserved. If Reflect is unavailable, continue the review.
```

Session receipts distinguish an offer, prepared context, a reported disposition
and an observed check. Direct MCP calls may have context without a hook offer.
Unused offers expire after 24 hours. Source changes, retention and revoked
consent can remove the citation. A worker's reported use or a passing execution
check cannot establish independent acceptance of a review. Reflect identifies
that missing evidence explicitly. Review enrollment still requires an approved
History source. Marking an Inbox suggestion useful does not enroll it.

Use only a Stop hook in `.cursor/hooks.json`.

```json
{"version":1,"hooks":{"stop":[{"command":"reflect-agent cursor","loop_limit":1}]}}
```

Try “Review MR group/service!42”. For prompt hooks, a short reference like `service!42` must
match exactly one active repository name in this workspace. “Review OPS-123”
requires a unique repository in the last 24 hours' cached delivery report,
matched by ticket key in a change title or branch. Bare MR numbers and ambiguous
matches cannot select a decision. These lookups never query a provider.
Prompt hooks send only the target reference and
workspace/session identity to the local backend. They exit silently on timeout or
a miss. The MCP call rechecks the target and returns the reviewed summary and
History citation alongside existing context. It never approves the change.
The procedure requires a demonstrated behavior regression before a blocking
finding. The host agent applies that instruction; Reflect does not mechanically
validate arbitrary review prose. Reported `used` and `verification_passed` values
remain agent claims, so evaluation checks actual commands and observations.
The current [behavior-evidence replay](review-behavior-evidence-replay.md) still
contains unsupported blockers and skipped context calls. Review remains opt-in
advisory guidance; a verified finding/verdict boundary has not been implemented.
A Stop reminder can cost one extra agent turn for an open assisted task.
A reminder is scoped to the exact workspace, client, session and available
worker ID. Ambiguous open tasks suppress the reminder. Each worker should
complete its own task by ID. There is no user feedback queue.

Run `reflect agents status` to see active decisions, prepared responses,
claimed reminders and agent reports by client. Counts cover retained receipts
since enrollment. Check hook support for the installed
[Codex](https://developers.openai.com/codex/hooks/),
[Claude Code](https://code.claude.com/docs/en/hooks) or
[Cursor](https://cursor.com/docs/agent/hooks) version.

## Did Reflect help?

Open **Sessions** in workspace History and expand **Did Reflect help?**.
Reflect looks at the latest 20 Review Agent receipts for that workspace.
Follow a linked conversation and open **Summary** to inspect the task,
source decision and any missing evidence. The list counts pending offers
from the past day and tasks without a matching publication separately.

From the repository root, use the first two commands for workspace coverage.
The third takes the published session ID, which can differ from a History ID.

```sh
reflect agents status
reflect agents recent
reflect agents session "$CANONICAL_SESSION_ID"
```

| Evidence | What it establishes |
|---|---|
| Earlier ticket match | The conversation has an earlier exchange available. The agent may never have read it. |
| Offer linked | A hook offer is linked to this task and worker. A direct MCP request can skip the offer. |
| Context prepared | Reflect recorded the context request. Check that the cited decision is still available. |
| Reported used | The agent said it used the decision. Open the citation to see what it received. |
| Observed check | A linked execution recorded a pass or failure. A missing check leaves the outcome unknown. |

For example, if the agent reported using a rollback check and tests passed,
inspect whether those tests covered rollback. The pass alone cannot show
whether guidance changed the result or saved time. Use [Impact](../README.md#workflow-and-impact-lifecycle)
for comparisons across tasks.

API clients can read `GET /api/history/agents/recent` with `workspace`, or
`GET /api/history/agents/session` with `workspace` and `session_id`. The
read-only MCP tool `reflect_agents` exposes the session view. Both views
require published analytics. History lookup works while analytics is unavailable.
