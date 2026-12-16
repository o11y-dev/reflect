# Recorded evaluation results

Reflect has not demonstrated a reliable engineering time or cost benefit. This record preserves the unsuccessful pilot and the limits of later readiness checks; subsequent implementation changes do not change those measurements or their original criteria.

## Public Requests pilot

The API harness completed two source tasks and two paired target cases, for six model starts and 37 unique responses. All six submissions passed their final regression and independent related checks: 1,578 passing test executions, with upstream skips retained. Protected-file guards passed. This was an API-harness experiment, separate from native Codex/MCP delivery.

The targets were [delegated stream redirects](https://github.com/psf/requests/pull/7433) and [temporary-file multipart upload](https://github.com/psf/requests/pull/7502). Both arms received the same task, tools, source permissions and regression tests; maintainer fixes stayed outside agent access. Public-model memorization was uncontrolled, and this was not an official SWE-bench evaluation.

| Target | Baseline tokens | Memory-arm tokens | Baseline seconds | Memory-arm seconds | Facts delivered |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stream redirect | 13,264 | 13,401 | 15.359 | 14.382 | 0 |
| Multipart upload | 7,186 | 7,529 | 14.002 | 13.554 | 0 |
| Aggregate | 20,450 | 20,930 | 29.361 | 27.935 | 0 |

The frozen rule required both pairs and the aggregate to improve at least 10% in the same elapsed-time or total-token metric while preserving correctness. It failed: aggregate token usage increased 2.35%, while aggregate elapsed time decreased 4.85%. Neither memory arm received a fact, so timing differences cannot be attributed to Reflect. Token usage is not dollar cost; verified prices were unavailable.

The source observations covered nine successful file operations in `src/requests/utils.py` and `src/requests/compat.py`. Both targets required `src/requests/models.py`, which neither source task observed. Retrieval correctly returned nothing. Scripted positive controls had visited that file, but their observations were isolated from the paid pilot. No facts were added to repair the result and no model call was repeated.

The source tasks consumed 50,131 tokens and 45.715 measured seconds. All six starts consumed 91,511 tokens in total. Source work also completed useful tasks, so its entire runtime is not a measured incremental learning-only cost. Observation serialization was not separately timed. Each memory target included indexing and retrieval, approximately 0.445 and 0.478 seconds respectively. Whole-cycle savings were not established.

## Native feasibility and implementation checks

A later one-start native Codex feasibility probe was provider-rejected before tool execution or task edits. Independent acceptance did not run; generic unsuccessful-attempt flags do not mean an oracle rejected a repair. Provider request count, token usage and USD are unknown. The consumed scope was not retried, and no fallback, authoring or deployment followed.

That retained failure exposed a reporting bug: native `task_complete.error` was discarded and the session appeared successful. Commit `db3bceb` preserves bounded error metadata and repairs retained Codex projections on refresh. Separate offline replays report the actual failure; they do not establish successful native engineering work.

Commit `fe347b5` shares publication freshness checks across CLI/API preflight and paired runs. Stale or missing revisions clear references and block comparison, including declared empty-context-overhead controls. Paired checks still validate the exact reviewed version and recheck before guided execution. Availability is a point-in-time inspection with unassessed applicability, not authorization or proof of selection or delivery.

Runtime validation at `fe347b5` recorded **2,762 passed / 22 authenticated-agent skips**. Source, wheel and installed runtime matched across 325 packaged files; Ruff, release-note generation, whitespace and generated dashboard parity passed. These local and scripted checks establish implementation behavior. They do not establish model reasoning quality, semantic skill selection or productivity gains.

The value goal is blocked and unproven. It still requires two successive actual learning/reuse cycles, independent relevant/irrelevant/conflicting/stale/no-match checks, and two separate frozen realistic held-out sets each achieving at least 10% improvement in the same predeclared elapsed-time or verified-priced-cost metric without reduced correctness. Learning, consolidation, indexing, retrieval, inspection and execution overhead and all failures must count. A new live experiment requires a fresh bounded approved scope and an eligible provider configuration; this record grants no execution or deployment approval.

## Retained evidence identifiers

Full private traces and exact case/runtime inputs remain in the local experiment archives. These SHA-256 identifiers bind the Requests summary to its retained evidence; they do not make the private artifacts available from this repository.

| Artifact | SHA-256 |
| --- | --- |
| Measurements | `39f800cd6e09e3e1f10bef7786e2a0947de24dd6e7ad97a28cd706170e9cb0d7` |
| Result attestation | `de6bf6cad7fe24d7ebe364f3ec4e345a1242b172c987bff7d247042907cdfb64` |
| Input freeze | `aaf7dbf68c09d683c96f39d98ed16a8ff24104a8cb581f3891b4d6437617a4ff` |
| Runtime/case archive | `925c3713e93e2785b9797004da0fee30f747a66aaeef4a3082e106e1e8797b4f` |

See [evaluation behavior and limits](evaluation.md) for the implementation contracts.
