# Evaluate one review decision at a time

Can an agent predict that a proposed change will break a specific behavior?
For example, a reviewer asks whether a zero retry limit still disables retries.
The change replaces a falsy value with three. A test of that behavior passes
on the base revision and fails on the change. That pair supports a regression
label for the retry limit. It says nothing about the rest of the change.

## Try the synthetic example

From the checkout, run

```sh
poetry run reflect schema export --kind decisions --output review.schema.json
poetry run reflect schema validate-dataset docs/examples/review-decisions.json
```

The first command writes JSON Schema for the file format. Omitting `--kind`
keeps the existing event schema. The second checks the supplied file and
prints aggregate counts. It also enforces cross-record and time constraints
that JSON Schema alone cannot express. Neither command extracts sessions,
starts a model or sends examples to a provider.

The [four fictional examples](examples/review-decisions.json) use four
independent groups. The test split has one regression and one unknown outcome.
Only one test case has a usable label, so this fixture cannot establish model
quality. The command validates a single local JSON file up to 8 MiB and
10,000 examples. Splitting a file into chunks loses cross-file checks.

## Contract for `review-checks/v1`

| Field | Meaning | Who can see it during evaluation |
| --- | --- | --- |
| `input.request`, `input.context` | One question and the minimum redacted facts needed to answer it | Model |
| `input.available_at` | Latest time any input fact became available | Evaluator |
| `decision_at` | Time immediately before the decision | Evaluator |
| `id`, `group_id`, `change_id` | Opaque example, related work and logical change identities | Evaluator |
| `verification` | Independent paired check with an opaque receipt ID, completion time and two results, or null | Evaluator after prediction |
| `split`, `validation_start`, `test_start`, `as_of` | Frozen assignment, start of each held-out window and snapshot cutoff | Evaluator |

Use timezone-aware timestamps. Freeze the boundaries before inspecting results.
Training ends at the start of validation. Validation ends at the start of test.
Each boundary belongs to the new window. Test includes the snapshot instant.
The check must complete at or after the decision in the same window. Record
a late check as missing for that window. A future correction must never be
copied into the decision context.

Assign a group to the full work lineage, including retries, forks, child agents
and related conversations. Keep the logical change stable across rebases,
cherry-picks and squash merges. Quarantine groups that straddle a boundary
and count them separately. Never move later evidence into an earlier window.
The validator rejects groups or changes that span splits, reused receipt or
example IDs, and repeated request/context pairs after Unicode, case and
whitespace normalization. Similar wording and undisclosed relationships
still require source review.

| Same independent check on base and candidate | Derived label |
| --- | --- |
| Pass, fail | `regression` |
| Pass, pass | `check_passed` |
| Base failed, or no comparable pair | `unknown` |

Keep the same invariant, test version and environment on both revisions.
Treat flaky tests, setup failures, missing revisions and incomparable checks
as missing pairs. Agent statements, merges and approvals alone cannot provide
these labels. The validator cannot verify the underlying receipt, detect all
sensitive content, confirm time provenance or grant consent.

## Before considering company training

1. Get separate, revocable approval for the purpose, workspaces and retention.
   Existing History or inference consent is insufficient. Keep an access-controlled
   local mapping from opaque IDs to source revisions, permissions and deletion
   requests. Exclude credentials, personal data, raw transcripts, local paths,
   unrelated tool results and private reasoning. Validate redaction separately.
2. Freeze an evaluation set first. Track eligible, excluded, unknown and scored
   decisions by workflow and provider. Keep unknowns in coverage counts and
   exclude them from supervised targets and binary accuracy. Record abstentions
   from the model separately. Decline a comparison with missing classes or
   too few independent groups for a useful interval.
3. Compare the same model unaided and with permitted earlier context on the
   same decisions. Restrict retrieval to information available before each
   decision and keep held-out answers out of the index. Tune thresholds on
   validation only. Compare paired regression recall, precision, false alarms,
   abstentions and latency. Resample whole groups for uncertainty estimates.
4. Consider fine-tuning only after measuring a persistent gap. Use only
   separately authorized, verified training rows, projecting the two input
   fields and derived target. Freeze the checkpoint before testing. Keep test
   data out of prompts, model selection and training. Track deletion through
   derived files and checkpoints before introducing any training pipeline.

For the review procedure, see [Project Knowledge](project-knowledge.md).
The [engineering rollout](superpowers/plans/2027-01-02-engineering-readiness.md)
is independent of that research decision.
