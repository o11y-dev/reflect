# Task interpretation and delivery

Use the Delivery tab with a checkout root. This version uses backend API 16. Restart older backends after updating. The CLI defaults to your current directory. Use the exact workspace root recorded by Reflect. [Project filters](projects.md) in Sessions and Explore use recorded workspace identities; Delivery keeps its own checkout and evidence window.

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

The agent is disabled by default. Preview the selected task before enabling background calls. To preview native fallback data first, save `--native` with no agent. A preview shows the first chunk of one eligible task. Later chunks and other tasks have different content.

```bash
reflect intent configure --native
reflect intent preview --session SESSION_ID
reflect intent configure --agent codex --model MODEL_ID --daily-budget 20 --native
reflect intent analyze --period week --no-wait
reflect intent status
reflect impact --basis inferred
```

Include the provider and repository options again when saving if you want to keep them. Run `reflect intent configure` with no options to disable both integrations. Changing model, agent or native permission clears prepared interpretations for that project. The daily reservation count remains.

- The selected Codex or Claude CLI may send data to a hosted model. Approve only projects where this is appropriate. Masking is best effort. The CLI receives bounded user, assistant and tool excerpts with local citation numbers. Native fallback is optional and limited to timestamped records from supported local files up to 32 MiB. No tools are required for the analysis.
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
