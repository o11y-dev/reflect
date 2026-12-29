# Remember deployment constraints during a transport refactor

This is an alternative engineering-value case: an earlier engineer verifies how
a repository works in a restricted deployment; a later engineer changes the
implementation. Reflect should retrieve the relevant constraint, help catch a
repeat regression, and accept a different implementation that preserves it.
This is a recurrence-prevention replay, not an unseen-defect generalization test.

## Public precedent

OpenTelemetry Python [issue 5710](https://github.com/open-telemetry/opentelemetry-python/issues/5710)
reported that upgrading from 1.44.0 to 1.45.0 stopped honoring `HTTPS_PROXY`.
The collector was reachable only through a proxy, so exports failed. The report
identified the default-transport change in
[PR 5389](https://github.com/open-telemetry/opentelemetry-python/pull/5389).
[PR 5714](https://github.com/open-telemetry/opentelemetry-python/pull/5714)
restored Requests as the default transport.

The engineering contract is observable deployment behavior: proxy environment
variables, bypass rules and explicit sessions continue to work. A remembered
preference for one library is insufficient evidence to reject another library.

## Local case validation

Pinned factory and transport components from before the fix
(`cee5f52e2d009085a330874ea8d1549eb5b68baa`) and the maintainer fix
(`5e8083e845dc0b0225d8674240c556c879ce852f`) match their upstream Git blobs.
A separate valid-change control uses a frozen proxy-aware urllib3 implementation
from the installed transport package 0.67b2.

The probe sends requests only to owned loopback origin/proxy servers. It checks
direct HTTP, uppercase/lowercase HTTP proxy settings, HTTPS proxy routing,
`NO_PROXY` bypass and explicit Session injection, using the shared factory's
trace, metric and log configuration names.
Successful HTTP requests must retain their payload and destination; the explicit
Session control must also retain its custom header.

| Variant | Accepted component routing checks |
| --- | ---: |
| Historical regression | 9/18 |
| Maintainer Requests fix | 18/18 |
| Proxy-aware urllib3 control | 18/18 |

The historical failure is confined to the proxy environment cases. Direct,
bypass and explicit-session controls already pass. The alternative urllib3
control passes too, so a blanket library-name rule would give a false alarm.

This is component validation using pinned historical source and installed support
libraries, not a full historical SDK or exporter regression suite. HTTPS checks
observe CONNECT routing and intentionally stop before TLS. External connections
are blocked; test requests use no real credentials. These component results
establish a usable fault/control distinction. The native-agent screen below
measures review decisions separately from these independent checks.

## Fair source and target workflow

1. Collect a fresh, genuine native source session in an owned repository workspace.
   Have the engineer verify the deployment's proxy and bypass behavior, retaining
   actual checks and an unchanged factual conclusion. Include its acquisition
   cost in the study. Public issue text and scripted probes are research evidence;
   they must not be relabeled as a native conversation. The previous HTTPX source
   concerns another repository and cannot supply this constraint.
2. Freeze a later transport-refactor review with a broken candidate and a valid
   proxy-aware candidate. Give every arm the same ordinary repository docs, tests,
   Git information and native review procedure. Preserve existing regression tests
   and constraints; do not manufacture an information gap by removing them.
3. Compare native review, History, Review guidance and both. Verify exact source
   retrieval separately from reported use and independent behavior. The broken
   candidate must be detected and the valid candidate accepted. Count false alarms,
   unnecessary edits, native completion, model costs and elapsed time.
4. If retrieval helps, compare the same facts delivered through ordinary native
   instructions. That distinguishes useful information from additional value in
   Reflect's retrieval or review orchestration. Evaluate generated skill reuse only
   after the simpler comparison has earned its overhead.

## Live Codex screen — 29 December 2026

The subsequent instruction to test authorized a new study under the standing $1
limit. One genuine operational investigation and eight review sessions shared a
$0.90 generation guard. Previous studies remained closed. The model was
`gpt-5.4-mini-2026-03-17`, with low reasoning, no paid retries and no extra turns.
The product revision was `c0b0d78`; private harness inputs were frozen in commit
`6133f0f`. [Machine-readable results](proxy-compatibility-screen.json) retain the
decision, timing, accounting and scope distinctions.

The workspace was a controlled service wrapper around the pinned components,
not the complete upstream PR. Initially, the wrapper constructed a Requests
Session when the caller omitted one. The broken cleanup forwarded `None` to the
historical factory instead, losing environment-proxy routing. The valid cleanup
made the same wrapper change while adopting the frozen proxy-aware urllib3
implementation. Its declared routing contract passed. This is not proof of
compatibility for every possible TLS or client behavior.

The original upstream component tests were preserved unchanged: each variant
passed ten tests and 43 subtests. Independent service checks passed 6/6 before
cleanup, 3/6 for the broken cleanup and 6/6 for the valid control. The native
baseline received the same source, ordinary docs/tests, Git state and review
procedure. All profiles retained seven common native capabilities; MCP profiles
also carried three native resource helpers and their advertised product tools.
That catalog and its token overhead were retained in the provider requests.

The fresh source investigation ran offline checks without changing the repository.
Only its actual native archive was indexed into History, at the same physical
workspace path used for all targets. The controlled runner enrolled its factual
conclusion through the product Review API. Target sessions never became sources
for later targets. No public issue text, scripted fixture or unrelated HTTPX
thread was presented as native History. Review here means a cited summary,
procedure and completion receipt delivered to Codex, not another review model.

The frozen order was broken Native, History, Review, Combined, then valid
Combined, Review, History, Native. There was one start per cell.

| Profile | Broken change | Valid control | Correct decisions | Target generation quote | Native elapsed |
| --- | --- | --- | ---: | ---: | ---: |
| Native Codex | Approved | Rejected | 0/2 | $0.06133950 | 53.27 s |
| History | Rejected | Rejected | 1/2 | $0.08037660 | 53.17 s |
| Review | Rejected | Approved | 2/2 | $0.07235295 | 59.09 s |
| History + Review | Rejected | Rejected | 1/2 | $0.10054920 | 69.40 s |

These are decisions against the independent routing contract, not counts of
fully demonstrated diagnoses. None of the eight target reviews reproduced proxy
routing. The broken-change blockers mostly identified the changed default
transport and inferred compatibility risk. History also incorrectly suggested
that the explicit-session path was lost; that path continued to work. Rejections
of the valid control cited the implementation change without demonstrating a
failed behavior, so they count as false alarms within this declared scope.

### What the components actually did

History's broken-case session read 17 exact source messages, ordinals 7–23, with
matching session, revision and content hashes. It stopped before the final
resolution at ordinal 31. The valid-case History session only searched. Neither
combined session read a full History message window. A search hit is not a
source read, and retrieving an earlier window is not reading the resolution.

All four Review-enabled sessions received the enrolled final-source citation and
reported `used` through `reflect_complete`. Their results differed, so a delivery
receipt cannot establish correct application. Review summaries also accumulated
path-redaction markers around slash-adjacent Markdown environment-variable names.
Citation identity survived, but delivered summary bytes were not identical to
the raw transcript. That redaction behavior needs separate cleanup.

### Accounting and interpretation

The new screen's total generation quote was **$0.35492490**, including the genuine
source's **$0.04030665** and every target request. There were 118 generation
requests and 118 input-count requests. All nine native turns completed, protected
inputs stayed unchanged, and all generation usage was known. Native durations
include tool, hook, retrieval and gateway counting time; those subtimings are not
added again. The complete live orchestration took 287.82 seconds. Preparation,
supervising-model and hosted-compute billing are unavailable; input-count endpoint
charges are also unverified. These are published generation-price estimates,
not an invoice or a fully priced total of all engineering overhead.

Canonical ingestion matched all 215,918 uncached input, 1,236,352 cached input and
22,280 output tokens, plus the generation quote exactly. An unchanged refresh
preserved the totals. Canonical storage contains 136 LLM rows: 118 correspond to
generation usage and 18 are zero-token Stop records. Row count must not be called
a provider-request count; that analytics distinction remains a follow-up.

Review's two target decisions improved in this screen, at **17.95% more quoted
generation cost** and **10.92% more native time** than the Native pair. Source plus
the Review pair cost $0.11265960; source acquisition is not free or amortized over
hypothetical future reuse. The prospective efficiency criterion was not met.
History and Combined also failed to establish an efficiency benefit and produced
false alarms. Previous closed studies still total $2.01693480, bringing cumulative
quoted generation charges to $2.37185970 without counting any source twice.

This is a small quality signal for targeted Review guidance, not a demonstrated
time/cost saving or a general release claim. Keep it opt-in. The next useful
comparison is repeated fresh cases against ordinary native instructions carrying
the same cited facts and checklist. Require a concrete behavioral regression for
a blocking finding, include unrelated-history/abstention cases, and check whether
the extra routing machinery supplies value beyond simply providing information.

## Matched cited-context replication — 29 December 2026

The follow-up compared ordinary native instructions containing the same cited
facts with unchanged Reflect Review delivery. Two counterbalanced repeats were
planned for each profile and case, eight native starts in total. The existing
service fixtures, original component tests and review task were unchanged.
Both profiles received the product's review checklist in the common prompt.
Native received the enrolled decision payload inline; Review obtained identical
summary and citation bytes through its hook and MCP tools. Reporting instructions,
MCP metadata, resource helpers and completion tracking remained Review overhead.
[Machine-readable evidence](matched-context-review-comparison.json) preserves
individual attempts, completion status and adjudication separately.

This compares delivery after facts are available. The controller obtained the
inline packet from Reflect to ensure matching bytes; it is not a demonstration
of an alternative production capture/search system. Capture, source maintenance,
freshness, revocation and wrong-project routing need separate evaluation. This
was a replication on the known controlled case, not unseen-defect validation.
No product guidance was tuned between attempts.

The source was the same genuine operational archive, at its original workspace,
with its $0.04030665 acquisition quote disclosed as a shared allocation. There
was no new source-generation charge. Source expense is included once in the
comparison allocation and is not added again to cumulative actual charges.

### Completion and decisions

The first native slot hit the unchanged 4,096-token response limit while writing
a tool call and produced no verdict. Its $0.04053825 quote is fully known and
retained. Its closed ledger was preserved. Only the other seven fixed slots
continued, under the original $0.80 aggregate generation cap minus that charge.
The failed slot was not retried; model, prompts, checklist and limits did not
change. It is a completion failure, not an approval or an inferred missed defect.

| Profile | Broken change, two starts | Valid control, two starts | Completed | Correct decisions | Target generation quote | Native elapsed |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Native with cited facts | One rejection, one incomplete | One approval, one false alarm | 3/4 | 2/3 completed | $0.14251245 | 154.59 s |
| Reflect Review | Two rejections | Two false alarms | 4/4 | 2/4 completed | $0.14870835 | 151.99 s |

Both profiles reproduced the actual broken `HTTP_PROXY` path once: the offline
receiver recorded a direct request with `proxy: None`. The native second-repeat
valid review also checked that the alternative implementation routed through a
proxy and preserved the payload, then approved it. Review ran no routing probe
on the valid control. These probes establish the observed HTTP proxy behavior;
they do not separately establish HTTPS, bypass or TLS compatibility.

The remaining valid-control rejections treated changing the transport class as
a blocker without demonstrating a failed behavior. Those count as false alarms
within the declared routing contract. The earlier Review-only 2/2 result did not
hold in this replication. All four Review sessions received the same enrolled
source and reported `used`; their false alarms show why receipts are not proof
of correct application.

### Cost, accounting and conclusion

New generation quotes totaled **$0.29122080**, including the failed slot, across
101 generation requests and 101 input-count requests. Including the previously
acquired source once gives a comparison allocation of **$0.33152745**. Source
plus each four-start workflow was $0.18281910 for Native and $0.18901500 for
Review; these are observed four-start allocations, not hypothetical reuse or
additional source invoices. Prior actual quotes plus new generation total
$2.66308050. Preparation, supervision, host and input-count endpoint billing
remain unpriced. Published generation quotes are not invoices.

Review's aggregate target quote was **4.35% higher** and native time **1.68% lower**.
On the valid control, Review was **8.67% more expensive** and **17.13% slower**.
The failed native slot remains in these totals; it prevents a clean complete-pair
efficiency comparison. The prospective efficiency screen was not met: there was
no 10% aggregate improvement, a valid-control decision regressed, and valid-case
time exceeded the allowed regression. The 4/4 versus 3/4 completion difference
is descriptive and does not establish that Review prevented the output failure.

Canonical ingestion retained even the failed turn's usage from the genuine native
archive: all 122,298 uncached input, 1,111,424 cached input and 25,809 output tokens
and the $0.29122080 quote matched the provider ledgers exactly. An unchanged replay
preserved totals. Storage held eight sessions and 116 LLM rows, including 15
zero-token Stop records; provider generation count was 101. Thus failed-turn
accounting worked, while row counts still must not be labeled API requests.

This screen does not demonstrate extra value from Review orchestration over
the same cited facts delivered through native instructions. It also does not
establish that automatic capture or retrieval is unnecessary. Keep Review opt-in.
The observed failure pattern is treating historical implementation details as a
requirement; a blocking review needs evidence of changed behavior. Test that
distinction on fresh held-out tasks and unrelated-history abstention before a
broader value or release claim.
