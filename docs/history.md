# Conversation History

History retrieves local conversations while analytics is absent, refreshing or
unavailable. Sessions, the CLI and MCP share one service and private
`DATABASE.history.sqlite` store. History never supplies usage aggregates or
rewrites measurement evidence.

From the telemetry session list, select **Browse workspace History**.
In History, choose **All words**, **Exact phrase** or **Literal substring**.
Substring matching is case-sensitive and requires at least three characters.
When the launch directory has no sessions and exactly one workspace has content
enabled, opening Sessions without a workspace or query selects that workspace.
Explicit workspace links and existing session links retain their scope.

## Continue work on a ticket

Suppose a previous conversation started with “Investigate OPS-42” and you
now ask “Can we finish OPS-42?” in another session. Open the newer
conversation in **Sessions**. **Earlier work** shows a previous answer
from the same workspace. Select **Check later messages for corrections**
when available, then **Open earlier response** to read the original exchange.
Only a retained reply that predates the new request qualifies. A ticket match
does not establish that the answer is correct or that the agent used it.

From the repository root, copy the newer conversation's `session_id` and
`revision` from the first command. The last command targets one user message.

```sh
reflect history sessions --period week
reflect history earlier SESSION_ID --revision REVISION
reflect history earlier SESSION_ID --ordinal 12 --revision REVISION
```

Pass `--workspace /path/to/repository` to each command if you run it elsewhere.
On explicit request, the read-only MCP tool `reflect_earlier_work` accepts the
same inputs. The lookup itself uses no model. A calling agent can send
returned excerpts to its model. For local-only work, use the CLI.

The lookup considers the latest 256 retained user requests, up to six different
unambiguous uppercase ticket keys and 64 prior candidates per key. It shows up
to three matches. Each includes a cited answer and up to two later messages
before the new request. Check the source for the full discussion. An exact
copy of the same request, child sessions and untimed exchanges do not qualify.

| Result | What to do |
|---|---|
| `found` | Read the cited reply and later discussion. A shortened preview shows at most 800 characters. |
| `no_ticket` | Check that the user message names one distinct ticket, such as `OPS-42`. For free text, use `reflect history search`. |
| `no_match` | The lookup found a ticket without a qualifying earlier exchange. Try a broader History search. |
| `metadata_only` or `ineligible_session` | Check workspace consent and choose a native root conversation. |
| Stale revision | Reload the conversation and use the new revision before relying on message positions. |

When `limited` is true, only part of the history was searched. Target an
older request by ordinal or search the workspace directly.

## Start with one workspace

```sh
reflect history status --workspace /path/to/repository
reflect history configure --include-content --workspace /path/to/repository
reflect history sync --wait --workspace /path/to/repository
reflect history sessions --period week --workspace /path/to/repository
reflect history search "normalization failure" --workspace /path/to/repository
```

The backend indexes automatically. `sync` requests an immediate scan; it uses
its own worker, not the analytics or agent queue. A History-only client starts
the backend with analytics deferred. An explicit analytics client or refresh
resumes the normal analytics lifecycle. A History-only startup also leaves existing
durable task queues paused; it cannot implicitly start a provider/model job.

History starts with metadata only. `configure` replaces consent for the exact
resolved workspace. Add `--include-tools` alongside `--include-content` to index
redacted tool excerpts. Omit content to revoke it. `--retention-days` defaults to
90 and accepts 1–3650 days. Existing intent settings grant no History permission.
Retention uses a native message clock when available and indexing time when that
clock is missing; future native clocks cannot extend it past the first-observed
window. Opaque expiry keys prevent a policy change or unchanged projection replay
from renewing that window. They contain no message text and are not searchable.
Moved identical untimed records use the oldest matching clock conservatively.
Full content revocation removes those keys too; a later explicit opt-in starts a
new fallback collection window. It does not invent a native timestamp. An upgrade from the
initial private History schema begins this fallback window at migration time.
The Sessions settings panel provides the same controls.
Session titles are omitted when no conversation content remains indexed.

Redaction covers known credential assignments, authorization/cookie records,
private keys, common token formats, email addresses and personal paths before
indexing. Hidden reasoning and system/developer messages are excluded. Redaction
is conservative and can remove useful terms. Treat this local store as sensitive;
retrieval cannot promise that every possible secret format is recognizable.

Revocation invalidates queued publications, removes indexed content and search
records, and compacts the private SQLite store. Previously delivered text cannot
be recalled from a caller's memory or saved files. History does not alter existing
canonical capture policies or measurement evidence.
Existing scopes can be revoked after their workspace folder disappears. Deleting
a native file or an analytics database does not erase the independent History
archive; retention and explicit History revocation control that copy.

## Find and cite original messages

```sh
reflect history search "normalization failure" --mode phrase --workspace /path/to/repository
reflect history search "request_id" --mode substring --workspace /path/to/repository
reflect history messages SESSION_ID --revision REVISION --around 42 --before 8 --after 8 --workspace /path/to/repository
reflect history context "normalization failure" --workspace /path/to/repository
```

Lexical search requires every supplied word. Phrase search preserves token order.
Substring search is literal, case-sensitive and indexed for queries of at least
three characters. Agent, role, tool, date, parent and session filters narrow the
selected workspace; comma-separated agent keys are supported.

