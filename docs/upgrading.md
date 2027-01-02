# Upgrading Reflect to 0.9.8

This release pairs the CLI, dashboard and MCP server with **backend API 19**.
Update them together. History content indexing, Review Agent enrollment and
model-backed Intent analysis are separate workspace choices. You can try
[earlier ticket lookup](history.md#continue-work-on-a-ticket) without enrolling
in Review or enabling a model.

## Update the existing installation

1. Run `reflect server status`. Note the database, port and refresh setting.
   Let any running refresh or analysis finish. If you need a rollback option,
   keep a private backup of your state with writers stopped. Database upgrades
   are one-way.
2. Stop the old report server with `reflect server stop`. If a service manager
   owns it, use that manager for the restart. Keep any custom database and port
   options before the subcommand.
3. Once the release is published, update with the tool that owns your install.
   You can also rerun the [installer](../README.md#quick-start), which detects
   that owner and preserves setup.

   | Installation | Update command |
   |---|---|
   | pipx | `reflect update --apply` upgrades Reflect with its bundled hooks and checks who owns `otel-hook`. |
   | uv tool | `uv tool upgrade o11y-reflect` |
   | Dedicated Python environment | Run `python -m pip install --upgrade o11y-reflect` inside that environment. |

4. Run `reflect doctor`. If it reports stale hook or skill copies, review the
   affected integrations and run `reflect setup` to refresh them. Preserve any
   local skill edits before replacing them.
5. Start the server with the same settings. Use `reflect server --refresh start`
   for automatic refresh or `reflect server start` for a snapshot-only server.
   Reload open dashboards and reconnect agent clients so they start a new
   `reflect-mcp` process.

## Verify the installation

From the repository root, run these checks against the same database.

```sh
reflect server status
reflect doctor mcp
reflect history status
reflect history sessions --period week
```

- The MCP probe should report `backend` as `ready`, `api_version` as `19`
  and include `reflect_earlier_work` in `tools`. It checks a fresh process.
  If an open editor still lacks the tool, reconnect it and check which
  executable its configuration resolves.
- If the probe reports an incompatible server, compare the database path
  and launch settings before restarting. Custom HTTP clients can check
  `GET /api/backend` and send `X-Reflect-API-Version: 19` on versioned requests.
- History starts with metadata only for new workspaces. Check the selected
  workspace and its existing policy before [enabling content](history.md#start-with-one-workspace).
  History can serve conversations while the analytics publication is pending.
- After publication, `reflect agents recent` shows linked review tasks in the
  workspace. An empty list can mean no enrollment, no matching tasks or pending
  links. See [how to read review evidence](project-knowledge.md#did-reflect-help).

## What changes on the first refresh

For older stores, Reflect applies the pending migrations through analysis
schema 76 and History schema 7. The refresh can repair saved project assignments
and revisit sessions with missing task links. History adds an index for recent
review receipts without reindexing conversations. It preserves prior receipts
and leaves historical offers unknown. Allow the
refresh to publish before comparing counts. You can inspect progress with
`reflect jobs list` for queued work.

The bundled `reflect-history` reference has changed. A [native evaluation](evaluation.md)
that pinned the previous reference may stop before a paid start. Preserve the
original results and create a new plan if you want to test the new reference.
An earlier ticket match does not award Impact credit or install guidance.
