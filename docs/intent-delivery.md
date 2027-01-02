# Task interpretation and delivery

Use the Delivery tab with the exact checkout root recorded by Reflect. The CLI
defaults to your current directory. Delivery keeps its own checkout and evidence
window, separate from [project filters](projects.md) in Sessions and Explore.
After an update, [verify that the backend matches the CLI](upgrading.md#verify-the-installation).

## Sensitive workspaces

**If session data must stay on this computer, stop before enabling Intent or
running the provider pilot below.** A locally installed Codex or Claude CLI can
send excerpts to a hosted service. Redaction is best effort. `--native` allows
reading local sources and gives no guarantee about where inference runs.
An enabled project can also start analysis after refresh.

Follow the [local-only pilot plan](superpowers/plans/2026-12-30-local-only-decision-pilot.md).
The offline runner and read-only eligibility check are proposed work. The
current decision pilot Preview makes zero model calls but can save a sample
and display sensitive text.

## Start with local Git

```bash
reflect delivery sync --period month
reflect delivery list
reflect delivery show COMMIT_SHA
```

Sync reads local branches, remote-tracking refs and HEAD without fetching. It reconciles reachable commits and caches file counts and line changes by checkout and SHA. A shallow clone or missing refs can limit coverage. Merge commits may have no line statistics. Local history alone cannot establish who directed a change or whether it passed CI.

## Optional project settings

Each save **replaces the project settings**. Choose a provider only if you want sync to contact it. Use an authenticated GitHub.com or GitLab.com CLI. Use a provider project matching the local checkout.

```bash
reflect intent configure --provider gitlab --repository group/subgroup/project
reflect delivery sync --period week --no-wait
reflect jobs show JOB_ID
reflect delivery show 123
```

For GitHub, use `--provider github --repository owner/repo`. Sync lists changes updated in the chosen window across all authors. Opened and merged counts use the respective event dates. Local commit counts use commit dates. Sync reads provider metadata and commit lists. GitHub shows submitted reviews and head checks. GitLab shows approvals and a matching head pipeline. Missing checks are unknown. A failed sync leaves the last saved report in place. Check its timestamp. Use `--offset 100` to continue a list.

Each change can have multiple links. A captured operation receipt or full SHA association is evidence of that operation only. Commit receipts use the recorded command directory and a verified checkout root when available, including subfolders and work outside a session's primary project. Previously resolved identities remain usable when a temporary checkout disappears. Provider receipts follow their exact recorded URL. A SHA recorded for another repository does not establish a local link. Branch and time matches are hints.

An execution contributes its recorded uncached input, cache-read input, cache-write input and output tokens and available estimated cost only when all its confirmed delivery targets match one change. Reasoning tokens are already included in output. Other confirmed targets, including those outside the report window, leave usage shared and unallocated while preserving the links. This prevents separately synced repository reports from each claiming the full execution. Shared token figures describe overlapping report scopes and must not be added across reports. Positive cost coverage is displayed separately. The estimate is neither a bill nor evidence of savings. After updating, run `reflect delivery sync` to recalculate an older saved report.

## Optional intent analysis

The agent is disabled by default. Preview the selected task before enabling background calls. To preview native fallback data first, save `--native` with no agent. Ordinary Preview shows the first chunk of one eligible task. Decision pilot Preview shows the full discovery input. Later chunks and other tasks have different content.

```bash
reflect intent configure --native
reflect intent preview --session SESSION_ID
reflect intent configure --agent codex --model MODEL_ID --daily-budget 20 --native
reflect intent analyze --period week --no-wait
reflect intent status
reflect impact --basis inferred
```

Include the provider and repository options again when saving if you want to keep them. Run `reflect intent configure` with no options to disable both integrations. Changing model, agent or native permission clears prepared interpretations for that project. The daily reservation count remains.

- The selected Codex or Claude CLI may send data to a hosted model. Approve only projects where this is appropriate. Masking is best effort. The CLI receives bounded user, assistant and tool excerpts with local citation numbers. Native fallback is optional and limited to timestamped records from supported local files up to 32 MiB. The runner disables tools. A reported tool call invalidates the response.
- After a successful refresh or publication, enabled projects analyze newly completed executions, prioritizing ambiguous tasks. Historical runs are explicit. A pass visits up to 40 changed tasks. Rerun historical analysis to continue. `day`, `week`, `month` and `all` are supported. The daily budget counts invocations across manual and automatic runs per project in UTC. Each chunk reserves a slot before launch, including failed attempts. A zero budget pauses new calls.
- Missing requests and conflicting classifications stay unknown or mixed. Reflect keeps model proposals separate from recorded checks, outcomes and human decisions. Review citations in the task timeline. Inbox coaching uses the analyzed sample. Workflow opportunities require a matching procedure and three independent checked sessions at a checked ratio of at least 60%. No recommendation is applied automatically.
- Inferred Impact compares distinct independent sessions on each side of the recorded exposure time, within one interpretation generation, task family and scope. Sessions spanning both sides are excluded. Missing metric data, including unsupported contract adherence, can prevent a comparison. These are exploratory associations. Recorded Impact and its frozen evidence remain unchanged.
- Local analysis data and usage receipts live beside the report database in `DATABASE.analysis.sqlite`. Treat it as private. Provider synchronization and CLI inference run on the agent worker. Opening a report never invokes either.

## Time-limited background pilot

Preview locally with the model disabled, then use the confirmed checkout as the working directory.

```bash
reflect intent configure --native
reflect intent preview
reflect intent configure --native --agent codex --model MODEL_ID --daily-budget 20 --pilot-days 7 --discover-host github.com --discover-host gitlab.example.org
reflect intent analyze --period week --no-wait
reflect intent status
```

The activation date counts as the first UTC day. A seven-day pilot stops admitting calls at midnight UTC after the seventh date. Results stay local for review. The worker revisits the seven days before activation and newly closed work after successful publications. It prioritizes independent conversations within each group. Until 22:00 UTC, history can only use the first half of the daily allowance. Manual attempts share that budget. Repeat the complete configuration with a zero budget to pause without clearing the saved interpretations.

Each optional discovery host authorizes read-only provider requests for explicit repository targets in the selected workspace, including attempted operations. Use GitHub.com and at most one GitLab hostname for unqualified GitLab project IDs. Configure the corresponding authenticated CLI for each host. The worker checks repository identity, uses cached changes and schedules a monthly-window sync at most hourly during the pilot. Shell-only credentials may be unavailable to a background service. When a provider is unavailable, a prior report containing its changes remains visible with its original sync time and a warning. Discovery does not prove authorship. Unique matching Git patches are hints and do not allocate usage.

Observed patterns show recurring action sequences across at least three independent conversations. They remain unverified. Changes to candidate counts update live diagnostics independently of saved Impact results. Where an older assessment can be verified, Reflect can append a reassessment using the same frozen tasks after rechecking eligibility and metric coverage. A changed task boundary or missing required data can still block the comparison.


## Recurring decisions in Inbox

With Intent enabled, Inbox can show one conditional check for a recurring goal
and artifact in the same project and repository. Open **View evidence** to
inspect the cited request, choice, rationale and any explicit reversal. A tool
event, a passed check or an edited file alone cannot establish a correction.
The rule needs a comparable procedure, three independent roots, two options
and two roots with explicit corrections. Children count with their parent.
Duplicate observations, unresolved ancestry, mixed tasks and marked retries
or replays cannot supply extra support.

Reflect conservatively requires quoted goal and scope, the selected option,
and an explicit change of direction on a shared subject. The current English
wording checks can miss paraphrases and terse corrections. Different stated
requirements are grouped separately. Ranking uses corrected roots, then total
roots and finally the decision ID. Missing evidence, exclusions and truncation
appear alongside the suggestions. Counts describe the analyzed sample only.

**Useful** records local feedback. **Dismiss** hides the same suggestion for
the same project and evidence revision, even after a refresh. New evidence
can bring a suggestion back. Neither action installs guidance, blocks a review
or changes recorded Impact. Inbox reads never start a model. Stale report
generations hide cards until analysis checks the current evidence again.

### How to read the evidence

For a migration, a useful check might ask whether existing records must remain
readable. Expand **View evidence** to compare the initial choice with each
later user correction. Follow the session or event link to review the source.
An uncorrected choice may be a legitimate alternative. Silence alone cannot
show that the choice was right.

Intent considers the choice, strongest opposing evidence, conditions and
exceptions together in the existing call. The model proposes a check. Reflect
validates event numbers, speaker roles, ordering and exact quote spans against
the local packet. Only an explicit later user reversal can cross into a
subsequent execution in the same session. The local clock ordering must be
unambiguous. An unmatched, ambiguous or malformed proposal receives a reason.
If it could hide a counterexample, Reflect withholds the affected decision.
Independent evidence can still support another suggestion.

The denominator in Inbox is analyzed executions. In the pilot it is discovery
conversations. Accepted and rejected counts refer to proposals. Unresolved
proposals are a subset of rejected proposals, so do not add them twice.
Published checks count visible families. Omitted evidence rows count additional
roots beyond the displayed examples.

| Inbox state | What to do |
| --- | --- |
| No recurrence | The examined sample yielded no repeated choice. Continue working normally. |
| Insufficient evidence | Check the rejection reasons and independent root count. No manual validation is needed. |
| Missing or partial coverage | Check project settings, stale evidence, omissions and pending work in Delivery. |
| Failed or interrupted | Inspect the attempt and the local CLI configuration. The spent scope stays closed. |
| Dismissed | The same decision stays hidden for that evidence revision. |

Preview, opening Inbox, viewing evidence, feedback and local rechecks start
zero model calls. A validator update replays retained proposals on the next
analysis of unchanged sources. The original response assessment and usage
remain separate. A new interpretation prompt, different model or changed
source can require a new ordinary invocation under the project policy.
An interruption still consumes its reservation. A missing price or incomplete
token counters mean unknown cost. CLI elapsed time excludes human review.

The local analysis database stores bounded redacted proposals, source hashes,
dispositions and usage. Treat it as sensitive. Disabling the agent or changing
model or native access removes private interpretations. A source change
invalidates dependent suggestions on refresh. A source removed from a sealed
pilot invalidates its private answers on recheck. The reservation stays closed.
Historical failures with no retained response cannot be reconstructed.

## Run a single decision pilot

This procedure requires permission to share excerpts with the configured
provider. For a no-upload project, follow [Sensitive workspaces](#sensitive-workspaces).

1. Select the approved project and period in Delivery. Check **Decision pilot**
   and choose **MR / PR reviews**, **PCR reviews** or **All tasks**. Click
   **Preview task**. Review samples require an explicit review or investigation
   request in the opening turn. With native access and an existing History
   index, only retained, opted-in opening requests linked by timestamp to
   exactly one execution are eligible. Missing or ambiguous matches are
   excluded. PCR takes precedence when the request also mentions a
   linked MR. The largest matching workspace and repository group is selected
   before the chronological split. Smaller groups cannot add support. The
   selection is bound to Preview and rechecked before launch. The period selects conversations. Eligible closed
   turns and children stay with the root. Fewer than twelve eligible roots
   produces coverage only. Preview holds out the four newest roots by start time. It takes
   the eight most recent earlier roots whose eligible work, including child
   executions, ended strictly before the first holdout began. Missing cases
   stop the trial. Holdouts stay out of discovery, cached summaries and
   ordinary task analysis. The discovery packet must have a common procedure
   in at least three independent roots with a visible request. Preview explains
   overlap, missing operations, unknown targets, parallel steps and signal
   limits. A blocked preview reserves no budget. Shared procedures alone
   cannot establish a recurring decision. If procedure support changes, open
   a fresh preview before starting analysis, even when the excerpts look identical.
2. Inspect the model, instructions, all eight redacted inputs and omissions
   before continuing. Each packet keeps up to 36 events per root, favoring dialogue and both ends of the conversation. Long roots contribute the first and last six units. Masking is
   best effort. Anonymous session and execution labels distinguish child work and later turns.
   The selected provider may receive this content. A paused or
   expired project cannot start a call.
3. With the same project and pilot selected, click **Analyze task history**.
   Reflect checks the preview, source revisions, permissions and shared daily
   ledger again. One reservation covers the whole pilot, even on interruption
   or failure. It never retries or falls back to another model. One CLI launch
   can make multiple provider requests. Usage and a local price estimate are
   shown where available. Unpriced work remains unknown.
4. A run with no supported suggestion closes automatically. It retains its
   usage and exclusion counts. No questionnaire is needed and benefit remains
   unverified. With a suggestion, use **Resume pilot review** to return to the review. Record all four unaided
   checks before locking them. Verify the proposed patterns and record added
   checks or reasons to abstain. Lock those answers before inspecting subsequent
   turns. Record missed corrections, valid alternatives, false alarms and gaps
   for each case. A missing opening or truncated outcome is a gap.
5. A promising result needs a confirmed pattern, an additional check that
   anticipates a missed correction, and an unaffected valid alternative with
   no harmful suggestion. Otherwise retain a negative or insufficient result.
   This retrospective exercise cannot establish savings or fewer corrections.

A validator-only recheck appears separately after the unaided answers are
locked. It cannot replace the frozen result. Previous samples remain closed.
The one-shot state, feedback and answers stay in the local analysis database.
Changing model, agent or native access revokes the private pilot result and
preserves a consumed reservation. Keep the split and evidence private.
