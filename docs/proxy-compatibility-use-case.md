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
are blocked; test requests use no real credentials. No paid agent has attempted
this case. These results establish a usable fault/control distinction, not a
Reflect productivity benefit.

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

Source acquisition, full native case preparation, normal repository checks,
independent acceptance, final instructions and the spending scope remain to be
frozen. Existing budgets stay closed. No prior result or expense is discarded,
and no new paid run is authorized by this case selection.
