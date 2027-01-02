# Engineering rollout for Reflect 0.9.8

The immediate goal is a reliable engineering beta. A developer should be able
to find an earlier ticket answer while a review starts and see which evidence
actually reached the task. Keep the
[original engineering benefit criteria](2026-12-25-value-and-release-readiness.md#task-5-documentation-and-release-gate)
and the [offline dataset plan](../../review-dataset.md#before-considering-company-training)
separate. Training and exporting sessions are outside this rollout.

## Local implementation

- Bind pilot approval to the procedure evidence visible at preview time.
  Test both stale clients and changes during authorization. A rejected attempt
  must consume zero budget. Preserve the existing ledger and completed reviews.
- Keep earlier-work searches off the History writer lock. Bound reply reads,
  preserve ordering, and skip excerpt rendering for availability. Check that
  revoking access during a search discards the result.
- Upgrade a populated History database from 6 to 7. Check receipt order,
  source checkpoints, query plans, write cost and two unchanged refreshes.
  See the [synthetic measurements](../../history-validation.md#recent-review-lookup-and-upgrade).
- Test packaged CLI, MCP, dashboard and upgrade behavior in an isolated
  installation. Keep generated pages identical. Check the changelog, release
  notes and branch privacy before publication.

## Local checkpoint on 2 January 2027

On macOS, the working tree based on `a0c1b04` passed 3,244 tests on each
of Python 3.12 and 3.13. Each run skipped 22 opt-in cases and produced two
warnings. Coverage on Python 3.12 was 89.91%. All 20 installed Chromium
tests passed. The source archive and wheel passed strict Twine checks,
and an isolated installation passed the History upgrade, permission
withdrawal, uninstall and reinstall checks. The live installation stayed
unchanged. The dataset and timing checks used synthetic inputs.

The published head of PR 75 was `70846a1`. Its Linux, lint, browser, smoke
and pages checks passed. Both macOS jobs were cancelled. The local changes
still need hosted checks on their own revision.

## Conditions for wider adoption

1. Verify the exact proposed revision on Linux and macOS for Python 3.12
   and 3.13. Record cancellations separately from failures. Recheck the
   packaged browser, smoke and packaging jobs on that revision.
2. On a consented pilot workspace, compare the same multi-turn sessions
   across the dashboard, CLI and MCP during refresh. Check tool order,
   parent navigation, Back, narrow screens, permission withdrawal and
   metadata-only projects. Keep private results local.
3. Pause expansion on lost receipts, stale access, silent replay, delayed
   hooks or misattributed review evidence. Follow the [upgrade and recovery
   guide](../../upgrading.md) before changing a persistent installation.
4. Report offered, used and independently checked work separately. Keep
   benefit and savings claims gated by the existing held-out comparison.
   A release decision requires its own review after merge.