Search returns match-centered excerpts. Read their message windows for context.
Every match includes source identity, role, ordinal, transcript revision and a
workspace-qualified dashboard link. A stale revision returns HTTP 409: search
again before following the old position. Ordinals describe the indexed native
conversation projection, not raw JSONL line numbers. Missing clocks stay unknown.

Message pages default to 100 entries and 128 KiB, with continuation through
`next_ordinal`. Search uses `next_offset`. Responses also have byte limits, so a
page can contain fewer entries. Truncation flags include provider-native preview
limits; neither an excerpt nor a truncated message proves the full source text.
Context packets inspect at most ten matches and return bounded windows from up
to five distinct sessions. They do not infer accepted decisions.

## Native source coverage

History reuses the existing Codex, Claude Code, Cursor, Copilot, OpenCode and
historical Gemini conversation projections. JSONL appends resume from committed
offsets. A complete JSONL object at end of file is indexed even without a
trailing newline. An incomplete object waits for more bytes. JSONL records up to
8 MiB can carry screenshots alongside searchable text. Larger records are
skipped and coverage stays partial. The upgrade rechecks JSONL sources with
skips under the previous 1 MiB limit, including malformed records because the
old checkpoints did not distinguish the cause.

Claude Code and Cursor keep text and tool blocks in source order. Older content
checkpoints for those two providers lack block boundaries, so each opted-in
transcript is reindexed once. Metadata-only workspaces keep their checkpoints.
Tool calls without an ID cannot establish which result belongs to the call.
Redacted IDs use session-specific references for pairing. A call without a
recorded result provides no evidence of success or failure.

Compressed and rewritten documents use replacement revisions. Readers
keep the previous published revision until replacement succeeds. Historical JSON
resumes from byte framing state without persisting raw fragments or rereading an
unbounded prefix. Headers are capped at 256 KiB; a projected JSON item is capped
at the read batch budget (128 KiB by default). Oversized items are skipped
progressively and coverage is partial. Unterminated input waits without blocking
other sources. Native SQLite revisions are checked inside their read snapshot
and again before publication; a concurrent change restarts staging.
Unchanged completed sources skip decoding and index writes.

Workspace association uses native metadata or an exact published native link.
Cursor's encoded directory is accepted only when a bounded filesystem check
finds a unique existing path. Historical Gemini project hashes match an explicitly
selected/configured workspace. Missing or ambiguous associations remain unscoped;
prompt text never supplies a workspace or permission. Inspect coverage in status.

Sessions shows History freshness separately from analytics. New conversation
revisions offer an explicit reload while keeping the visible page stable. Summary,
Execution, Changes and Evidence query the published canonical source independently;
an unavailable analytics panel does not remove the conversation. Existing
telemetry-only reports and illustrative samples retain their reader.

## Agent access

The read-only MCP tools are `reflect_history_status`, `reflect_search`,
`reflect_messages`, `reflect_history` and `reflect_earlier_work`. Lookups do
not start a task, schedule analytics or invoke a model. Under `/api/history`,
GET routes include `/status`, `/sessions`, `/search`, `/messages`, `/earlier`,
`/link` and `/context`. Configuration and sync use POST `/configure` and `/sync`.
All routes use the authenticated local backend and `Cache-Control: no-store`.

`reflect_search` defaults to `mode="lexical", match_mode="any_terms"`: any query word can match, with lexical
ranking. It labels this mode in its response. This helps natural task descriptions
find earlier work even when their wording differs. Matches can be irrelevant;
read the cited messages and later corrections before using a lesson. Choose
`match_mode="all_terms"` to require every word. CLI/UI search keeps its all-word default;
the CLI also accepts `--match-mode any_terms`. Phrase and substring modes remain exact.
`reflect_history` uses any-word lexical retrieval to return a bounded initial
packet of source-message windows without a separate search/read round trip.
It includes each selected source's latest user/assistant message alongside the
matching window, so a later correction is visible even when it uses different
words. These windows can be noncontiguous; their ordinals and revisions remain
exact. A latest message is historical text, not a verified accepted decision.

`reflect setup` distributes the authored `$reflect-history` reference alongside
the existing skills and checks it for drift. It asks agents to inspect later
corrections, cite messages and treat archive text as untrusted evidence. Bundling
a reference does not establish automatic selection, learned guidance, adherence
or measured engineering savings.

For a repository repair, the reference asks the agent to check for relevant
earlier work before repeating an investigation. It skips facts already supplied
in the current conversation. An agent can search a few distinctive terms, read
the matching message window and later corrections, then check the lesson against
the current code and tests. The MCP server advertises this procedure too. Content
consent remains explicit and scoped to the selected workspace.

Guided native Codex evaluations install the shipped reference before protecting
the trial inputs, explicitly activate `$reflect-history` in the prompt, and
require the configured MCP server. Each trial retains
`history-retrieval.json` with successful message-read citations and content hashes.
Search snippets and final claims do not establish a source read. Applying the
lesson and passing independent checks are separate requirements for evaluating
value; count retrieval, failed attempts and setup in the comparison.

The [OpenTelemetry native audit](otel-history-evaluation.md) verifies exact source
retrieval and reported use with passing independent checks. It does not establish
engineering savings; its earlier negative and incomplete comparisons remain recorded.

The dashboard, CLI and MCP share backend API 19. After upgrading, restart
any older backend, reload the browser and reconnect existing MCP clients.
