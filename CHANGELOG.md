# Changelog

## 0.9.8 (unreleased)

Pick up a ticket from an earlier session and see what your agent used in a review.

- **Sessions** links a request to an earlier answer in the same workspace. Read the original message and later corrections. History works while analytics is still loading.
- **Did Reflect help?** shows offers, agent-reported use and checks on the same task. A passing check alone cannot establish savings.
- **Inbox** explains why a recurring decision qualifies or why the evidence falls short. A pilot with no supported check closes without a questionnaire.
- **Delivery and Impact** keep repository activity, task interpretation and measured outcomes separate.

**Upgrading** — This release uses backend API 19. Restart the server with your existing settings, reload the dashboard and reconnect MCP clients. Run `reflect doctor mcp` to verify the installation. Review the [upgrade guide](https://github.com/o11y-dev/reflect/blob/v0.9.8/docs/upgrading.md) before starting a previously frozen evaluation. History content indexing and model analysis remain opt-in.

<details>
<summary>Full changes, dependencies and migration notes</summary>

### Dependencies

- Add ijson for bounded streaming of historical conversation documents.

- Use the Zstandard backport for reading compressed sessions on Python 3.12 and 3.13.

- Add PyYAML to read GitHub Copilot CLI workspace metadata.

- Declare httpx as a runtime dependency for the shared asynchronous local backend client.

- Accept OpenTelemetry hooks 0.15 alongside 0.14; telemetry tests preserve source-specific capability and provenance differences.

### Added

- Validate a local review dataset with `reflect schema validate-dataset`. Check time boundaries, repeated inputs and shared groups, and count unverified examples separately. `reflect schema export --kind decisions` writes the schema only.

- Find earlier ticket exchanges directly in Sessions, `reflect history earlier` and the read-only `reflect_earlier_work` MCP tool. Links bind the workspace, conversation revision and message.
- Inspect review offers, reported use, observed checks and missing evidence in Sessions and `reflect agents recent`.

- Surface cited recurring decisions in Inbox with local feedback and an optional, preview-bound eight-conversation Intent pilot with optional MR/PR or PCR review sampling, anonymous session and execution labels, and four sealed review cases.

- Match Review Agent guidance to repository shorthand and tickets using workspace-local decisions and recent delivery records. Ignore subagent notifications and ambiguous references.

- Introduce Reflect Agents with an opt-in Review Agent for Codex, Claude Code and Cursor, one-shot agent reminders, session assistance reports and a fresh stdio probe via `reflect doctor mcp`.

- Add a local review-history diagnostic for comparing reference reuse and checking current repository knowledge without model calls.

- Filter Sessions and Explore by a recorded project, with full-root choices, explicit unassigned sessions, shared usage/tool scope and persistent URLs.

- Freeze explicit OpenAI-key authentication across native pilot source capture, discovery and comparison. Pilot preparation records the credential mode and endpoint fingerprint; missing keys stop before reserving a model start.

- Add a Project Knowledge guide connecting earlier-work search, current code locations, reviewed procedures and controlled benefit checks.

- Browse and search local conversation History independently of analytics through Sessions, `reflect history`, five read-only MCP tools and the bundled `reflect-history` reference skill. Native indexing uses private SQLite/FTS storage, incremental checkpoints, revision-bound message windows and explicit workspace content/tool consent.

- Load session Summary, Execution, Changes and Evidence on demand from bounded canonical queries without reloading the conversation.

- Run time-limited background intent pilots with independent session sampling, redacted evidence, unverified patterns and repository discovery across trusted hosts.

- Add opt-in, budgeted task interpretation, separate exploratory Impact comparisons and a Delivery view for local Git, GitHub and GitLab evidence.

- Read Cursor skill-authoring output as bounded native streams. Require a matching session and successful terminal record, extract the final assistant body, and support an explicit catalog-checked model route through discovery job arguments. Draft evidence and review gates still apply; native usage remains unverified.

- Add explicit per-execution OpenAI-key authentication for native Codex evaluations. Freeze the endpoint and credential source, keep keys out of plans/arguments, and expose the configured mode separately from authentication success.

- Enforce intervention availability before paired evaluation trials reserve a model start. Recheck exact reviewed skill availability and publication freshness, preserve baseline isolation, retain immutable preflight history and blocked reports, and require a frozen purpose for empty-context controls. Availability does not establish semantic applicability or actual selection.

- Add bounded, opt-in AI diagnosis of captured repository work through `reflect diagnose`. Freeze a text-only request and one-attempt budget, retain failures and token usage, and inspect evidence-cited hypotheses and guarded exact-version proposals in CLI, API, read-only MCP and Impact. Diagnosis cannot select, stage or deploy instructions; semantic verification and operator review remain required.

- Automatically record model-free skill-maintenance assessments when tasks complete and reassess them after captured evidence refreshes. Inspect immutable receipts and bounded provenance graphs through CLI, API and MCP; distinguish reported completion, explicit selection, historical offers, observed references and check results. Authoring and deployment remain separate reviewed steps.

- Propose skill reuse, exact-version updates, new scoped skills or abstention with `reflect skills discover --maintenance`. Recheck canonical evidence, require new independent checked support for a rewrite, retain decision provenance and preserve deployed versions. Weak, changed, incompatible or unavailable bases abstain; every new or changed instruction remains pending operator review.

- Inspect additional repository-context availability through `reflect evaluate preflight` and the shared read-only API. Empty and unavailable checks fail closed for comparison setup; explicit empty-context-overhead controls remain visible. Eligibility is separate from semantic applicability, actual delivery and execution authorization.

- Automatically retain source-checked Python symbol locations from structured file observations during refresh. CLI, API and MCP context reuse compact matching locations without authoring rules; stale, unrelated and already-supplied locations are suppressed.

- Add explicit `any_terms` skill-metadata retrieval across CLI, API and MCP for task-language queries. Return matched words and unassessed applicability, preserve strict search and registry filters, and require caller inspection before selecting instructions.

- Inspect compact skill-version applicability and exact-instruction views through CLI, API and MCP. Applicability remains explicitly unassessed, and incomplete previews carry truncation flags.

- Connect bounded Codex source sessions, scoped discovery, exact reviewed skill versions and independently checked held-out trials. Share frozen plans and controlled reports across Skills/Impact, CLI, API and read-only MCP inspection. Keep setup costs, delivery, completion claims and correctness distinct; preserve unknowns and blocked discovery.

- Evaluate additional guidance with six local paired engineering scenarios, independent acceptance checks, retained failure/incomplete evidence, optional explicit price estimates and portable HTML/Markdown/JSON team reports. `reflect evaluate` supports native Codex, external argv runners and a no-cost simulation that repairs both variants identically.

- Browse sessions beside the conversation, with persistent desktop navigation, a compact mobile session switcher, visible search and a search keyboard shortcut. Session selection preserves the current filters and browser history.

- Compare session resources and versioned heuristic quality through Sessions A/B, matched Explore cohorts, `reflect compare`, and read-only MCP tools. Shared backend responses include complete-history membership, distributions, context profiles, coverage and paginated source evidence.

- Expand session tool calls in Execution to inspect each child command, its captured result, and its exit code.

- Discover skills from the Skills tab or CLI with project-scoped evidence, a shared authoring harness picker, reviewable drafts, and citations to captured actions.
- Limit each discovery prompt to 16,000 bytes, show native Codex authoring token counts, and skip authoring when all eligible evidence is already covered.
- Recognize individually attributable results from wrapped sequential and parallel tool calls in session inspection and procedure evidence.

- Explore’s Git & delivery pie chart shows captured command counts and shares across the selected scope, including commands with unknown outcomes.

- Compare local Codex and Cursor session records with the published Sessions page using `reflect doctor sessions`.

- Durable local backend jobs and authenticated loopback API, with process-isolated refresh, crash recovery, and published evidence generations.

- Create a workflow directly from an Inbox finding, retaining its server-resolved evidence, repository scope and measurement metric through preview and enablement. Existing linked workflows are reused; proposed instructions remain explicitly unverified.

- Create a workflow from editable instructions in the dashboard, save an explicitly unverified draft, preview exact project changes, and enable it through the existing review flow. Draft instructions survive request failures, and unavailable previews explain how to continue.

- Source-backed workflow procedures distinguish captured operations from proposed safeguards, abstain on missing task intent, and count independent session roots.

- A reproducible synthetic public demo with linked findings, reviewed skills, source sessions, and comparison evidence, built through the existing telemetry pipeline and SQL views.
- Workflows and skill drafting share bounded execution procedure evidence: ordered operations, artifact areas, exact check scope, independent-session support, and failed or uncertain examples. Both detail views explain why executions match.
- Skills now includes a bounded “Where used” graph and evidence table, linking observed reads, agent reports, executions, sessions and checks without guessing missing versions or ownership.
- A validated graph vocabulary and execution/check relationships retain canonical source references; chronological assessments identify edits that invalidate a check.

- Read-only `reflect impact` CLI inspection shares the MCP comparison ledger, including exact measurement lookup, eligibility reasons and guidance exposure coverage.
- Shared evidence-based usage measurements, session insights, and captured Git/GitHub/GitLab activity across CLI, MCP and the existing dashboard, with explicit coverage and unknown outcomes.
- Integrated M1–M7 Usage widgets for cost, token buckets, turns, paired tools, elapsed time, pauses and model switching, alongside existing charts and Git session drill-downs. Shared measurements include mean/p95 durations and per-bucket pricing/usage coverage.

- Added a read-only MCP comparison of verified execution units with and without Reflect guidance, scoped to the same repository, task archetype, and model. It reports selected skill outcomes separately from guidance delivery and withholds cost averages when pricing is missing.
- Guidance comparisons expose cache token mix, observed cache-read share, verified success rate, and cost per verified success to show cost drivers alongside outcome.

### Changed

- Explain Inbox abstentions, evidence gaps and eligible recurring checks. Show exact citations, applicable conditions, exceptions and alternative choices. Recheck retained proposals locally after validator changes.
- Link a Review hook offer to one exact task, worker and current source. Separate context, reported use and missing independent acceptance in session history. The History migration preserves prior receipts without inventing past offers.

- Specify affected-path coverage and passing-base/failing-candidate behavioral assertions in opt-in Review guidance. This remains advisory: development replays still contain unsupported blockers and missing-context failures, so it is not a verified blocking gate.

- Show the actual controlled-evaluation treatment, precise USD estimates, task-time totals and measurement coverage in Impact. Keep workflow comparison counts distinct, and make long AI questions readable on mobile without hiding the complete question.

- Explain the engineering value and evidence requirements in the Inbox, Workflows, Skills and Impact views, including a useful next step when no controlled tests are recorded.

- Reuse per-session tool counts and graph nodes during refresh. Decode step attributes once when grouping workflow activity into turns.

- Speed up context evidence refresh by loading step timing only for potential skill reads and context replies.

- Show which session maintenance step is running after raw telemetry processing, including the number of sessions in scope.

- Give the report writer a 64 MiB SQLite page cache and request utility priority on macOS when normalizing at least 1,000 pending events.

- Record pilot measurements and current evaluation limits in repository documentation, preserving the unsuccessful memory result separately from implementation validation and native feasibility. Document Claude Code through LiteLLM with an OpenAI key, including its incomplete paired result and verified accounting limits.

- Use captured task intent to disambiguate subordinate validation in keyword execution groups. Rule version 3 preserves score and evidence gates, retains mixed requests, and rechecks acknowledged stores without replaying raw telemetry. Frozen cohort membership is retained while affected measurements revalidate.

- Advance the backend API to 9 for typed task-status learning-receipt references; browser and CLI clients share the updated contract. Receipt freshness checks never promote completion claims to independent acceptance or authorize instruction use.

- Treat retrieved memory as untrusted data with no instruction authority across context and inspection. Emit bounded JSON symbol locations, verify current definitions and captured lineage, reject unsafe paths and symlink races, and prevent attributes from overriding provenance. Source validation checks freshness only.

- Consult Reflect context when local evidence, a selected workflow or explicit task tracking is needed. Callers may continue without context/completion calls when no workflow applies; every started task still requires completion. Native evaluation prompts follow the same policy while retaining missing delivery/completion evidence and all observed overhead.

- Require caller selection of an exact reviewed, deployed skill version before returning task instructions. Word matches retrieve unassessed candidates; draft steps are withheld. CLI `ask --skill-version`, API and MCP share selection and scope guards, and task starts no longer refresh or load the full skill evidence graph. Advance the backend API to 6 so clients cannot reuse automatic-selection backends.

- Remove unsupported confidence claims from memory, pricing, specs and agent support. Memory shows source-check state; explicitly supplied scores remain nullable `reported_confidence` with a `reported_uncalibrated` basis, preserving real zeroes. Evidence, skill, workspace and execution weights use `rule_score` without changing their ranking policies. Schema 71 retains legacy memory values and raw evidence.

- Label automatic task groups and workflow matching as keyword heuristics, with rule versions and matched terms. Rule weights are exposed as `rule_score`; Impact comparisons show observed sample counts and a 10% decision policy instead of synthetic confidence percentages. Saved reviews and frozen comparison membership survive the upgrade.

- Open captured sessions on Conversation; session assessments and outcome feedback remain available in Summary.
- Withdraw the keyword-based mission prototype and its stored predictions through a one-way migration.

- Backend API names request, aggregate and unclassified usage observations separately from model activity records. Model-mix counts are labelled usage observations.
- Session quality evidence shares one versioned rule calculation, with coverage and unavailable scores kept explicit.
- Remove obsolete comparison styling, an unused delta formatter, and the redundant agent-summary join after consolidating comparison metrics.

- The Skills table puts pending suggestions first, opens their review directly, and supports filtering by suggestion or installation, searching, and sorting.

- Dashboard tabs load their workflow, impact, skill, and finding data on demand. Switching tabs reuses data from the current publication.

- Keep the Reflect icon in dashboard navigation and use the wordmark in the header.
- Show saved Claude Code, Codex, Copilot CLI, Cursor, historical Gemini CLI, and OpenCode chat labels in the local dashboard when their session IDs match.

- Use four Explore navigation rows and one scope toolbar with session selection and collapsible filters.
- Open the local dashboard directly at the server address. A report query parameter is optional for the live interface.
- Reorganize the dashboard around concise evidence tables and full-width session details. Evidence drawers keep the current table in view, and dashboard links restore their selected view and record.
- CLI durable operations now wait for completion by default; `--no-wait` returns the queued job ID for asynchronous use. `reflect jobs` continues to inspect and wait on jobs.
- Route product CLI and MCP operations through the shared local FastAPI backend. Reads lease completed evidence during refresh; workflow reviews commit independently. Long operations use durable jobs and `reflect jobs` inspects progress.

### Fixed

- Keep ticket lookups off the History writer lock, batch earlier replies and index recent review receipts in History schema 7. Concurrent hook lookups can proceed while the dashboard reads review evidence.
- Require a fresh decision pilot preview when the supporting procedure evidence changes. Preserve existing analysis charges and completed reviews.

- Keep overlapping work out of decision pilots, verify procedure support before a paid start, explain exclusions and close empty pilots without a questionnaire.

- Isolate invalid decision proposals so unrelated checks survive. Withhold findings with ambiguous counterexamples and withdraw stale evidence after a source or consent change.
- Keep returned usage on failed Intent runs and prevent another reservation of the same packet after a crash or cache loss.

- Keep the Review procedure unambiguous when included in a review prompt, so slash-separated checklist wording cannot suppress its repository offer.

- Preserve the repository target from review hooks through MCP as a separate validated field, so shortened task questions retain cited review guidance. Review context calls require both `background_agent` and `background_target`.

- Align the token-usage skill's harness display name with `reflect-usage`, matching the other bundled skill names.

- Default agent-facing History search to explicitly labelled any-word lexical retrieval, while preserving all-word, phrase and substring search. Sentence-length queries no longer require every word to occur in one historical message; workspace consent and source citations remain enforced.
- Return matching windows and the latest conversational message in one bounded History packet. Keep retrieval mode and word matching separate; latest text remains untrusted evidence rather than an accepted-decision label.

- Include the bundled History reference in guided Codex evaluation workspaces before protecting inputs, and require the configured MCP server. Validate the frozen reference before either arm can start paid work. Advertise the same retrieval procedure in the main reference and MCP instructions. Keep source-message retrieval evidence separate from search hits and reported application.

- Read exact Codex response usage after an interrupted generation instead of billing stale previous-response counters. Preserve provider response identities, repair retained recordings once, and keep legacy-only projections and other agent checkpoints intact.

- Prefer exact structured task receipts when linking reported outcomes to observed execution units. Revisit previously unlinked reports without replaying ingestion.

- Preserve unchanged events during the Codex file-change decoder upgrade. Report completed files across native providers and processed event counts during long normalization runs. Skip redundant step tracking when a phase already requires the full session.

- Link confirmed Delivery operations to their recorded repository or exact provider URL across primary session projects. Keep executions with other confirmed delivery targets shared instead of allocating their full usage in multiple repository reports.

- Resolve short and full commit receipts from their recorded command directory, normalize checkout subfolders and retain previously resolved identities when a checkout disappears. Saved-project repair also corrects affected retained commit receipts.

- Queue saved project assignments for automatic, bounded repair from retained canonical evidence during refresh. Schema 75 commits repair progress with each batch, preserves source checkpoints and resumes interrupted work without replaying native archives.

- Keep Explore tables, measurements and session details usable when the external chart library is unavailable; chart panels show an explicit fallback.

- Keep a refreshed session with its first recorded workspace instead of later directory changes, bind repository metadata to that project and clear stale repository links during scoped corrections. Validate Git roots before repository grouping or workflow targeting; invalid or unreadable metadata preserves recorded folder scope.

- Include cache-read and cache-write input in Delivery's allocated and shared token totals, preserving stored cost estimates and single allocation per execution. Resync older saved Delivery reports to recalculate their totals.

- Preserve structured Codex `FileChange` observations for completed edits, additions, deletions and moves. Reuse them for source-checked Python locations without parsing shell text or counting extra tool/model calls; failed and malformed changes cannot seed memory.
- Publish scoped evaluation refreshes using the same canonical material revision as the backend, so unchanged recordings can expose repaired decoder and derived facts. Bulk memory validation avoids rewriting unchanged state, preserving quiet publications and read-time freshness checks.

- Retain snapshot predecessors by explicit publication lineage instead of filesystem timestamps. Metadata-preserving macOS clones no longer keep an older released generation or discard the immediate predecessor. Older manifests upgrade atomically without rewriting evidence; ambiguous old predecessors remain until the next publication.

- Let slow History scans finish across polling intervals and prevent published metadata from requeuing unchanged native sessions.
- Narrow idle-time checks with existing timestamp indexes while retaining cross-session work, missing timestamps and full checks for large scopes.

- Keep unchanged History lists stable during polling, distinguish disabled search from empty results, and expose word, phrase and substring matching in Sessions. When the launch directory has no sessions, an unscoped Sessions view can open the sole content-enabled workspace.

- Reclaim interrupted snapshot builds and released older generations on unchanged publications while preserving the current and previous snapshots and active leases.

- Preserve interleaved text and tools in Claude Code and Cursor conversations. Keep missing tool IDs unpaired, distinguish redacted IDs across batches, and tolerate malformed token counts. Existing opted-in Claude and Cursor History indexes rebuild once to restore source order.

- Recover History text from screenshot-heavy JSONL records up to 8 MiB. For the size change, recheck sources with earlier skips or unfinished oversized records and count oversized tails once across restarts.

- Index complete final JSONL records without a trailing newline and resume previously waiting tails without replaying completed sessions. Preserve keyboard navigation when reopening the Conversation tab.

- Bound Gemini scalar/object reads before materialization, preserve expiry across replay, reject stale workspace settings and verify coherent OpenCode native revisions. Only Gemini/OpenCode decoder checkpoints replay for these projection changes; canonical evidence remains separate.

- Expire untimed History content using a separate indexing clock, apply shorter retention immediately, retry failed sources automatically and bound redaction of adversarial text. Manual refresh now resumes a deferred analytics backend through its single canonical route.

- Keep History readers responsive during backfill with smaller publication batches, preserve clipping provenance, reject old message revisions after tool-consent revocation, and prioritize incremental active-session appends.

- Refresh inferred Impact metrics after canonical evidence corrections while reusing unchanged task interpretations. Preserve saved Delivery reports when queued jobs expire or project settings change.

- Exercise captured conversation ordering and sidebar replacement history in installed dashboard browser checks.

- Limit shared graph cleanup candidates to endpoints of changed sessions.
- Reserve a bounded session reader so dashboard aggregation cannot block conversation clicks.

- Keep Impact history stable when only candidate counts change and revalidate upgraded evidence on the original tasks.
- Distinguish telemetry-only sessions, report snapshot publication time and verify rotated segment identity before cleanup.

- Preserve tool evidence when a fallback prompt shares its timestamp with subsequent tool calls.

- Clear Explore filters when switching to Delivery and keep the cached load time stable while polling.

- Keep the Sessions sidebar stable during background refreshes and show the cached report timestamp once.

- Give Inbox and Workflows time to load large reports without repeatedly cancelling requests. Skip the global impact calculation in Inbox and avoid loading skill histories for workflow links.

- Open native session dialogue in pages of 100 messages. Fetch full activity and analysis on demand, and exclude generated Codex AGENTS.md instructions from user turns.

- Recheck overlapping executions without rebuilding unchanged sessions when a source needs full repair. After a successful skills sync, defer an overdue automatic refresh by one interval while keeping manual jobs available.

- Keep Sessions responsive during navigation, scrolling and search. Preserve the filtered list when switching conversations, retry busy reads, and keep background updates from moving the reader.

- Open linked sessions while the filtered dashboard loads, use indexed timestamps to check overlapping activity, and distinguish slow or failed requests from empty conversations.

- Avoid rereading merged tool calls during session-wide skill checks and skip shell parsing for commands that cannot read a skill file.

- Report progress while checking skill usage and look up execution ownership only for records that produce skill evidence. Avoid retaining every step ID during session-wide refreshes.

- Show session and step counts during execution evidence refresh. Skip unchanged step assignments and reuse indexed hook metadata when checking workspace edits.

- Upgrade saved review data before syncing skills so refresh can finish after the rename from `confidence` to `rule_score`.

- Allow the pending event index migration to run again when the index already exists.

- Normalize large telemetry backlogs in timestamp order without sorting the remaining events for every batch.

- Speed up Codex context replay and removal of events from native session files by looking up events by source file instead of scanning all normalized events.

- Reject unsafe caller-supplied authoring receipt IDs before file writes or budget reservation, preventing paths from escaping the private receipt directory.

- Require Cursor's explicit authenticated JSON status before offering its skill-authoring harness; a successful status command can still mean the CLI is signed out.

- Refuse conflicting evaluation ownership markers before creating a checkout, and claim new markers exclusively without following existing links or overwriting unrelated files.

- Keep measurement queries off retained payload blobs on older SQLite builds by indexing scalar text projections. Schema 73 rebuilds the compact step, tool and model-usage indexes and includes all current usage metadata fields; bytecode checks verify actual payload avoidance across SQLite versions.

- Use the shared API version in installed browser tests, retain the pinned history required by pilot tests in CI, and isolate the pipx smoke installation in private job directories.

- Use an explicit automatic release choice and pass manual release inputs as quoted environment data rather than interpolating them into shell commands.

- Wrap memory source labels in narrow desktop columns and keep summary freshness with summary metadata on mobile, so standard Linux fonts do not widen the page or push the conversation below navigation. Installed browser regressions cover system and Linux fonts.

- Compare canonical expected paths in the bundled security acceptance check, so macOS temporary-directory aliases do not reject correct repairs. New scenario hashes retain the changed criteria; saved evaluations keep their frozen originals.

- Preserve known process failures when group cleanup is denied, stop and reap the owned child, and retain cleanup diagnostics. A cleanup failure prevents successful completion and complete native-usage pricing; launching and cleanup errors are distinguished.

- Reject stale or unknown canonical publications in standalone context preflight as well as paired runs. Share the freshness check across CLI/API and the runner, clear unavailable references, and count revision inspection time.

- Preserve errors on native Codex terminal events instead of reporting rejected provider requests as successful sessions. Refresh unchanged retained Codex sources once to repair their canonical status without replaying unrelated adapters.

- Recognize canonical structured native tool arguments when indexing repository symbol locations. A present but unusable canonical payload cannot fall back to a conflicting legacy path; shell text still does not seed file memory.

- Initialize discovery receipt storage before reserving an invocation, so a fresh evaluation index cannot consume a start before failing on missing tables.

- Preserve more literal discovery evidence within the prompt budget by removing duplicated complete-window summaries and the largest middle excerpts before smaller observations. Keep boundary context, unique commands, partial-history summaries and omission flags.

- Focus discovery authoring on the captured mechanism and target, reuse current context, and separate concise runtime instructions from historical evidence and review details.

- Share the explicit discovery prompt budget across sessions before dropping source sessions; preserve opening and latest observations and mark omitted context.

- Preserve bounded prompt context, tool inputs/results and observed exit codes in explicit skill discovery. Retain truncation and omission markers, and keep unobserved results unknown.

- Reuse complete, current file contents in evaluation guidance instead of requesting duplicate reads; retain retrieval for missing, truncated or externally changed content.

- Show durable controlled-evaluation preflight failures and allow explicit correction/retry before any attempt starts. Export observed delivery/completion coverage and recognize matching full-skill retrieval without treating it as adherence.

- Keep missing conversation times unavailable and use event sequence for partially timed transcripts. Preserve captured zero durations, distinguish file reads and failed attempts from confirmed changes, and use the same versioned Cursor token estimate in every view.
- Recognize supported npm, pnpm, yarn, Bun, .NET, Maven and Vitest verification commands while still requiring their own captured terminal results.

- Recognize native skill reads through literal `sed -n` print ranges, reconcile dispatch/result references once, and deduplicate graph mentions. Preserve named invocations with unknown installation/version identity, and repair retained skill evidence during upgrade without changing task reports or token accounting.

- Keep missing quality and timing unavailable, retain paired result times through late invocation events, and separate artifact creation from observed context delivery.
- Exclude unresolved child lineage and mixed observed models from automatic comparisons; bound large history scopes without SQLite parameter-limit failures.
- Retain event-level context deliveries, including late native instructions, and distinguish observed replies from offers and failed reads. Record declared-source coverage and migrate coalesced history without inventing missing timing.

- Restore direct pytest collection of repository test helpers and scripts, explicitly share the backend fixture for registry parity tests, and remove an obsolete landing-page keyword gate from CI.

- Guidance efficiency counts each observed request once, ignores model-only conversation records, and excludes inferred model identities from exact-model cohorts.

- Enable SQLite URI handling on writable connections so refresh and dashboard publication can reopen migrated user-state databases on Python builds without default URI support.

- Show the saved session name in Sessions and CLI usage. Codex child sessions use their assigned task names, and unnamed sessions keep their IDs as secondary details.

- Scoped Explore usage reads now look up activity for the selected session without scanning every session’s tool calls.
- Recover child commands and exit codes from retained tool calls that pass literal shell scripts in JavaScript template strings.

- Codex reads retained Zstandard rollouts after archiving, keeping the same session, tool and usage identities.
- Reconcile Codex usage per request across native rollouts, response logs and hooks, including retained sessions with partial telemetry coverage.
- Preserve Copilot’s reported AI units separately from partial USD estimates.
- Codex cost estimates use observed service tiers, and Copilot usage keeps per-model uncached input, cache reads and cache writes separate.

- Workflow analysis collects repeated tool failures in two cohort queries, eliminating repeated history reads for each matching tool and repository. Refresh progress now names the operation or rule being evaluated.

- Repair earlier version 62 databases that stopped refreshing sessions because their wrapped tool-call table was missing the native call ID column.
- Keep the local dashboard page paired with its running backend. Skill discovery lists agents when the form opens and keeps the selected agent when a project folder is entered.
- Include installed agent CLI directories when configuring the macOS report service so skill discovery can find the same agents as the terminal.
- Reuse the existing backend lock and token for CLI reads with read-only state access, and identify timed-out requests in terminal errors.
- Include the provider's saved session name in single-session usage JSON when available.
- Skip unrelated session boundary reads when captured activity already accounts for the time between turns.
- Open Skills and other improvement tabs while the main session report is loading.
- The Workflows page now reuses the candidate groups it already loaded. Large registries could time out and leave All states empty.

- Count successful Git commit receipts with abbreviated SHAs when the captured local checkout resolves the abbreviation to one commit. Existing receipts are checked on upgrade.
- Recover PR and MR creation receipts when a captured broker call returns the artifact identity through its owning execution cell.
- Match background PR and MR creation commands to their captured terminal poll and artifact URL in the same session.

- Sessions shows resumed conversations by last observed activity and groups standalone Codex tool transport traces in an expandable table. Codex workers use their saved role and nickname when a chat name is missing.

- Recover Codex request usage and estimates from OTLP logs when a session’s earlier trace records carry no usage.

- Recognize the current OpenTelemetry cache-write token attribute when normalizing input usage for pricing.

- Keep Explore Graph widgets in place while data loads, with visible refresh status and widget retry controls.
- Keep the selected project when retrying a workflow preview.
- Open linked drafts or create workflows directly from Inbox finding details, including when the Workflows list is still loading.
- Recognize Git and delivery commands inside common wrappers and shell chains. Keep compound results unresolved when they cannot be attributed to an individual command.
- Show skill loads, read attempts, reported uses, and subagent launches in the Explore tool scope.
- Keep Explore widgets steady while revalidating retained reports, and preserve open Git examples across data updates.
- Restore captured prompt previews in the Sessions list and search by saved titles or captured prompts. Group linked child sessions under expandable parent rows and label Codex auto-reviews.
- Explain missing session costs by distinguishing uncaptured tokens, usage outside the selected dates, and unresolved pricing for Codex auto-reviews.
- Link Codex subagent and auto-review sessions to their recorded parent threads, including retained sessions and parents imported later.
- Keep parent rows with their matching child sessions when the Sessions page would otherwise split them.
- Run asynchronous skill discovery and loop builds from the invoking project directory so Codex CLI trust checks use the user's repository instead of the backend server's working directory.
- Retain accepted task receipts until their completed evidence generation is published, and journal workflow file changes for crash recovery.

- Workflow recommendations show at most five eligible procedures with expandable decisions and evidence. A clear Enable workflow panel puts project selection and exact file changes before explicit enablement; changed projects or drafts require a fresh preview.

- Workflows and Impact use compact analytical tables with expandable evidence, linked rows, preserved filters, explicit cohort dates, and retired suggestions in History. Observed changes and evidence gaps replace prominent heuristic confidence claims.

- The landing page leads with a worked example, clear installation compatibility and first-use steps. Reports share restrained semantic colors; the public sample adds guided examples and installation/GitHub links without exposing local sessions.
- Dashboard navigation gives each view its own space and scope: session filters stay with Sessions and Usage, while stored workflows, skills and comparison cohorts are identified separately. Session titles fall back to captured model or harness metadata and a short ID.
- Finding priority, heuristic scores and workflow hypotheses are labeled separately from measured outcomes. Blocked comparisons explain the evidence gap and next action, with candidate accounting available on demand.
- Automatic procedure candidates require passing-check evidence across three independent sessions; check results remain distinct from task acceptance and measured impact. Extraction may return no candidates and validates candidate-specific source references before staging drafts.
- Compact graph storage removes redundant per-step topology and projects ordinary tool calls on demand. Appends reuse source contributions; ambiguous corrections retain a conservative repair path.
- Refresh journals changed canonical steps, repairs complete affected native turns and overlapping verification, and reuses per-session tool contributions for aggregate updates.

- Automatic analysis and the dashboard default to a configurable seven-day window, retaining all captured history and all-time accounting. Explicit session and all-history refreshes remain available.
- Simplified CLI service contexts, removed duplicate MCP migration checks and an unreachable cost-repair fallback, and clarified the shared writer lock's scope.

- Add compact graph ranking indexes so cold graph reads fetch evidence payloads only after node and edge limits, preserving selection and ordering.

- Load Explore Usage directly from its displayed SQL views and rank recent graph call IDs before fetching details, preserving exact evidence while avoiding unused overview work and full payload sorts.

- Preserve scoped usage refresh, workflow type filters and imported workflow provenance through the shared API. Cold skill discovery queues its scoped preparation dependency; repeat submissions do not create extra work.
- Keep feedback durable during refresh and project outcomes before publication. Preserve loop promotion identity and skill detail rendering after backend refreshes.
- Keep retention previews read-only and back up the original schema before applying retention migrations. CLI/MCP regression tests now exercise published snapshots and durable jobs through isolated HTTP transports.

- Unknown workflow measurement metrics remain unavailable instead of incorrectly falling back to tool-failure counts. Finding-linked workflows cannot be enabled in an unrelated repository against the original baseline.

- Automatic report refresh waits a full configured interval after completion or failure, preventing long refreshes from being followed immediately by another scheduled run.

- Skill discovery stops before invoking an extraction agent when an existing snapshot is incomplete, instead of presenting partial-evidence results as no reusable candidates.

- Skill discovery builds scoped SQL and graph evidence without temporary-table writes, so prepared read-only snapshots no longer fail with a readonly-database error.

- Skill-usage refresh uses the step index, streams captured payloads, and skips decoding unrelated command results. Historical Git repair no longer queues raw-event replay.
- Explore shows automatic loading while preparation is busy. Skill reads and Git operations inside literal tool wrappers retain individual result evidence; captured local skills are discovered without a global scan.
- Repeated identified change reviews produce a concrete review workflow, separating observed procedure steps from proposed safeguards and unmeasured benefits.


- Preserve explicit MCP namespaces in Codex native calls and conversation detail; the decoder upgrade reprojects retained native sources so captured MCP calls are correctly classified.

- Explore graph refreshes dispose old simulations and listeners, replace SVG layers, and preserve graph containers through empty results.
- Usage distinguishes retained lifetime token estimates from captured event usage and explains undated totals excluded by time filters and unavailable model pricing.

- Workflow suggestions expose Dismiss directly in the table and Restore in History, including during analysis refresh. Dismissal persists across grouped evidence variants; successful actions invalidate stale inventory reads and never remove active installations.

- Context impact distinguishes missing usage from explicitly recorded zero tokens and withdraws historical token comparisons whose coverage was never validated, retaining their original evidence for audit.

- Show newly recorded impact comparisons during refresh instead of hiding them behind an older cached result; retain the pending-validation label.

- Keep historical event-category migration batches on the row-ID scan, avoiding repeated index scans and sorts on large local stores.

- Reassess frozen impact cohorts after the execution-assessment upgrade while preserving original measurements and task membership; changed evidence still requires validation.
- Classify tasks from captured user prompts and recover missing repository identity from unambiguous file-path evidence inside a verified repository. Reprocess retained context once without relaxing eligibility thresholds.
- Memory searches preserve caller-owned read transactions and fall back to canonical records when the search index is empty, keeping guidance available during concurrent refreshes.
- OTLP span identity survives file rotation, and Codex dispatch calls reconcile by session-scoped call ID without replacing richer result names or durations.
- Static report inventories and evidence drill-downs use a versioned, read-only sample source. Sample dates stay fixed, unavailable evidence is explicit, and local report navigation never loads public conversion analytics.
- Dashboard tab styling follows the accessible selected state; closing a review with Escape clears its deep link, and a collapsed desktop session rail can reopen on mobile.
- Subagent reports use recorded launches and lifecycle evidence across harnesses, preserve role and child identity, and exclude prompt mentions from launch counts. Recorded stops no longer imply verified task success.
- Tool reports recover captured tool names across attribute formats and exclude internal timing spans from invocation counts, with a one-time repair of retained evidence.
- Command templates share extraction and grouping across reports, retaining compound actions and using captured command arguments instead of stale decision metadata or truncated text. Normalization stores the template projection so dashboard reads avoid reparsing historical commands; reports show command-text coverage.

- Preserve captured agent lifecycle usage and reconcile repeated request observations; cumulative usage with unknown intervals stays in lifetime totals without being assigned to an arbitrary day. Running tool envelopes remain incomplete until a terminal result.
- Verification recovery matches both workspace and check scope, and edits overlapping or following a check invalidate its result. Pending evidence cannot support a new skill draft; renamed installed skills retain identity and resolve by their new slug.
- Canonical refresh saves Git activity before acknowledging changed sessions; memory and context appends use the existing complete graph repair. A one-time migration repairs retained projections and reassesses affected evidence.
- Cold Skills, Workflows, Impact and Inbox links initialize independently while the main snapshot prepares; first publication restores missing session navigation without losing URL selections.
- Skill graphs honor All time, occurrence lists label captured references rather than distinct sessions, and Impact drill-downs explain excluded candidates. Session insights precede a collapsed assessment audit; Usage dates follow the dashboard’s local time.

- Skill identities distinguish independent installation sources and generated workflow contracts. Ambiguous name lookups require an exact ID; migration preserves historical evidence, and installation replay uses captured applied hashes instead of assigning the latest version.
- Procedure contracts enforce the same operation and artifact signature during discovery, comparison, and outcome assessment; different exact test selectors cannot satisfy one another's contract.
- Workflow and Impact panels load independently and preserve read-only evidence during refresh, including cold visits and links outside the current workflow page. Dialog retries retain selection and reject late responses.
- Skill occurrences preserve observed, reported and inferred attribution separately. Boundary changes relink usage; unavailable historical versions remain unknown. Dashboard launch/use counts no longer treat prompt mentions as observed actions.
- Tool measurements use a covering projection for terminal results, avoiding repeated decoding of large tool payloads.

- Dashboard refresh publishes usage once, then attaches completed analysis to that same captured scope. Revision checks fall back to a full read after interrupted, replaced, or external publications instead of mixing generations.
- Routine refresh reassesses unchanged workflow contracts only for changed execution evidence and its dependencies. Scoped measurements decode selected and potentially overlapping turn boundaries while preserving cross-session idle calculations.
- The findings MCP tool exposes retained observations during refresh with explicit pending coverage, while withholding readiness for before/after comparison.
- Skills receive newly generated Impact measurements in the same refresh instead of waiting for the next cycle. Recorded Impact lists and drill-downs remain readable during refresh across the dashboard, CLI and MCP, including a first visit after an upgrade.
- Impact reuses recorded hook stops to establish execution boundaries independently of agent completion reports, with chronological checks and a targeted, durable historical reassessment. Usage remains unchanged and success still requires independent evidence.
- Impact distinguishes baseline candidates, eligible samples, missing metric evidence and actual guidance exposure. Insufficient historical baselines can grow as evidence is recovered, valid baselines remain frozen, and policy revisions retain earlier comparison ledgers.
- Removed Google Analytics from dashboard artifacts so local report URLs and filters are not sent to the tracking service.
- Dashboard navigation stops queued detail, status and Explore reads from starting on a departing page; back/forward restoration resumes the existing polling lifecycle.
- Workflow, Skill and Impact drill-downs expose stored evidence even on their first visit during refresh, distinguish recorded results from current validation, and retain read-only inspection when a fresh workflow preview is unavailable.
- Sessions preserves SQL-selected matches instead of filtering them again using truncated cards; recent activity in long-lived sessions remains visible, empty results retain working controls, and Clear filters restores the seven-day default.
- Explore Tools reads published usage independently of workflow analysis. Graph and Context & system expose available stored data with pending-analysis notices, consistent scoped reads, and retries instead of blocking on the full refresh.
- Sessions preserves its lazy-tab request while analysis is pending, avoiding unrelated Usage tab scans during filtering. Tools combines file, skill and subagent extraction into one JSON pass; Graph filters hidden step nodes before ranking and reads full attributes only for displayed nodes.
- Initial Explore loading keeps its URL scope stable; the Sessions default range is preserved when selecting a session without invalidating an in-flight Explore request.
- Expensive dashboard reads use a bounded pool of read-only worker processes, allowing interactive queries to execute independently of background refresh. Queue limits, cancellation, snapshot errors and server shutdown retain their existing data-safety boundaries.
- Tools, Graph and filtered Sessions reuse exact-scope results for the current publication and share one background read when a result is missing. Requests return retained data or a retry state promptly; recorded Graph evidence stays distinct from completed publications, and retries no longer fail because unrelated analysis is unavailable.
- Core Usage publication runs in the background alongside graph and workflow derivation, while dependent database writes remain ordered and final publication waits for all work.
- Dashboard views retain the last published data for previously loaded filter scopes during refresh and across restarts, with original freshness notices and in-place recovery. Older responses cannot replace newer cached data; historical evidence cannot enable workflow edits or approval.
- Historical repository peers remain comparison context instead of becoming evidence-rebuild work. Actual corrections and overlap dependencies still refresh; deferred historical evidence stays explicitly unknown.
- Execution assessments filter irrelevant historical edits using existing time and tool indexes before reading JSON, preserving chronological verification and overlapping edit evidence.
- Skills remain browsable during refresh: current packages, versions, and installations load independently of analysis. Previously published usage, evidence, and impact remain visible as historical; unseen analysis stays pending. Skill detail failures offer retry.
- Inbox loads findings independently from other sections, retains previously loaded findings with an updating notice, and retries unavailable data without requiring a page reload. Usage-only publication no longer clears the open Inbox.
- Removed an orphaned graph histogram widget and its empty payload placeholders, fixing a JavaScript error when opening Graph.
- Comparison tables adapt to the available dashboard width, and headline values scale within their cards. Cursor MCP smoke tests validate the final assistant message rather than combining it with earlier progress text.
- Completed refreshes notify the initialized dashboard to update findings, avoiding a false “Status unavailable” error when preserving an open session.
- Explore hides previous-scope charts and tables while the selected view is loading or pending, including grid containers whose display styles otherwise overrode the hidden state.
- Refresh persists pending work per phase and session, resumes after interruption, and batches large scopes without converting 401 changed sessions into a full-history rebuild. Late historical corrections remain eligible for analysis.
- Core usage publishes before graph and workflow analysis, with explicit freshness and publication progress. Completed dashboard caches survive restart; repeated projections share canonical measurements.
- Selected-session Explore Usage reads the published core usage snapshot while derived analysis is still preparing.
- Explore Tools skips unused cross-session turn and idle calculations while preserving its complete scoped response; Usage retains those measurements.
- CLI, MCP and dashboard usage share analysis readiness and coverage, retaining observed usage while withholding insights that await current or historical analysis.
- Improvement summaries expose scoped pending analysis across CLI, MCP and dashboard findings, retaining historical findings without labeling them safe for before/after comparison.
- Windowed usage totals and dashboard capture-source counts read compact covering indexes without fetching large raw telemetry payloads; migration preserves existing usage facts and totals.
- Window-scoped detectors preserve findings outside their evaluated scope, and unchanged analysis cohorts skip expensive detection.
- Comparisons withhold success and impact claims while canonical, pricing or assessment work is pending, retaining observed usage and the original comparison ledger.
- Normalization commits raw batches safely, then performs session-wide maintenance once per affected scope instead of repeating it after every batch.
- Canonical refresh checks indexed transcript-estimate records instead of scanning every historical step, and repricing preserves unchanged costs and JSON rows. Model fallback reads are limited to sessions that need them; progress identifies usage attribution, context, transcript estimates and pricing work with separate timings.
- Model-alias discovery groups model names before counting them, keeping large raw event payloads out of its temporary sort while preserving full and scoped inventories.
- Full recovery preserves unchanged execution-step links and reconciles moved or removed ownership before assessment. Graph staging uses a bounded temporary cache when the connection has no explicit cache setting, restoring it after success or failure.
- Session drill-downs keep captured conversation, timeline and tools available during refresh, with unpublished analysis explicitly pending. Linked sessions outside the navigation cache can open, and publication updates selected detail without resetting its subtab or reading position. Unknown tool outcomes remain unknown.
- Refresh reuses execution evidence for unchanged sessions, while late edits, moved or retracted evidence, and independently reported task updates invalidate affected sessions. Report input checkpoints advance only after successful derivation; workflow approval and finding validation remain global. Refresh results include phase timings.
- Graph refresh batches derived changes and preserves unchanged rows instead of deleting and rewriting them. Retractions, parent changes and cross-session memory references remain consistent with full rebuilds; failed updates roll back atomically.
- Routine normalization checkpoints legacy provenance repair and checks new candidates through the existing index, avoiding repeated full-history JSON scans while preserving unknown context origins.
- Explore views load and retry within their panels during telemetry refresh. Usage redraws from the authoritative scoped response; scope changes and late responses cannot reuse another session's charts or totals.
- Selecting a session opens Sessions without reloading the whole report. Session links can reuse completed cards during refresh; unavailable details show a retry state, and late responses cannot replace a newer selection. Unavailable workflow evidence is no longer displayed as zero findings or impact checks.
- Initial dashboard preparation runs through the existing background coordinator, showing live progress and retrying unready data without exposing partial measurements. Cache publication runs once at a time; browser requests keep showing progress while the first completed report is built.
- Command evidence parsing rejects irrelevant scripts early and leaves oversized commands unclassified, avoiding pathological refresh times without truncating evidence into misleading Git or verification claims.
- Dashboard loading completes visibly in Safari and timed-out report requests recover to an actionable error. Dashboard and gateway startup do not auto-create FastAPI exporters from inherited agent OTLP configuration.
- Native Codex, Claude and Cursor records retain actual turn boundaries, usage identity and timestamp provenance; repeated capture can enrich tool results without duplicating usage.
- Appended native sessions preserve unchanged normalized evidence; refresh replays only changed events and affected tool pairs, while decoder upgrades retain full backfill.
- Dashboard filtering selects the full SQL population before pagination. Pricing uses request identity and actual token-bucket rates instead of identical-token deduplication or proportional allocation.
- Codex sessions, filters, and usage now share one agent identity across CLI, app, and execution services. Session details retain capture-source names; sessionless runtime and hook evidence no longer create synthetic conversations, and retained unattributed evidence is preserved during migration.
- Memory sync and mutations, workflow/skill changes, feedback, and MCP/dashboard workflow writes now share the refresh lock for their complete database lifetime; read-only inspection remains independent of writer coordination.
- Skill registry sync waits for concurrent refresh and maintenance operations before opening the store, preventing SQLite lock failures; external writer timeouts report an actionable error and failed initialization closes its connection.
- Graph-derived memories are scoped before ranking and retain repository/workspace identity through promotion and retrieval. Candidates focus on folders, skills, and task contracts; legacy candidates are invalidated and ambiguous promoted memories are held for review.
- Task starts, completions, and workflow milestones are durably accepted during SQLite contention and replayed idempotently; task status and database health expose pending projection separately from session linkage. MCP guidance explicitly requests the caller's runtime identity.
- Task tracking accepts explicit runtime identity and recovers exact historical task links during refresh, exposing missing and conflicting identity without guessing.
- Frozen impact cohorts are revalidated before measurement and on reads; invalid comparisons retain their ledger and cannot claim improvement or savings. New comparison ledgers preserve per-task metric evidence.
- Structured tool errors consistently reach canonical call status and session totals; retained inconsistencies are repaired without replaying usage.

- Dashboard cache publication defers safely when another process starts a refresh, retaining the completed view and retrying on the next read instead of reporting a successful refresh as failed.
- Concurrent dashboard, CLI, usage, and database-maintenance operations now coordinate per database. Ingestion and normalization commit event batches without repeating global hash repair per batch; interrupted refreshes remain visibly incomplete and rebuild derived data on retry without replaying usage. No-change usage refreshes preserve completed reports. MCP guidance reads one consistent snapshot and remains available when task tracking is busy. SQLite writer waits are configurable with `REFLECT_SQLITE_BUSY_TIMEOUT_MS` (30 seconds by default).
- Memory retrieval now includes user-scoped records in project queries and inherits project instructions only within their directory scope, without automatically injecting optional roles. Retained and new telemetry use canonical source metadata, and memory exposures preserve synced instruction content.
- Tool-result normalization now recognizes explicit execution and MCP failure envelopes across providers, without treating quoted errors as failures; a one-way migration repairs retained tool and session outcomes.
- Context outlier findings include cache read and creation tokens; reasoning remains a diagnostic subset of output. The dashboard reports observed cache-read token share instead of labeling a reuse ratio as provider cache hit rate.
- Guidance comparisons exclude calls with unknown model identity, keep reasoning output separate from observed-token means, and apply the result limit after matching a single model and an unambiguous task archetype.
- Impact measurements of context outliers count cache read and cache creation tokens consistently without adding reasoning twice.

</details>

## 0.9.7 (2026-08-11)

### Changed

- Advance the native Codex decoder to 9. Refresh reparses available Codex sources once; other provider checkpoints, canonical schema 73, History schema 4 and API 15 remain unchanged.

- Quality scores now normalize only across dimensions backed by observed evidence, expose coverage explicitly, and withhold low-coverage scores instead of rewarding or penalizing missing telemetry as zero.
- Consolidated durable architecture, MCP execution, and review contracts in the public contribution guide; removed completed implementation notes; and rewrote the public telemetry schema around current normalization and capability ownership.
- Refresh-enabled browser servers now prepare telemetry immediately and every five minutes through one non-overlapping coordinator; manual refresh uses the same lifecycle and performs complete rotated-segment reconciliation.
- The typed agent capability registry now also owns active native-OTel surfaces. Historical Gemini remains ingestible but is excluded from setup and active telemetry status, with Antigravity named as the current Gemini-family target.
- Made `reflect.views` the explicit public SQL read-model boundary and moved report process/preparation ownership out of the CLI composition root.
- Removed the standalone Markdown renderer, its unreachable aggregate insight and in-memory graph presentation stacks, and dead root report flags; shell completion is now an explicit reviewed installation with exact target and managed-block preview, while public agent/platform metadata is bound to the capability registry and CI matrix.
- Deleted the orphaned terminal dashboard and its renderer-only tests, retained shared CLI preparation progress under `cli/`, and renamed native store, conversation, Cursor usage, and session-rule context modules for their actual responsibilities without compatibility aliases.
- Declared macOS and Linux as the supported operating systems, matching the tested CI matrix and POSIX raw-segment locking contract.
- Restored the Skills Registry as a first-class browser surface between Workflows and Impact, preserving the existing version, installation, exposure, and usage evidence while making durable procedures directly discoverable again.
- Made the remaining dashboard and CLI ownership boundaries concrete: session and Explore queries now have focused modules, improvement route data uses one adapter, memory/schema commands live under `cli/`, and shared snapshot/JSON helpers no longer have duplicate implementations.
- Deleted obsolete core re-exports, duplicate session-card shapers, dead helpers, and unused dashboard styles while preserving the existing dashboard and CLI behavior.
- Replaced deprecated Gemini CLI execution paths with Antigravity `agy` for skill extraction, MCP setup, and fresh-install agent validation; historical Gemini telemetry remains readable through its historical adapter without participating in current client setup.
- Canonicalized workflow identity around the normalized contract signature and exact revision hash, and projected review, deployment, installation, and measurement as separate lifecycle dimensions. Approved but uninstalled workflows are no longer executable guidance.
- Made database evolution one-way for the new workflow, execution-unit, MCP-call, and source-lifecycle models: migrations move durable data forward, while runtime dual reads, dual writes, retired routes, presentation aliases, and legacy fallback branches are removed.
- Split snapshot preparation, database command wiring, dashboard queries, dashboard server construction, and authored frontend modules into explicit owners. The generated packaged and documentation dashboards now come from one build and remain byte-identical.
- Consolidated the browser around Sessions, Inbox, Workflows, Skills, Impact, and Explore. Inbox owns findings and actionable loops, Workflows owns explicit intervention contracts, and durable skill versions remain a distinct registry surface.
- Centralized current-client support, aliases, setup paths, hooks, skill targets, MCP configuration, and headless-test capability in one typed registry used by setup, doctor, and validation.
- Replaced unbounded gateway cache files with bounded active OTLP JSONL segments and immutable closed segments; successfully normalized closed segments are deleted by default and can be retained explicitly with `--keep-processed-raw`.
- Made explicit snapshot refresh ingest unchanged-aware hook JSONL files before native session adapters, so fresh and repaired stores reconcile current agent events without replaying unchanged files.
- Made recovery impacts measure repeated unchanged calls rather than raw first failures, and withhold impact claims until signal coverage, agent/source comparability, and observed workflow adherence pass an explicit evidence-quality gate.
- Renamed the Context & System Specs presentation to Task Contracts and made that noun consistent across the current browser and documentation surfaces.
- Session retention now deletes only the selected sessions, refreshes their affected graph and usage-rollup keys, and relies on enforced SQLite constraints instead of rebuilding and globally validating the complete derived store.
- Made improvement discovery and impact measurement execution-aware: long-lived sessions are segmented into canonical execution units, mixed or low-confidence archetypes are excluded from procedure cohorts, and workflow contracts are evaluated symmetrically against the first five comparable post-installation executions.
- Reused the existing observation, workflow, skill, intervention, and measurement lifecycle for successful repeated procedures, suppressing duplicate proposals when an active installed skill already covers the same procedure signature.
- Standardized usage, improvement, skill-discovery, and foreground-report filtering on `--period day|week|month|all`, removing the deprecated individual period aliases.
- Kept direct SQLite guidance as an advanced debugging fallback while making scoped commands and bounded task-evidence ledgers the primary analysis path.
- Made the browser report SQLite-only, removed the legacy artifact, SQL-tab, and duplicate improvement/measurement APIs, and switched dashboard reads to query-only connections that never migrate during a request.
- Made `tool_calls` the canonical logical-invocation ledger: invocation/result phases sharing a provider call ID are merged, MCP aliases resolve to one name, and migration 25 reconciles retained duplicates before rollups and command-pattern analysis.
- Bounded `reflect_improvements` with summary-first responses, pagination, opt-in capped evidence, and explicit evidence cutoff, refresh, excluded-session, attribution, and before/after safety metadata.

### Added

- Added a public, reviewable curl installer that preserves the package owner on updates, prefers pipx, uv, then an isolated pip environment for fresh installs, and runs private local setup only after first installation.
- Added a fresh-wheel cross-agent blog handoff suite and a deterministic six-agent telemetry contract covering validated memory selection, task completion, logical MCP calls, token totals, and repeat-refresh idempotency.
- Added a direction-aware progress graph to every Impact card, plotting the baseline and each stored comparable-cohort check without extra dashboard queries.
- Added a typed OpenCode SQLite store reader shared by canonical ingestion and session-detail rendering, including prompts, responses, exact model/token/cache usage, tool results, workspace context, and parent-session lineage.
- Added privacy-safe Codex context discovery for user instructions and memory files, canonical per-session memory exposure evidence with dashboard counts, and automatic task-contract registration when `reflect_context` receives an explicit task file.
- Added read-only `reflect_impact` MCP inspection for persisted before/after measurements and their exact compared execution-unit cohorts.
- Added typed workflow contracts and the idempotent `reflect_record_milestone` MCP tool, with task-run, skill-version, execution-unit, target, provider, approval, write, and read-back fingerprint evidence; self-reports remain separate from corroborated adherence.
- Added contract-level procedure evidence and five-execution validation progress to workflow and Impact dashboard views.
- Added complete finding-to-task attribution, scoped finding statistics, actionable CLI drilldown, and `/api/findings/{observation_id}/evidence`.

### Fixed

- Usage and Explore show the selected session explicitly, with actions to change it or return to all matching sessions. Tools owns its event-category chart so switching views cannot reuse another session's counts.
- Recognized runtime timing and session/generation wrapper spans have distinct categories instead of `unknown`. A bounded migration relabels proven non-operation records without replaying usage or inventing historical tool calls; ambiguous records stay unclassified.
- Added canonical token provenance and stopped materializing lifecycle-only prompt/session events as LLM calls, while preserving conversation facts, usage-bearing lifecycle records, session token totals, and model-backed assistant responses.
- Moved refresh, storage-pressure, and failure notifications into a responsive header activity rail with five real preparation phases, richer status detail, and reduced-motion-safe animation so alerts no longer cover dashboard content.
- Stopped materializing Codex runtime-internal OTLP spans in SQLite after classification; bounded raw segments still checkpoint and rotate without growing canonical evidence.
- Added a combined 4 GiB raw trace/log admission guard that preserves existing evidence and rejects new telemetry at capacity, with HTTP/gRPC backpressure plus doctor, server, health API, and dashboard status.
- Source checkouts now use the `pyproject.toml` version as runtime truth and explain stale installed environment metadata instead of reporting the checkout as an older release.
- Moved shared skill and subagent evidence extraction out of dashboard presentation code, removing duplicate implementations and restoring the normalization-to-presentation dependency direction.
- Made `reflect doctor` distinguish pending, processed, and temporarily unclassified closed OTLP segments, report pending bytes and the last successful normalization, and recommend `reflect refresh` when capture is already configured.
- Made OpenCode SQLite ingestion persist a composite record cursor so changed stores load only new or updated sessions while decoder changes still trigger a complete replay.
- Made native Claude, Codex, Copilot, Cursor, OpenCode, and historical Gemini session discovery honor each agent's configured home and environment overrides.
- Restored Inbox as the evidence-attention surface without projecting workflow titles onto findings, and aligned session trace waterfalls from canonical span timestamps instead of placing every child span at zero.
- Made dashboard evidence trustworthy at first render: MCP calls now use one canonical logical-call ledger with merged server aliases and explicit outcome coverage, command patterns exclude orchestration wrappers, session and cohort token/tool totals share canonical semantics, context-only memory exposures stay out of work-session navigation, cost gaps identify missing tokens, models, or pricing, lazy Explore views distinguish loading from empty data, and workflow reviews separate linked provenance sessions from comparable task evidence before any unvalidated apply.
- Kept explicit OTLP trace inputs isolated from the global log segment, preventing live local traffic from contaminating fixture, import, or alternate-store analysis.
- Initialized empty JSON MCP configuration files during setup and limited the unsupported-agent warning to agents whose canonical capability is actually planned, so fresh Antigravity wiring no longer fails or mislabels supported clients.
- Made validated project instructions path-applicable context and let `reflect_context` return bounded current content only when the source remains in scope and its hash still matches, instead of losing reusable guidance beyond the 360-character privacy preview.
- Preserved provider tool-call identities across native adapters, reconciled invocation/result MCP rows by logical call ID, and attributed `reflect_context` memory exposure after the task's runtime session is ingested.
- Generated tool-specific names for failure-recovery workflows and added an editable workflow name with a deterministic unique-name suggestion when another active workflow owns the proposed target.
- Prevented Cursor transcript estimates from attaching to sessions owned by another agent, repaired retained cross-agent estimate provenance, let explicit native sources correct earlier agent attribution, made model token breakdowns deduplicate the same exact usage records used by canonical session totals, and labeled token-bearing zero-cost sessions as unpriced rather than implicitly free.
- Made `reflect doctor` distinguish hook registration from events actually delivered to Reflect, while exposing exporter health, pending batches, and hook-state writability.
- Lazy-loaded filtered Tools data when entering Explore, preserving agent and cohort filters so command patterns no longer remain empty after filtering from another dashboard view.
- Made session, daily, and per-tool rollups count canonical `tool_calls` rows instead of raw phase steps or provider IDs reused across sessions.
- Deferred full tool and graph calculation until their Explore views are requested, allowing snapshot-only dashboard servers to bind promptly on large stores instead of blocking startup on eager analysis.
- Kept Context & System project-wide when a session is selected, so specs, durable memory, privacy findings, and store records no longer render as empty session-owned data.
- Required Reflect case-study and ROI analysis to inspect existing impact measurements, distinguish outcome shifts from attributable intervention impact, and audit cohort comparability before reporting insufficient evidence.
- Refreshed long-lived browser dashboards when reopened or focused so newly completed native sessions appear without a manual ingest, while deferring automatic replay when an OTLP JSONL was replaced or truncated.
- Allowed richer native session telemetry to supply missing token usage when an existing OTLP-owned session has no tokens, while preserving source ownership when OTLP already contains usage; session cards now label unavailable cost instead of silently omitting it.
- Replaced misleading `0 signals` badges in Impact comparison details with each session's actual metric contribution, while contract-based task cohorts now expose observed signal counts, workflow roles, and adherence state.
- Retired pending workflow candidates when their detector is retired, and made the dashboard default/count represent reviewable workflows while preserving stale history behind the State filter.
- Omitted findings whose source evidence was pruned, preventing the findings API from validating evidence-less historical records.
- Added the missing SQLite child-key indexes used by session-retention cascades, and made execution-unit and task-archetype preparation session-scoped so recent workflow cohorts can refresh without rebuilding unrelated history.
- Repriced persisted sessions and rebuilt dependent usage rollups when pricing rates or model aliases change, so recent session costs no longer remain at zero after the pricing cache learns a model.
- Kept workflow findings, review targets, and source-execution ledgers bound to the exact proposed artifact instead of merging different procedures that share a skill slug.
- Added an explicit `--all-inactive-sessions` retention mode so operators can enforce a true age cutoff while the conservative invalid-timestamp policy remains the default.
- Derived dashboard session event counts from canonical steps so missing usage rollups cannot silently make active sessions appear to have zero events.
- Kept retention previews query-only, created apply backups before schema migration, rolled back pruning when derived rebuilds fail, rejected structurally incomplete usage rollups, and preserved the feedback lookup index.

## 0.9.5 (2026-08-02)

### Changed

- Bundled `opentelemetry-hooks` inside Reflect while preserving the public `otel-hook` command. `reflect setup` now uses the bundled runtime, and `reflect update --apply` removes a verified legacy standalone pipx environment, hands the command to Reflect, validates `otel-hook doctor --json`, and restores the prior package if the handoff fails.
- Raised the minimum supported Python version from 3.11 to 3.12 to match the bundled hook runtime.
- Made `reflect setup` register the OTLP gateway and report server for automatic startup after macOS user login by default, with `--no-autostart` as an explicit opt-out.
- Made `reflect improve` snapshot-first and current-project scoped by default, with explicit path, parent/child session, and bounded global time scopes shared by CLI and MCP guidance.
- Added reusable object-oriented snapshot inspection, preparation policy, and refresh strategy layers; `usage`, `improve`, `ask`, workflow/loop/skill reads, memory reads, and read-only MCP tools now use query-only SQLite connections and return actionable errors instead of implicitly migrating, ingesting, reconciling, or rebuilding.
- Added `reflect refresh` as the explicit complete snapshot rebuild and `reflect skills sync` as the explicit skill-file, workflow, usage, and measurement reconciliation point; plain skill listing and inspection no longer create revisions.
- Standardized new usage, improvement, and skill-discovery examples on `--period day|week|month|all`; the individual period flags remain deprecated compatibility aliases.
- Moved identical-input retry analysis exclusively to the stricter `reflect loops` ledger and retired historical duplicate retry observations without deleting their evidence.
- Kept direct SQLite guidance as an advanced skill fallback while making scoped commands and Source Sessions the primary analysis path.

### Added

- Added `reflect autostart enable|status|disable` and a swappable user-service manager, with macOS LaunchAgent support for restart-safe local services.
- Added complete observation-to-session attribution, scoped finding statistics, actionable CLI drilldown, and `/api/inbox/{observation_id}/sessions`.
- Added exact, transcript-estimated, and unavailable token provenance to `reflect usage`.
- Added trusted session activity timestamps, pruned-session tombstones, and a dry-run-first `reflect db prune-sessions` command with a default pre-apply backup plus opt-in apply and vacuum behavior.

### Fixed

- Preserved gateway and report-server PID ownership when launchd starts them directly, and suppressed automatic browser windows during login startup.
- Prevented `reflect_context` and improvement queries from selecting higher-impact findings from unrelated repositories on large multi-project stores.
- Preserved all producing-session links even when detailed observation evidence is capped at 20 rows.
- Corrected sticky epoch session starts when valid source timestamps arrive, preserved durable memory and evidence provenance during pruning, and blocked old source files from resurrecting tombstoned sessions.
- Kept retention previews query-only, created apply backups before schema migration, rolled back pruning when derived rebuilds fail, rejected structurally incomplete usage rollups, preserved the feedback lookup index, and retained deprecated `reflect skills --path` compatibility.
- Held the pruning write lock across backup, migration, and deletion, published backup files only after a complete copy, and scoped explicit-session usage readiness to that session instead of unrelated rollup gaps.
- Added reusable terminal refresh stages, percentage-aware SQLite backup feedback, usage and pruning progress, and a dashboard background-refresh status banner that reloads the completed snapshot.

### Dependencies

- Added `opentelemetry-hooks>=0.14,<0.15` as a required dependency so Reflect and its hook integration upgrade together.

## 0.9.3 (2026-07-28)

### Changed

- Repositioned the README and public landing page around evidence-backed AI improvement: ask through the coding agent for explanations and shareable internal requests, use the local UI for visual evidence and review, and measure whether approved workflows and skills improve later sessions. Added people-first search copy that balances personal reflection on token limits and failed sessions with organizational reflection on cost, reusable practices, capacity, and budget, presented through an accessible interactive agent window. Replaced CLI-like use-case labels with agent-native prompts and an invocation-style selector for Codex and slash-command agents.
- Renamed the `reflect improve` CLI table to `Observed Improvements` so it parallels `Observed Loops`.
- Made the landing-page release badge load GitHub's latest release at runtime with a version-neutral fallback, removing manual landing-page edits from version bumps.

### Fixed

- Populated the "Source Sessions" panel for inbox findings that have no proposed workflow yet, instead of showing "0 linked" / no session ledger. Added `repository.observation_session_ledger` and `/api/observations/{observation_id}/sessions` alongside the existing candidate-scoped ledger.
- Made the no-workflow session ledger reflect the whole grouped finding instead of only the representative observation. `list_inbox_findings` groups same rule/title observations from different scopes into one finding and counts sessions across all of them; `observation_session_ledger` now does the same via `service.resolve_finding_observation_ids`, so the Source Sessions panel no longer undercounts for multi-scope findings.
- Recognized ChatGPT's `Codex Desktop` OTLP service, re-ingested native logs with real conversation IDs, preserved low-level runtime traces as raw evidence, and excluded their synthetic sessions from analytics.
- Prevented local native transcripts from duplicating sessions already normalized from native OTLP telemetry.
- Scoped session-level `reflect usage --refresh` native imports to the explicit or active runtime session instead of scanning unrelated session history.
- Made `reflect server --db-path ...` serve bounded SQLite snapshots without importing unrelated local history; background telemetry ingestion now requires explicit `--refresh`.
- Made `reflect improve` report preparation stages immediately, keep JSON output clean, and support `--no-refresh` for reading the existing improvement ledger without reprocessing telemetry.
- Added append-safe OTLP JSONL checkpoints so growing trace and log files ingest only complete appended records, with safe full-scan fallback after truncation or rewrite.
- Decoupled graph and rollup refresh planning so bounded missing-session gaps are repaired incrementally instead of triggering an unnecessary full evidence-graph rebuild.

## 0.9.2 (2026-07-26)

### Added

- Added an MCP-first agent task lifecycle: `reflect_context` now records a privacy-safe guidance run, returns selected versioned skills and an explicit completion callback, while `reflect_complete` records validation and task outcomes for later evidence-backed measurement.
- Added a phased MCP agent-workflow plan covering agent-native inspection, conversational review and application, guidance coverage, and bounded self-improvement.
- Added typed `reflect_skills`, `reflect_patterns`, and `reflect_task_status` inspection tools, plus loop and task-run provenance and bounded source-session and measurement evidence in `reflect_explain`.
- Added approval-gated `reflect_review_change` and `reflect_apply_change` tools for interactive workflow approval, installation, revision, and rollback without requiring users to operate the CLI.
- Added an explicit MCP client capability matrix for every implemented agent, with six headless CLI validation surfaces and an honest editor-config-only classification for Windsurf.
- Expanded the opt-in, local-machine-only end-to-end suite to exercise the real Claude, Codex, Cursor, Gemini, GitHub Copilot, and OpenCode CLIs through the `reflect_context` and `reflect_complete` MCP lifecycle using isolated temporary state.
- Added paired local effectiveness trials that compare baseline and Reflect-guided agents against an opaque policy task, scoring final-answer correctness and verifying selected-skill provenance instead of trusting self-reported success.

### Changed

- Replaced vague MCP timing guidance with explicit task-start, material-scope-change, and post-validation completion rules so agents can use Reflect without requiring users to operate the CLI.
- Preserved multi-environment session resolution, added typed MCP task contracts, and made selected-skill execution, installation approval, and truncated-instruction retrieval explicit for agents.
- Added atomic, idempotent post-normalization reconciliation so completed MCP task runs link to sessions, outcomes, and selected-skill usage when telemetry arrives late.
- Reused the existing exact workflow preview, apply, rollback, and Skills v2 synchronization paths for conversational changes, with short-lived hashed tokens bound to the reviewed target and content.
- Expanded the packaged `reflect-usage` skill to explain where tokens went, distinguish measured attribution from workflow inference, and judge whether usage looks productive, mixed, inefficient, or indeterminate; renamed its Codex-facing label to Reflect Token Usage.

### Fixed

- Made every `reflect setup` run install or upgrade the pipx-managed `opentelemetry-hooks` package before rewiring agents, and removed the stale `0.11.0` fresh-install pin.
- Made `reflect setup` persist the local `reflect-mcp` server in each selected supported agent's user configuration, including Cursor's `.cursor/mcp.json`, while preserving existing servers.
- Made revised conversational workflow reviews transactional so failed previews preserve the previously approved candidate and registry state.
- Tightened local effectiveness scoring to validate exact route, verification, and rejection field assignments instead of accepting value presence alone.
- Updated the public landing-page release fallback to match the current package version.
- Retired rolled-back workflow skills when no active installation remains and verified already-restored rollback files before reporting idempotent success.
- Return a clean CLI error when an explicitly selected agent executable is not installed or disappears before execution instead of exposing a Python traceback.

## 0.9.1 (2026-07-23)

### Fixed

- Classified documented agent-native continuation signals from Cursor, Claude, Copilot, and Codex as buildable observed loops, prioritized newly actionable loops above acknowledged and promoted history, and added count-bearing Findings and Loops Inbox views with a clear evidence-to-workflow path.
- Made `reflect setup` install shell autocomplete by default in both interactive and automated runs, with an explicit `--no-shell-completion` opt-out and non-fatal unsupported-shell or permission handling.
- Distinguished an Impact card's result against its pre-activation baseline from its direction since the previous check, so improving-but-not-yet-recovered workflows show progress without implying success or an immediate rollback.
- Made workflow application accept existing writable non-Git project folders while rejecting home and filesystem roots, normalize nested Git paths to their repository root, replace the ambiguous Create badge and browser-native confirmation with a clear in-dialog action, surface target or API failures inline, and clarify the selected project, source-evidence relationship, file change, and single-project scope before approval.
- Replaced the outdated social preview artwork with the current reflect visual identity and ensured the Open Graph image ships with the packaged dashboard.
- Updated the public landing-page release fallback to the current package version.
- Added safe canvas padding to the shared logo mark so README and favicon renderers do not crop its edges.

### Changed

- Removed archived implementation-plan and migration-spec snapshots from the public documentation tree.

## 0.9.0 (2026-07-22)

### Added

- Added instant multi-word free-text search to the Skills registry across names, descriptions, lifecycle, provenance, source agents, availability, and installation targets, with URL-persisted filtering and visible result counts.
- Added first-class ingestion for `opentelemetry-hooks` fact contract v1, including privacy-safe conversation facts, stable hook event identity, provider/schema provenance, native trace links, and subagent parent relationships.
- Added queryable `conversation_facts` and `agent_events` ledgers plus session telemetry contract summaries and agent-ID-aware delegation graph edges.
- Replaced the private `reflect-mcp` JSON-lines dispatcher with a standards-compliant FastMCP stdio server exposing read-only context, improvement, provenance, and exact-usage tools; `reflect ask` now uses the same context service and returns scoped memory with explicit provenance.
- Added an optional OMEGA Memory provider using OMEGA's public local `SQLiteStore` API for health, semantic search, mirrored writes, inspection, deletion, and validation, with explicit generic-session routing and local SQLite fallback.
- Added exact current-session, selected-session, and uncapped global usage reporting through `reflect usage`, with token, cost, model, tool, MCP, subagent, duration, and failure breakdowns plus a globally distributed `$reflect-usage` helper skill.
- Added Click-native Bash, Zsh, and Fish autocomplete across the full command tree, including idempotent installation and privacy-safe local ID suggestions for observations, workflows, loops, sessions, skills, and memories.
- Added an adapter-neutral conversation reader with readable and full-activity modes, in-session search and result navigation, synchronized timeline jumps, failure navigation, turn labels, and prompt/response copy actions.
- Added a typed native-session conversation adapter registry for Claude, Codex, Copilot, Cursor, and Gemini, including common CLI-name aliases and a narrow extension contract for additional agent formats.
- Added an accessible bidirectional session conversation playhead with draggable event snapping, keyboard navigation, compact event context, focused conversation highlighting, and timeline updates while manually scrolling the thread.
- Added object-oriented Session Rules with typed definitions, normalized telemetry and summary contexts, a validated registry, a shared scorer, and a documented extension path for per-session quality dimensions.
- Added a public object-oriented `BaseImprovementRule`, typed observation builder, validated `RuleRegistry`, and documented custom-rule extension path.
- Added typed, rule-owned `WorkflowDefinition` proposals so custom and built-in rules explicitly opt into workflow creation while observation-only rules remain supported.
- Added the SQLite-backed Improvement Ledger with versioned rules, durable observations, redacted evidence links, session outcomes, workflow candidates and versions, interventions, measurements, feedback, bounded nudges, and signed team-bundle imports.
- Added all ten deterministic P0 detector families, including explicit correction and correct-no-change outcomes, enforced-boundary violations, successful recovery sequences, and repeated high-performing routines.
- Added the simplified `reflect improve`, `reflect ask`, `reflect loops`, `reflect skills`, first-class `reflect workflows`, and `reflect feedback` command contracts.
- Added Recovery, Verification, Exploration, and Proven Pattern workflow behavior types with CLI and browser filtering, while retaining Loop as compatibility metadata for imported historical candidates.
- Added exact workflow diff previews, audited candidate editing and rejection, idempotent hash-guarded application, safe rollback under `.agents/skills/`, automatic conservative before/after measurements, and aggregate-only signed team bundles.
- Added deterministic task archetypes, task-scoped measurement cohorts, workflow exposure/adherence states, and rendered-artifact integrity evaluations.
- Added browser APIs and controls for evidence drill-down, workflow review/edit/apply/reject/rollback, session outcome feedback, and regression review.
- Added a browser-visible detector registry plus source-session and post-activation workflow session ledgers.
- Added a disabled, metadata-only nudge filesystem contract with private permissions, hashed session routing, and atomic JSON writes for a future `opentelemetry-hooks` reader; current setup does not configure or poll it.
- Added canonical workspace identity, optional local Git repository resolution, historical session-context backfill, and parent/child session lineage for the Behavioral Memory Graph.
- Added a first-class `reflect loops [show|build]` behavior ledger for stalled retries and productive repeated routines, with bounded source-session evidence and deliberate promotion into one pending workflow packaged as a skill.
- Added the Skills v2 SQLite registry with stable skill identities, immutable content versions, evidence provenance, installation reconciliation, telemetry-observed usage, measurement storage, and `reflect skills [discover|show|apply|rollback]` commands.
- Added browser APIs and dedicated product surfaces for observed loops, reusable workflows, and the durable skill registry.
- Added typed workflow source and suggested-artifact contracts so deterministic rule blueprints, coding-agent drafts, and imported skills retain distinct provenance.

### Changed

- Added a responsive, task-oriented landing-page scenario grid for usage and cost, session diagnosis, recurring friction, loop-to-skill authoring, repository guidance, memory recall, and instrumentation health.
- Updated the public landing page and README to explain agent-neutral hook/native correlation, the searchable Skills registry, Reflect's read-only MCP, and every supported memory provider with accurate connected-versus-discovery-only capability labels.
- Promoted explicit hook workspace, repository owner/name, branch, and credential-free remote hashes into canonical workspace and repository identity, including upgrades of existing stored steps.
- Rebuilt the README around the "Evidence, Not Vibes." product promise, a short verified setup-to-dashboard quick start, the current evidence-to-improvement product model, local privacy defaults, and accurate cross-agent skill distribution guidance.
- Redesigned the public landing page around a clear capture, understand, and improve journey with current showcase evidence and priced-cost coverage, a branded agent rail, a progressively enhanced GitHub release/star/fork proof strip, a product capability grid, local-first trust details, a focused install path, stronger responsive behavior, and accessible navigation and motion states.
- Redesigned Workflows and Skills as responsive tile grids with clearer status, provenance, evidence, usage, installation, and impact hierarchy; workflow steps now render as numbered readable tiles in both cards and review dialogs.
- Distinguished Codex-visible, workspace-scoped, other-agent, pending, telemetry-only, archived, and uninstalled skill records in the Skills registry and review dialog.
- Marked imported skill identities stale when their final active filesystem installation disappears, while preserving their version and installation history and reactivating them if the package returns.
- Removed the replaced conversation-card renderer, telemetry beat rail, stale chart helper, and their unused styles and event handlers from the browser asset.
- Aligned browser navigation, URL state, DOM identifiers, and frontend requests around the product-language Inbox, Impact, and Explore contracts; Explore now uses explicit Usage, Tools, Graph, and Context views, with legacy URLs and API routes retained only as compatibility aliases.
- Moved direct session comparison into Sessions and generic cohort analysis into Explore → Usage so Impact is reserved for measured post-application outcomes.
- Reframed the Impact view to group measurement snapshots by applied workflow, show evidence-collection progress before making claims, hide premature deltas and confidence, retain history under disclosure, and link each result to stored or explicitly reconstructed comparison-session cohorts.
- Redesigned observation-evidence and workflow-review dialogs around compact decision briefs, professional section hierarchy, human-readable session rows, bounded evidence disclosure, and anchored review actions.
- Restructured the browser report around Inbox, Sessions, Workflows, Skills, Impact, and Explore while preserving the existing usage, cost, comparison, tools, graph, context, memory, privacy, export, and achievement widgets.
- Moved observed loops into the evidence-first Inbox, gave Workflows an independent review and delivery surface, and limited Skills to durable package versions, installations, usage, provenance, and measurements.
- Removed legacy telemetry summaries, prompt examples, and rule administration from Inbox; Improvement Rules now live under Explore → Context & system.
- Restructured session detail into Summary, Conversation, Execution, Changes, and Evidence views.
- Changed `reflect skills` to reconcile and list the durable registry by default; agent-assisted extraction is explicit under `reflect skills discover`, and generated skills remain pending until operator approval.
- Made deterministic, versioned SQLite rules the durable observation source while retaining the existing telemetry insight analysis as supporting context.
- Changed the packaged Reflect skill to query approved `reflect ask` guidance before recurring work and to keep setup/configuration mutation explicitly operator-authorized.
- Changed workflow review to lead with a readable change summary, repository target, proposed steps, abstention criteria, verification, and session provenance while keeping raw file diff and JSON editing under advanced disclosure.
- Clarified workflow repository selection as the repo-local skill application destination and replaced ambiguous lock language with explicit active-target ownership and rollback semantics.
- Tightened deterministic workflow discovery by requiring repeated failures across multiple sessions, using non-saturating failure impact scoring, and rejecting repeated single-tool sequences as reusable workflows.
- Changed graph Folder and Path identity to workspace-relative shared nodes, kept activity on session-scoped weighted edges, and added Same workspace versus Selected session browser views with on-demand complete workspace expansion and cross-agent session labels.
- Grouped evidence-specific workflow rows into one versioned reusable skill per slug, with unique supporting sessions, evidence-pattern counts, and scopes retained behind the skill.
- Separated loops, workflows, and skills: loops represent observed repeated behavior, workflows represent reusable reviewable procedures, and skills represent durable installable packages produced by the current workflow renderer.
- Removed the bundled `reflect-loops` helper skill because the real `reflect loops` command now owns detection, evidence review, and selected-loop skill generation.
- Labeled workflow suggestions as Rule blueprint, Agent-authored draft, or Imported skill in the CLI and browser, and recorded the selected extraction agent on new agent-authored drafts.
- Extended `reflect workflows add` with optional source-agent and source-workflow provenance so agent-authored loop skills retain their author and bounded source sessions without adding another top-level command.

### Dependencies

- Added the stable official MCP Python SDK (`mcp>=1.28,<2`) for protocol lifecycle, schemas, stdio transport, and MCP client compatibility while avoiding the v2 prerelease line.

### Fixed

- Marked Windsurf hook telemetry as implemented in setup and doctor, wired `reflect setup --agent windsurf` through `otel-hook setup --global --agent windsurf`, and aligned the support matrix documentation.

- Added an agent-neutral, strategy-based MCP classifier that normalizes standard attributes, encoded tool names, and payload-based calls from all supported agents into the canonical MCP ledger; refresh now repairs existing sessions while preferring native spans over duplicate hook or transcript evidence.
- Declared the `src/reflect` package explicitly for Poetry so the documented source-development install completes instead of stopping after dependency installation.
- Updated Codex skill distribution to use the current user-wide and project-local `.agents/skills/` discovery roots, so the packaged `reflect-skills` helper appears in Codex's skill and slash-command lists after setup.
- Kept workflow candidates addressable and grouped across paginated ledgers larger than 500 records instead of silently hiding later candidates and variants.
- Refreshed impact snapshots when sessions or metric values change inside a full 50-session cohort, even when the before/after counts remain constant.
- Merged native prompt and response content into telemetry-backed conversations without dropping MCP calls, tool status, duration, or other execution evidence.
- Made optional shell-autocomplete installation during setup best-effort so shell configuration permission errors do not invalidate completed telemetry setup.
- Restored every Explore → Usage widget under agent, model, status, range, search, and session filters: bounded usage-specific aggregates now keep tool metrics, failure rates, source provenance, weekly activity, scoped cost trends, subagent completion, and explicit zero-data chart states on the same filtered session cohort; command summaries also redact credential-like values.
- Preserved assistant response text from native Claude, Codex, Copilot, Cursor, and Gemini sessions, preferred those high-fidelity transcripts in SQL-backed session detail, and retained native source provenance when telemetry and local-session records merge.
- Fixed Conversation preview expansion so it reveals the stored response or prompt body, persists across detail rerenders, and is not overridden after full session detail loads.
- Migrated Codex native telemetry setup to the current `exporter` and `trace_exporter` schema while preserving user-owned OTel settings, and made doctor report prompt-content capture truthfully.
- Prevented setup tests and stale daemons from sharing the local OTLP ports, added gateway ownership metadata, startup readiness checks, and sandbox-safe PID probing, and surfaced unmanaged listeners with their actual trace destination.
- Kept lazy Graph loading responsive on large stores by deriving its tool and MCP summaries from bounded aggregate queries instead of rescanning skill, command, duration, and file telemetry that the graph does not render.
- Reduced filtered Explore → Usage cohort analysis to the bounded tool, shell, MCP, subagent, and agent aggregates it renders instead of rebuilding every dashboard tab for both cohorts.
- Populated prompt summaries for every session-sidebar navigation card and stopped token-bearing LLM generations from appearing as synthetic metadata-only user prompts in Conversation.
- Prevented session-filtered dashboards from remaining on the loading screen by keeping improvement GET endpoints read-only and bounding non-critical improvement-data startup requests.
- Displayed telemetry-observed skill-use sessions in Skills review, separately from the source sessions that produced generated skills.
- Grouped scope- and tool-specific observation rows into durable Inbox findings, excluded archived telemetry-only skill identities from the default Skills surface, and replaced page-length badge counts with explicit API totals.
- Reduced loop false positives by requiring consecutive same-input runs, excluding approval and wait/poll transport events, requiring cross-session recurrence for failure-free patterns, hiding resolved loops by default, and replacing expensive windowed detection with a bounded streaming pass.
- Prevented evidence-specific workflow rows, tool-specific trigger descriptions, and volatile observation IDs from appearing as duplicate skill versions; Skills v2 now reports semantic workflow versions with distinct evidence while retaining the full provenance ledger.
- Kept intrinsic-width dashboard tables and heatmaps inside the report content grid so Subagent Effectiveness no longer overflows beneath the session filter rail.
- Removed the duplicate SQLite dashboard quality rubric and scoring formulas so telemetry and summary-backed session detail use the same registered Session Rules implementation.
- Marked pending workflow candidates stale when their source observation resolves, and reopened them if the same evidence-backed finding returns.
- Preserved observation identity and review state across refreshes, resolved vanished findings instead of deleting them, and kept generated evidence redacted and traceable to canonical entities.
- Prevented workflow rollback from overwriting operator edits made after Reflect applied a generated skill.
- Prevented repeated workflow application from creating duplicate active interventions, detected missing or modified applied artifacts as stale, and avoided duplicate measurements when cohort sizes have not changed.
- Prevented browser workflow application outside a selected Git repository and blocked different active candidates from writing the same workflow target.
- Populated privacy-safe tool input/output hashes during normalization and backfilled hashes from existing redacted previews so identical-input retry loops produce observations and workflow candidates.
- Bounded retry-loop detection to one grouped canonical query and added a partial tool-input fingerprint index so large local stores refresh without one full scan per detected tool.
- Fixed disconnected same-folder sessions, discarded repeated-edge strength, stale derived graph state, missing Cursor child-session links, and preview parsing that produced folder noise such as glob or prose fragments.
- Serialized first-time SQLite WAL initialization and pending migrations across concurrent dashboard requests so background preparation and session-detail reads cannot race on database setup, while fully migrated requests use a read-only fast path that does not contend with graph rebuilds.
- Made workflow source-session navigation use direct session links that clear conflicting workflow and filter state while preserving the focused evidence ID.
- Kept grouped workflow evidence-pattern counts aligned with the same current, non-rejected evidence set used by the source-session ledger.

## 0.8.7 (2026-07-13)

### Added
- Added `REFLECT_DEBUG_PERF=1` route timing logs for dashboard data and lazy tab API requests.
- Added SQLite hot-path indexes for session-scoped dashboard tab, graph, detail, and export queries.
- Added persisted source fingerprints so repeated report preparation skips unchanged telemetry files.
- Added an observable background report-preparation worker and `/api/status` lifecycle endpoint.
- Added a managed background browser-report server with `reflect server start`, `stop`, and `status` commands plus a `--foreground` debugging mode.

### Fixed

- Keep filtered dashboard requests responsive during background ingestion by preserving concurrent WAL reads and deferring heavy tab queries.
- Added a focused SQLite fast path for single-session dashboard filters so `/api/data?session=<id>` avoids broad session payload and tab graph builders.
- Added SQL-backed lazy tab endpoints for dashboard graphs, data, memory, privacy, specs, and exports so session-scoped heavy panels can load on demand.
- Reused current cost, graph, and rollup state when report preparation produces no canonical telemetry changes.
- Scoped repricing and aggregate rollup refreshes to sessions changed during telemetry normalization.
- Scoped graph normalization to changed sessions while reusing the canonical graph builder.
- Served existing SQLite report snapshots immediately while telemetry refresh runs in the background.
- Preserved the full session navigation when opening a selected session while keeping dashboard calculations scoped to that session.
- Kept Tools skill inventory and the other operational tabs consistent with session detail data, and added visible loading states for lazy Graphs and Data tabs.
- Made bare `reflect` start or reuse the browser report in the background so the terminal returns immediately with the dashboard URL and management commands.
- Added managed, unmanaged-listener, and stopped browser report server status to `reflect doctor`.

## 0.8.6 (2026-07-07)

### Added
- Added a SQLite-first Reflect Memory provider subsystem with evidence validation, folder-scoped sync/list/search/inspect/forget/validate commands, provider discovery, graph-derived memory candidates, and local MCP-style memory tool handlers.
- Added additive SQLite memory provider metadata, memory FTS search, and graph-derived memory candidate storage.
- Added optional LiteLLM Proxy `/v1/memory` and Memory Palace memory providers, with local SQLite mirroring and provider health discovery.

### Changed
- Moved local instruction-memory sync from `reflect db sync-instructions` to `reflect memory sync [PATH]`.
- Removed deprecated `reflect report`, `--terminal`, `--no-terminal`, and `--sql-only` command surfaces; `reflect` is now the browser report entry point.
- Updated docs and bundled dashboard copy to show the Behavioral Memory Graph and local memory workflow.

### Fixed
- Fixed `reflect setup --agent codex` and related setup aliases so Codex skill distribution targets `~/.codex/skills/`.

## 0.8.5 (2026-06-28)

### Fixed
- Updated `reflect update --apply` to upgrade both `o11y-reflect` and `opentelemetry-hooks` via pipx.
- Added adapter-level transcript token estimates for native Cursor session ingest so SQL rollups no longer show zero tokens when exact Cursor usage is unavailable locally, without mutating raw span events.
- Fixed SQL Tools tab command-pattern extraction so hook event summaries such as `gen_ai.client.hook.PreToolUse` are not counted as shell commands, while `rtk` command patterns retain both CLI family and action.

## 0.8.4 (2026-06-16)

### Changed
- Renamed the bundled skills-extraction helper skill from `skills` to `reflect-skills` so generated/distributed skill naming is clearly reflect-scoped.
- Updated `reflect skills` to augment extraction prompts with SQL Behavioral Memory Graph evidence from the SQLite store (with telemetry-based fallback when graph evidence is unavailable).
- Migrated `reflect skills` session-stat evidence generation to SQL canonical tables by default, including both SQL stats and Behavioral Memory Graph evidence in extraction bundles.
- Updated `reflect setup` skill distribution to install `reflect-skills` alongside `reflect` and `opentelemetry-skill`.
- Added interactive agent selection before skill installation so `reflect skills` can target a subset of detected agents in terminals.
- Cleaned up legacy `skills/` aliases during skill distribution so renamed bundles do not leave stale directories behind.
- Expanded report ingest summaries with hook-event counts per source and agent, so hook-derived telemetry is visible alongside native OTLP and session-file inputs.
- Made bare `reflect` open the local browser report from SQLite by default, leaving `reflect report` as a deprecated compatibility alias and terminal/markdown/JSON outputs behind explicit deprecated flags.
- Updated public docs and bundled reflect skill guidance around the Behavioral Memory Graph and the new default browser-report workflow.
- Added a session-level `Tools` tab that persists tool, skill, MCP tool, MCP server, and subagent usage into the session detail view.
- Expanded skill detection so `SKILL.md` reads and prompt text hints are surfaced, not just explicit `skill` tool calls.
- Normalized subagent detection across Cursor, Claude, and Copilot-style events, including nested tool-input file paths.
- Added instruction file discovery and memory upsert into SQLite via `reflect db sync-instructions`.
- Added a Behavioral Memory Graph canvas to the report Graphs tab, backed by `graph_nodes` and `graph_edges`.
- Added per-session `Folder` graph nodes derived from touched paths, linking sessions and tool calls to the folders they investigated or edited.
- Added durable telemetry provenance on SQL `raw_events` and `steps`, separating transport/source origin from semantic event style in the browser overview.
- Added an Overview cost-trends chart that breaks estimated cost down over time by agent.

### Fixed
- Fixed `reflect skills --agent codex` to use the Codex CLI's non-interactive `exec` subcommand instead of the unsupported top-level `--print` flag.
- Fixed bundled package data so releases include the renamed `reflect-skills` helper skill instead of the removed legacy `skills` path.
- Made `reflect doctor cost` resilient to transient SQLite lock contention by retrying locked operations and increasing default SQLite busy timeout.
- Backfilled costs for Claude Code native OTLP log rows and Codex native session token-count rows during SQL report ingestion.
- Prevented duplicate model/token rows from overlapping local sources from inflating SQL session token and cost totals.
- Added the missing YAML frontmatter delimiter to the bundled `reflect-skills` skill.
- Fixed `content_preview_redacted` column in memories table to properly redact sensitive file paths from user/home directories (e.g., `~/.claude/CLAUDE.md`) by showing only path basename and metadata instead of full content.
- Fixed session detail `tool_inventory` to include `tool_result` events so tool durations and failures are properly captured for all telemetry sources (span, native, and conversation).
- Fixed OTLP ingest summaries so native Claude/Codex/Gemini OTLP log records are counted as native OTLP telemetry instead of hook telemetry after normalization.
- Fixed OTLP provenance repair so existing SQLite rows are backfilled without reingest, and excluded reflect-injected provenance markers from raw-event dedupe hashes.
- Fixed SQL rollups so session and daily error counts do not double-count failures already represented by canonical error steps.
- Fixed SQL context-tab classification so Cursor plan artifacts render under Specs instead of the Memory widget.
- Fixed the semantic/memory graph so specs render as first-class `Spec` nodes, including Cursor plan artifacts, instead of leaking through as generic memory nodes.
- Fixed semantic graph orphaning for instruction, memory, and plan nodes by pulling their connected session context into the rendered graph and inferring repo links for workspace-scoped instruction files.
- Fixed session-filtered semantic graph views so connected memory and instruction context stays visible through repo/path bridges instead of disappearing unless nodes had a direct session stamp.

## 0.8.2 (2026-05-26)

### Added
- Added `reflect doctor cost` to scan the SQLite store for observed model names, append only missing model aliases to `~/.reflect/config/model-aliases.json`, and refresh SQL cost estimates.

### Changed
- Run SQL normalization, cost-alias refresh, cost repricing, and rollup rebuilds after `reflect ingest` so newly ingested telemetry has cost data ready for reports.

## 0.8.2 (2026-05-26)

### Changed
- Make SQLite-backed report data the default `reflect report` runtime and keep `--sql-only` as a deprecated no-op compatibility flag.
- Restore the SQL checkpoint dashboard UI, including SQL-backed report panels, quality scoring, Codex native session ingestion, and report artifact generation from SQLite.

### Fixed
- Guard raw event normalization with savepoints so a failed event does not abort the full normalization batch.

## 0.8.1 (2026-05-26)

### Fixed
- Prepare the SQLite report store during the default `reflect report` path so SQL-backed dashboard data is populated without requiring `--sql-only`.

## 0.8.0 (2026-05-26)

### Added
- Added temporary `reflect report --sql-only` migration guard to materialize the SQLite store and serve browser report data from SQLite without building legacy dashboard JSON.
- Added SQL ingest support for inferred OTLP log files so Codex native log events are normalized into the SQLite report store alongside OTLP traces.
- Added Codex CLI native session-file ingestion from `~/.codex/sessions/**/*.jsonl` so local Codex prompts, assistant responses, and tool calls can populate the SQLite report store when OTLP logs are incomplete.
- Added SQL-only session detail loading plus SQL-derived report data for quality scores, costs, skills, subagents, MCP servers, observations, examples, badges, and token-economy widgets.
- Filled SQL-only cost widget breakdowns from SQLite LLM calls so input, output, and cache cost cards no longer render as zero when priced token data exists.
- Expanded the SQL-only browser payload to populate shared dashboard widgets from SQLite, including activity, events, agents, models, tools, costs, MCP counts, and basic graph/timeline data.
- Wired SQL-backed Overview and Sessions view models into `reflect report` through `/api/sql/overview`, `/api/sql/sessions`, and an embedded `sqlite` payload in `/api/data`.
- Added SQL-backed Overview and Sessions view models for the upcoming Textual/report migration path, including paginated session filters over canonical SQLite tables and rollups.
- Added `reflect db rebuild-rollups` to refresh session, daily, and tool aggregate tables from canonical SQLite data.
- Added `reflect db rebuild-graph` to populate SQLite graph nodes and edges from canonical sessions, steps, tools, MCP calls, and memories.
- Added `reflect db normalize` to promote pending `raw_events` into canonical sessions, steps, and LLM/tool/MCP/memory/privacy tables.
- Added local hook span JSONL ingestion via `reflect ingest --spans-file <file>` and `reflect db ingest-spans`.
- Added `reflect db doctor` to report SQLite migration drift, foreign-key violations, and runtime pragma health.
- Added SQLite canonical table migration (`004_canonical.sql`) for agents, repos, files, sessions, steps, LLM/tool/MCP calls, specs, evidence, memories, and privacy findings.
- Added SQLite rollup and graph migrations (`002_rollups.sql`, `003_graph.sql`) for session/day/tool aggregates plus graph nodes and edges.
- Added `reflect db ingest-otlp --otlp-traces <file>` to ingest OTLP traces JSON into `raw_events` with `source_id + content_hash` deduplication.
- Added `reflect.store.ingest` ingestion helper plus regression coverage for duplicate ingest behavior.
- Added `reflect db migrate` to apply bundled SQLite SQL migrations and bootstrap runtime tables from migration files.
- Added `reflect schema export --output <path>` to emit JSON Schema for the core Pydantic event model.
- Added initial `reflect.schema` + `reflect.store.migrate` foundations and regression tests for migration idempotency and schema validation behavior.
- Added initial SQLite runtime store scaffolding with a connection helper that enforces Reflect runtime pragmas (`foreign_keys`, WAL, synchronous mode, checkpoint, busy timeout) and an `optimize` helper.
- Added initial SQL migration (`001_initial.sql`) that creates `schema_migrations`, `raw_events`, and the core raw-event indexes including source/hash dedupe.
- Added regression tests that assert SQLite runtime pragma defaults and strict-durability behavior.

### Changed
- Promote the showcase page to the root landing page at `reflect.o11y.dev/`; the telemetry dashboard HTML moves to `docs/report.html`, and the deprecated `showcase.html` page is removed
- Added shorter ingest UX: `reflect ingest --otlp <file>` (kept `reflect db ingest-otlp --otlp-traces` as a legacy alias).
- Added a living SQLite/Textual execution checkpoint document (`docs/specs/reflect-sqlite-textual-checkpoint.md`) that tracks completed phases, remaining scope, and immediate next tasks toward full spec fulfillment.

### Fixed
- Point dashboard missing-report and failed-report fallbacks at `reflect.o11y.dev` instead of the showcase page
- Hide the `DEMO` badge for local `?report=api/data` dashboards
- Derive session agent filters, labels, and colors from report data without a fixed agent allowlist, including safe escaping for report-provided agent names
- Add Codex to the public showcase dashboard artifact and restore spacing between Tools summary widgets and Event Distribution
- Aligned new SQLite ingest/migration modules with Ruff rules (`datetime.UTC`, tighter exception assertions, and unused-import cleanup) so lint checks pass cleanly.
- Made top-level `reflect` package exports lazy so focused module tests can import `reflect.store.*` without importing runtime modules that require newer Python datetime APIs at import time.

## 0.7.2 (2026-05-04)

### Added
- Native OpenAI Codex CLI OTLP telemetry is now a first-class agent in reflect: Codex session, prompt, tool lifecycle, and token events from `otel-logs.json` are normalized into Reflect's hook-like span model and displayed alongside Claude, Copilot, Cursor, and Gemini
- Demo data now includes Codex OTLP log fixtures so `reflect --demo` shows Codex sessions with models, tool usage, and token counts out of the box
- Low-level Codex Rust/runtime transport spans are filtered from `otel-traces.json` to keep agent analytics clean

### Fixed
- Tuned `docs/showcase.html` typography and panel rendering to match the production reflect.o11y.dev visual baseline and improve font clarity
- Rebalanced showcase contrast ratios (navigation, body copy, cards, footer) and interactive states so tab-like navigation links are clearer and more accessible
- Rethemed the dashboard/report HTML to use the same warm reflect showcase brand palette, sharper panels, and clearer active/filter states

## 0.7.1 (2026-04-28)

### Added
- `reflect doctor` now reports LiteLLM pricing status, cache freshness, model count, and fallback details for cost-estimate troubleshooting
- Dashboard cost surfaces now show total/input/output/cache cost, model cost share, per-session cost badges, agent cost, and cost-based session sorting

### Changed
- Source development docs now use Poetry commands for install, CLI smoke tests, and pytest validation
- Demo traces now include model metadata so `reflect --demo` can show nonzero estimated cost

### Fixed
- Cost diagnostics now remain visible when token data exists but model pricing cannot be resolved
- Pricing fallback and model canonicalization now cover the demo model families used by current reflect fixtures
- Default LiteLLM pricing sync now uses the raw repository-hosted pricing JSON instead of the broken `litellm.ai` URL

## 0.7.0 (2026-04-26)

### Added
- `reflect skills` now builds a deterministic evidence bundle from session quality scores, workflow fingerprints, shell commands, recovery chains, and bounded deep session context before invoking the extraction agent
- Skill extraction prompts now ask for evidence-backed improvement rationale and provenance metadata per candidate skill instead of relying on pattern frequency alone
- Added `reflect.config` as a centralized runtime config module for resolving reflect home/config/cache/state paths and loading model alias mappings from `~/.reflect/config/model-aliases.json`
- Added LiteLLM runtime config loading (`~/.reflect/config/litellm.json`) with env-var overrides so you can point reflect pricing to your own LiteLLM endpoint / model-prices URL
- Added `reflect.pricing` foundation module with LiteLLM model-pricing table loading (live, cache, fallback), model canonicalization, and token-to-cost breakdown helpers
- Added estimated cost aggregation fields to telemetry (`total_cost_usd`, per-session costs, model cost totals, per-agent cost totals) derived from token usage + pricing table resolution
- Added `pricing_unit` support (for example `usd`, `coins`, `credits`) so cost analytics can be displayed without forcing USD-only naming

### Changed
- Moved skill-extraction helpers into `src/reflect/skill_extraction.py` and kept `reflect.core` re-exports for backward compatibility
- `reflect skills` now passes both a compact evidence summary and authoritative JSON bundle to the extraction agent
- Skill extraction docs now describe the evidence-driven workflow instead of a thin predefined prompt
- Deprecated `python serve.py` and legacy `reflect --publish` references in docs/UI copy; use `reflect report` (or `python3 -m reflect.core report`) to open the local dashboard.
- Pricing/recommendations spec now documents a dedicated central config layer for runtime config and alias loading, and removes external repository references in favor of direct LiteLLM-oriented assumptions
- Dashboard/report/terminal renderers now expose estimated cost signals and pricing provenance (`pricing_source`) alongside token usage
- Recommendations now include cost-focused signals for high total spend and single-model cost concentration
- README and hosted showcase copy now call out estimated cost analytics and document custom LiteLLM pricing endpoint configuration

### Fixed
- `reflect skills` now accepts agent output where a valid JSON array is followed by trailing prose instead of failing with `Could not parse agent output as JSON: Extra data`
- `reflect setup` no longer auto-installs the bundled `skills` helper into every detected agent's skills directory
- `reflect doctor` now trims the support matrix to implemented agents plus the planned OpenClaw and Antigravity rows, and the native telemetry panel now renders a more capability-oriented matrix (native OTel, traces, metrics, logs, config surface, protocol, status)
- Pricing fetch now validates URL schemes (`http`/`https` only), supports optional bearer auth from `api_key_env`, and prefers fresh cache reads before attempting live network fetches
- Cost aggregation now skips pricing-table loads for empty analyses and reuses a single alias map per run to avoid repeated file reads
- Showcase hero copy no longer contains the malformed leading comma in the updated telemetry/cost sentence

## 0.6.0 (2026-04-20)

### Added
- **Distribution-aware insights engine** — observations, recommendations, strengths, and examples now use IQR-based outlier detection against the user's own baseline instead of hardcoded magic-number thresholds
- **Per-session insights** — each session is compared against the user's distribution (token usage, failure rate, duration, tool loops, cache utilization) and assigned structured `Insight` objects with severity, confidence, and evidence
- **Structured `Insight` type** with kind, title, body, category, severity (LOW/MEDIUM/HIGH/CRITICAL), confidence (0.0–1.0), and evidence dict — replaces raw strings internally while preserving backward-compatible API
- **`DataProfile`** — statistical summary computed once per analysis run, caching per-session distributions (tokens, tools, prompts, failures, duration) for adaptive thresholds
- **Cold-start fallback** — sparse data (< 5 sessions) falls back to conservative absolute thresholds instead of producing noisy results
- Session insights rendered in dashboard session cards and session detail API
- Achievement badge "High Leverage" now uses distribution-aware threshold (p95) instead of arbitrary 10:1
- `reflect doctor` now distinguishes missing, incomplete, unreadable, and ready native OTel agent configs for Claude Code, Copilot, Gemini CLI, and OpenAI Codex CLI

### Changed
- `src/reflect/insights.py` refactored into `src/reflect/insights/` package with modular signals, types, profile, scoring, and renderers
- Session quality scoring now uses 8-factor weighted model (completion, efficiency, reliability, loops, duration, recovery, diversity, productivity) with distribution-aware thresholds
- Signals only fire when data warrants it — no more always-fire noise for balanced/healthy usage
- Prompt examples are now domain-agnostic (removed hardcoded GitLab, Coralogix, ISR- references)
- `buildSessionObservations()` in the frontend now consumes backend-computed insights when available

### Fixed
- Balanced usage data no longer produces spurious "Context gathering looks controlled" observations
- `reflect setup` now writes explicit trace and log exporter settings into the OpenAI Codex CLI `[otel]` block
- OpenAI Codex CLI native OTel updates now preserve unrelated TOML sections when refreshing the `[otel]` block
- OpenAI Codex CLI native OTel setup now keeps prompt logging disabled by default
- Increased the default hosted/local dashboard font sizing baseline so tabs, metadata, and supporting UI text render at more readable sizes.

### Changed
- Native OTel config generation now derives agent-specific desired settings from shared local endpoint/protocol helpers instead of hand-rolling each agent writer
- README native-telemetry docs now spell out the exact config surfaces and privacy-sensitive defaults
- README now also documents that the local `reflect` gateway persists traces and logs, but not OTLP metrics

## 0.5.0 (2026-04-18)

### Fixed
- Corrected license references from MIT to Apache 2.0 on the hosted pages (`SoftwareApplication` JSON-LD in `docs/index.html` and `docs/showcase.html`, plus showcase footer copy)

### Changed
- Landing page (`docs/showcase.html`) rewritten to align with the o11y.dev mission and agent-agnostic positioning: headline now reads "Observability for any AI coding agent", supported agents (Antigravity, Claude Code, Copilot, Cursor, Gemini CLI, OpenCode) rendered as an alphabetical chip row, and privacy/demo framing demoted from hero to a secondary callout
- Landing page gains a "One platform, three surfaces" section covering `reflect`, `opentelemetry-hooks`, and the `Policies` engine (marked `v0.12 preview`), plus dual install paths (`pipx install o11y-reflect` and `pipx install opentelemetry-hooks`)
- Hosted dashboard (`docs/index.html`) `<title>` rewritten to lead with "AI observability", with a full meta description added
- Sessions tab now keeps locally discovered sessions visible even when no OTLP telemetry exists, marks which sessions have OTLP telemetry available, and adds an Observations detail tab alongside Conversation and Telemetry

### Added
- SEO and social-sharing metadata on both `docs/index.html` and `docs/showcase.html`: meta description, canonical URL, Open Graph tags, Twitter card tags, and `SoftwareApplication` + `Organization` JSON-LD
- `docs/robots.txt`, `docs/sitemap.xml`, and `docs/favicon.svg`
- `pages-check` CI job now asserts the new SEO metadata, required static files, and an OpenTelemetry mention on both pages so the positioning can't silently regress

## 0.4.2 (2026-04-16)

### Fixed
- `reflect skills` interactive picker no longer produces a staircase layout — in raw terminal mode `\n` is now replaced with `\r\n` so each item starts at column 0

### Added
- `cursor-agent`, `copilot`, and `opencode` added to `_SKILL_AGENT_SPECS` so they appear in the "which CLI should extract skills?" picker when installed
- `opencode` added to `_AGENT_SPECS` (detected via `~/.config/opencode`) and `_IMPLEMENTED_AGENT_SUPPORT` so it receives skills at install time and shows up in `reflect agents`

## 0.4.1 (2026-04-15)

### Fixed
- `reflect setup` Step 4 now writes `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_PROTOCOL` into `otel_config.json` via `setdefault`, so the gateway address lives in the config file rather than only in hardcoded fallback defaults across five native-OTel configurers
- `reflect doctor` / `_detect_hook_drift` flags a missing or unsupported `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_PROTOCOL` as drift, prompting existing installations to re-run `reflect setup`

### Changed
- Centralized OTLP endpoint/protocol config key names and defaults into `_HOOK_CFG_*` constants — a key rename or default change is now a one-line edit
- Pinned `opentelemetry-hooks==0.11.0` in all pipx install calls via `_HOOK_PACKAGE_SPEC` constant for reproducible installs

## 0.4.0 (2026-04-15)

### Added
- Local OTLP gateway (`reflect gateway`) that accepts traces and logs over gRPC (:4317) and HTTP (:4318) and writes them to `~/.reflect/state/otlp/`
- `reflect gateway start/stop/status` daemon management commands
- `reflect setup` now auto-starts the gateway after configuring native OTel
- `reflect doctor` shows gateway running/stopped status in Overview
- `reflect skills` session serialization now encodes trace-derived workflow fingerprints: ordered `tool_flow` (consecutive repeats collapsed), `shell_cmds`, prompt topic snippets (first 80 chars, whitespace-normalized), and `error_recovery` chains — giving the extraction AI real behavioral evidence instead of bare tool lists
- `reflect skills` interactive skill selection: space-to-toggle checkboxes with ↑↓ navigation and Enter to confirm; falls back to numbered-list prompt when stdin is not a TTY or raw-terminal mode is unavailable (Windows)
- `reflect skills` interactive agent selection: when multiple agent CLIs are installed, prompts with an arrow-key radio picker instead of silently picking the first detected one

### Fixed
- `_extract_recovery_chains` now sorts spans by timestamp before pairing and skips non-actionable event types (Stop, SessionEnd, etc.) so failure→recovery pairs reflect actual workflows
- `_serialize_sessions_for_skills` sorts `tool_seq` by timestamp before compressing so `tool_flow` is chronologically accurate
- `_interactive_pick` guards `tty`/`termios` imports behind `try/except ImportError` for Windows compatibility

### Dependencies
- Added `grpcio>=1.60` and `opentelemetry-proto>=1.20`
- Added `httpx>=0.24` to test dependencies (required by FastAPI TestClient)

## 0.3.0 (2026-04-14)

### Added
- Rich loading spinner with live status feedback during agent subprocess in `reflect skills`
- Fallback changelog stamping in `bump_version.py` when unreleased section version differs from target

### Fixed
- JSON fence parsing in skills command strips markdown code fences from agent output before parsing

## 0.2.1 (2026-04-14)

### Added
- Chat-style conversation UI in hosted dashboard (prompts/responses as bubbles, tool events as compact chips)
- Auto-load session detail on selection (no manual button click)
- Google Tag Manager analytics on all web assets
- `reflect update` command with package drift detection
- Ruff linting enforced in CI (lint job runs before test matrix)
- Coverage gate at 65% via pytest-cov
- `__all__` public API surface in `__init__.py`
- Compact stats bar replacing 4-card grid in conversation view

### Fixed
- Mutable default argument bug in `_process_span` (shared `Counter` across calls)
- Double `webbrowser.open` on `--publish` (removed redundant call in `core.py`)
- Ruff violations (E731, E701, B007, SIM108, F841, W293) across codebase
- Replaced `print(file=sys.stderr)` with stdlib `logging` in library code

### Changed
- PyPI publish workflow uses API token auth (`CD` environment) instead of OIDC trusted publishing
- Test workflow reusable via `workflow_call` trigger
- Playwright moved from `test` to separate `e2e` optional dependency group

## 0.2.0

### Added
- `--demo` flag for instant terminal dashboard with bundled sample data
- Apache-2.0 license
- GitHub Actions CI and PyPI publishing workflows
- Published to PyPI as `o11y-reflect`

### Changed
- Package renamed from `reflect` to `o11y-reflect` for PyPI uniqueness (CLI command stays `reflect`)
- README rewritten for launch: hero promise, 3-step quickstart, support matrix

## 0.1.0

### Added
- Local-first CLI for AI coding agent telemetry analysis
- Terminal dashboard with Rich (token usage, tool efficiency, activity heatmaps, MCP tracking)
- Markdown report generation
- JSON dashboard artifact for hosted dashboards
- `--publish` flag to open hosted dashboard at reflect.o11y.dev
- `reflect setup` command: installs opentelemetry-hooks, wires agent configs, distributes skills
- `reflect doctor` command: agent discovery, telemetry status, recommendations
- Multi-agent support: Claude Code, GitHub Copilot, Gemini CLI, Cursor
- OTLP JSON trace parsing with rich session/log fallback adapters
- Subagent delegation tracking
- MCP server availability gap detection
- Tool failure rate analysis
- Token economy analysis (input, output, cache hits)
