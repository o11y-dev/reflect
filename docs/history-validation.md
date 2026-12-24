# History validation

These are synthetic engineering checks, not evidence of improved agent productivity
or lower model costs. An exact-workspace pilot still needs explicit History content
consent. No new paid agent/model trial or learned-skill deployment was performed.
The final measurements use product commit `db59c75`, History schema 4 and backend
API 14. Subsequent test/documentation changes do not alter that runtime.

## Workload and method

Linux, Python 3.12, an installed package, loopback HTTP and sequential measurement
phases. The generated Codex archive contains 33 sessions and 25,884 messages,
including one 220,202,911-byte JSONL session. Both tools receive the same sessions,
queries and ten-message pages. AgentsView is version 0.50.0.
The complete native corpus occupies 220,237,709 bytes. Measurement phases run
sequentially after the regression suite; filesystem caches are not flushed.

Each HTTP p95 uses 30 requests. Repeated queries include server caching; first
uncached queries are reported separately. Cold trials create a fresh backend
process and History database, reuse Chromium, and leave the operating-system file
cache intact. They measure the first visible metadata row, not completed backfill.

| Check | Reflect | Target |
|---|---:|---:|
| First visible session, 30 fresh launches, p95 | 3.29 s | <5 s |
| Indexed session list, p95 | 12.67 ms | <300 ms |
| Indexed ten-message page, p95 | 12.23 ms | <300 ms |
| Lexical search, p95 | 166.06 ms | <500 ms |
| Phrase search, p95 | 130.95 ms | <500 ms |
| Literal substring search, p95 | 20.52 ms | <500 ms |
| Three appends from an idle worker, maximum | 4.90 s | <10 s |
| Session list during analytics refresh, p95 | 14.97 ms | <300 ms |
| Message page during analytics refresh, p95 | 19.47 ms | <300 ms |
| Lexical search during analytics refresh, p95 | 143.10 ms | <500 ms |
| Message reader sharing the backfill writer, p95 | 145.69 ms | <300 ms |
| Unchanged decode and source bytes read | 0 | 0 |
| Populated History schema 3→4 expiry metadata | 526.71 ms | Measured separately |
| First unchanged refresh after schema 4 | 36.01 ms | No Codex source replay |

## Upgrade and replay

The final schema-4 check constructs a populated schema-3 copy with all 33 sessions,
25,884 messages and 33 checkpoints. Half the records have unknown/future native
clocks to exercise fallback expiry: the migration seeds 12,942 opaque keys.
Counts, checkpoints and transcript revisions remain identical. Copying takes
1.21 s, excluded from the 526.71 ms migration; additional storage is 4.53 MiB.
The following unchanged refresh reads and decodes zero source bytes/records.

Decoder version 2 invalidates only Gemini and OpenCode projections. A separate
small legacy-signature check closes/restarts between batches: both replay exactly
three messages, Codex decodes zero records and keeps its revision, and subsequent
unchanged passes do no work. Large Gemini/OpenCode replay throughput is unmeasured.

Earlier individual-migration receipts remain available; these measure prior
builds, rather than an end-to-end schema-1→4 upgrade:

| Earlier migration | Migration | First unchanged refresh |
|---|---:|---:|
| History schema 1→2 fallback clock | 1.64 s | 49.65 ms |
| History schema 2→3 recency index | 31.90 ms | 55.60 ms |

Those upgrades preserve all 33 sessions, 25,884 messages, 33 source checkpoints and
existing transcript revisions. The schema-2 fixture's temporary copy time (1.66 s)
is excluded from migration time. Original small-file paths were temporarily restored as
same-inode hardlinks because the comparison fixture had been renamed; that move
is independent of the schema upgrade.
The schema-3 upgrade also preserves every session revision. Its separate copy
took 4.26 s. Query plans use the workspace/recency index for lists, ordinal seeks
for message windows and FTS indexes before bounded response shaping.

The concurrent refresh succeeded with exactly 20,000 generated raw spans. Thirty
read triplets began while that job was queued/running; refresh took 26.4 s. The
three idle appends each committed exactly the added bytes and one new ordinal,
without replacing their edition. The generated source was restored byte-for-byte
after measurement. These append observations do not establish a production p95.

## Backfill tradeoff

| Matched archive | Reflect | AgentsView |
|---|---:|---:|
| Initial indexing | 157.5 s | 26.0 s |
| Additional database storage | 627 MiB | 292 MiB |
| Session-list p95 | 12.67 ms | 16.71 ms |
| Ten-message page p95 | 12.23 ms | 12.20 ms |
| Repeated lexical-search p95 | 166.06 ms | 6.12 ms |
| Repeated phrase-search p95 | 130.95 ms | 7.00 ms |

AgentsView's first uncached lexical and phrase requests took 438.3 ms and
396.8 ms respectively. Reflect's main indexing process peaked at 41.0 MiB RSS;
this excludes browser and API-server memory. No matching AgentsView memory or
substring measurement is available.

Reflect meets the indexed-read targets on this fixture. Initial indexing, storage
and repeated-search performance remain worse than AgentsView. This comparison
does not establish overall product superiority or engineering savings.

A same-store reader/writer contention check reproduced p95 reads of 1,125 ms with
200-record/2-MiB publication batches. The current 25-record/128-KiB batches reduced
that to 164.6 ms. Smaller commits trade indexing throughput for responsiveness.
They do not imply fewer tokens or lower provider cost.
The reviewed build's same-store reader p95 was 145.7 ms in a separate
30-sample run; its maximum individual publication was 152.1 ms. Earlier build
receipts are retained, including the 173.9 s index and 117.2 ms reader results;
variation between those runs is not a causal estimate of the review fixes.

## Correctness and limits

Coverage includes all six native projections, append/restart, partial tails,
compression, rewrite publication, malformed input, source rotation, stale
citations, byte limits, workspace isolation, redaction, revocation and retention.
Installed Chromium covers paging, search, links, mobile, escaped archive markup,
absent/corrupt analytics and stable conversations when analytics publishes.
Synthetic lifecycle checks keep both existing durable job queues paused on a
History-only startup, then resume them after explicit activation. They use inert
execution counters, not actual provider jobs. Future-dated records cannot bypass
retention, and content titles are omitted when no retained messages remain.
Additional checks exit a child process during an uncommitted batch and force
`SQLITE_FULL` with a per-database page limit. Both preserve the prior readable
revision and checkpoint; restart/retry restores every message exactly once.
The shared volume is never filled, so operating-system disk exhaustion remains
outside this check.

Review regressions cover oversized Gemini items/headers, native WAL changes
between OpenCode batches, replay of expired untimed records, and stale workspace
settings. Expiry keys retain conservative first-observed ages through replays and
tool-policy changes; full content revocation erases them. A native file disappearing
does not erase independently retained History; use retention or explicit revocation.

Final local source validation: 2,943 passed, 22 authenticated-agent tests skipped.
All 20 installed Chromium scenarios pass. Ruff, deterministic showcase, generated
dashboard parity, release notes and source/wheel/installed runtime parity pass.
Local validation is separate from remote CI and the outstanding real-content pilot.

The primary History reader is enabled for available native History workspaces.
Existing telemetry-only reports, static examples and legacy session links retain
their established reader. Removing that compatibility path is deferred until
the exact-workspace pilot establishes parity.

The bundled `reflect-history` skill is an authored retrieval reference. Its
packaging and interfaces are checked; automatic agent selection, adherence,
learned guidance and productivity impact remain unmeasured. Prior failed or
blocked value studies retain their original conclusions and budgets.
