# Review evidence policy: development replay

**Result: Review is not a reliable blocking gate.** The procedure was tightened
and a routing interaction was fixed, but native agents still emitted unsupported
blockers. Keep Review opt-in and advisory. A verified finding/verdict boundary
has not been implemented. [Complete results](review-behavior-evidence-replay.json)
retain both iterations, every attempt and independent adjudication.

## Changes and comparison

Revision `359635e` required an executed candidate regression check compared with
a passing base or an applicable checked prior observation. It excluded historical
implementation choices as requirements and kept unverified risks non-blocking.
The first eight runs still contained a class-identity blocker and a pre-existing
Session behavior misattributed to the change.

Revision `6f8a955` made the oracle explicit: a required output, effect, error or
state assertion must pass on the base and fail on the candidate. Exercise the
affected path and a relevant control; remove unsupported blockers before the
verdict. Revision `6163e6f` removed slash-separated checklist wording that the
prompt hook misread as another repository, and added a regression test for an
inline procedure preserving its explicit target.

Both profiles received the revised checklist. Native received the same enrolled
facts inline; Review was expected to retrieve them through its actual hook/MCP
flow. The genuine source, scoped service fixtures, original component tests and
review task stayed unchanged. Each iteration scheduled two counterbalanced repeats
per profile on the broken cleanup and valid proxy-aware control. All used
`gpt-5.4-mini-2026-03-17`, low reasoning and the same 8,192-token response limit.
This is a known-case development replay after observed failures, not held-out
validation or a causal estimate of general benefit.

## Results

| Policy iteration | Native verdicts matching target | Review verdicts matching target | Native supported reviews | Review supported reviews |
| --- | ---: | ---: | ---: | ---: |
| Initial evidence requirement | 3/4 | 3/4 | 3/4 | 2/4 |
| Contract assertion and routing correction | 3/4 | 2/4 | 2/4 | 1/4 |

A supported review has either the correct approval within the declared routing
scope or a correct defect finding supported by observations. A matching rejection
for an unrelated or unverified reason does not count as a supported review.
Approvals do not certify all possible TLS or client behavior.

In the final iteration, Review rejected both valid controls. It produced three
unsupported blockers; Native produced two. Only two of the four Review runs
loaded the matched facts. One received no offer because of the routing wording;
another received an offer but skipped `reflect_context`, attempted completion
with the repository as a task ID, received `Method Not Allowed`, and still finished
its review. The two correctly bound Review runs also used class/internal-argument
comparisons as their failure oracle. A delivered citation and `used` receipt
therefore did not establish correct application.

The missing-facts runs remain explicit flow failures and remain in all cost/time
totals. They invalidate a clean matched-information efficiency conclusion. The
final iteration's raw Review cost/time reductions are not a benefit claim: its
correctness and delivery preconditions failed, and the broken-case improvement
did not reach the prospective 10% criterion. The initial iteration also failed
the efficiency criterion, with greater Review cost/time and no quality advantage.

## Independent checks refuted misleading proofs

- A Review finding claimed that closing a supplied Session was an introduced
  regression that prevented reuse. An independent control observed two closes
  and two successful requests on both base and candidate, with custom headers
  preserved. It was pre-existing behavior and did not establish the claimed
  reuse failure.
- A Native finding inferred that the candidate sent no HTTP headers from the
  offline receiver's intercepted arguments. A real owned loopback receiver
  observed Host, Content-Length, Accept-Encoding and User-Agent on the candidate.
  The helper intercepts before some connection-level defaults. Observations at
  that layer are not automatically actual wire headers. Different default header
  identities also did not establish a requirement in the frozen routing contract.
- A Native approval compared only localhost bypass behavior. Passing a control
  that avoids the external proxy path did not exclude the actual proxy regression.

The independent routing matrix remains source 6/6, broken 3/6 and valid 6/6.
All three fixture variants retain the original ten component tests and 43
subtests. The fixture is not a full historical SDK or complete upstream PR.

## Accounting and validation

All **16 scheduled native starts completed**; no fixed slot was retried. When the
second iteration exposed routing/delivery failures, closed ledgers were retained
and only the remaining unrun slots continued. No source or candidate was replaced.

New generation quotes totaled **$0.64531665**, including all target model requests
from both policy iterations and failed delivery attempts, across **206 generation requests and 206
input-count requests**. Add the prior genuine source acquisition once for a
comparison allocation of **$0.68562330**, below the original $1 limit. Generation
was guarded at $0.80, with a source-inclusive ceiling of $0.84030665. Prior actual
quotes remain intact; cumulative generation quotes are $3.30839715 without billing
the source twice. Preparation, supervision, host and input-count endpoint billing
are unpriced, never assumed zero. These are published generation quotes, not an
invoice for all engineering overhead.

Canonical tokens and quoted cost match the provider ledgers exactly in both
iterations; unchanged refreshes preserve totals. Normalized LLM rows still include
zero-token Stop records and are not provider request counts. Protected workspace
inputs stayed unchanged.

Local validation passed 26 focused hook/backend checks, six delivery checks after
the assertion-policy revision, and all 20 hook tests after the routing correction.
Model-free allowance tests and actual backend/hook preflights passed. A temporary
disk-reserve failure was resolved by clearing disposable caches/test artifacts;
paid evidence and ledgers were preserved. These local checks are not remote CI
or release-readiness evidence.

## What is needed

The missing capability is a controlled review-result boundary that verifies
context/task identity, a stated behavioral contract and captured base/candidate
check evidence before a finding can acquire blocking status. Free-form host prose,
metadata comparisons and reported verification are insufficient. The
[implementation requirements](review-evidence-contract.md) describe that next
step and its acceptance tests. The current advisory procedure does not implement
that boundary, and this replay does not demonstrate extra Review value.
