---
name: reflect-skills
description: Use when the user wants to inventory, inspect, discover, version, apply, or roll back reusable skills derived from AI coding sessions.
---

# reflect-skills

Use the Skills v2 registry as the durable source of truth for reusable behavior. A skill has a stable identity, version history, evidence links, installation state, and observed usage. Agent-assisted discovery creates pending versions; it does not install them.

## Usage

```bash
reflect skills                         # list the current registry without reconciling sources
reflect skills sync                    # reconcile files, drafts, usage, and measurements
reflect skills sync --path .agents/skills # include another skill root in reconciliation
reflect skills show <skill-id>         # inspect versions, evidence, installs, and usage
reflect skills harnesses --json       # available authoring CLIs for this project
reflect skills discover --period week  # ask an agent to discover skill drafts from recent sessions
reflect skills discover --refresh      # refresh SQL graph evidence before discovery
reflect skills discover --agent codex  # choose the authoring agent CLI
reflect skills preview <skill-id>       # inspect the target file and diff
reflect skills apply <skill-id>         # explicitly install a reviewed pending version
reflect skills rollback <skill-id>      # restore the prior repo-local file state
```

Use `reflect loops` separately to inspect repeated behavior. A loop does not become a workflow or skill automatically. When the operator selects a useful loop, `reflect loops build <loop-id> --agent <name>` asks the agent to author exactly one pending workflow packaged as a skill, with explicit state, iteration, exit, recovery, verification, and handoff contracts.

## Discovery flow

1. Select sessions in the requested project and time range from the published snapshot.
2. Rank verified procedures and concrete examples using captured operations and their ontology graph relationships. A single session can support a draft for review.
3. Remove evidence covered by existing drafts and installations. Send the selected author at most 16,000 bytes of evidence and instructions when new examples qualify.
4. Validate the returned definitions and their citations against the exact evidence supplied to the author.
5. Store each valid new draft as a pending skill version with source-agent and source-session evidence.
6. Report the stable skill ID for `reflect skills show <skill-id>`.

Nothing is installed automatically. Never run `reflect skills apply` without explicit operator approval.

Plain `reflect skills` and `reflect skills show` are query-only. File edits,
new installations, missing files, workflow drafts, observed uses, and
measurements become new registry revisions only when `reflect skills sync` is
run. Discovery reads the completed snapshot. A missing or older-schema snapshot queues preparation before authoring. Use `--refresh` to request fresh telemetry explicitly.

## Options for discovery

| Flag | Default | Description |
|------|---------|-------------|
| `--agent` | Project preference or interactive selection | Override the authoring CLI for one run. Scripts can omit it when a preference or a single available CLI resolves the choice. |
| `--yes` / `-y` | off | Accepted for scripts. Valid drafts are saved pending review by default |
| `--period day|week|month|all` | `week` | Session evidence range |
| `--demo` | off | Use bundled sample telemetry |
| `--refresh` | off | Explicitly prepare current SQL graph evidence before discovery |

The dashboard exposes the same job under **Skills → Discover skills**. A single-session draft links to its concrete example. Verified procedures require independent checked sessions. Use `reflect skills dismiss <skill-id>` to set aside a suggestion.
