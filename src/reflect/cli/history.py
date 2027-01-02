"""History terminal adapter; all reads use the same authenticated local service."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep

import click

from reflect.cli.backend import request
from reflect.cli.common import REFLECT_HOME, echo_json


def scope_options(fn):
    return click.option("--db-path", type=Path, default=REFLECT_HOME / "state" / "reflect.db")(
        click.option("--workspace", "--project-root", type=Path, default=Path.cwd)(fn))


def send(db_path, workspace, resource, *, method="GET", **params):
    arguments = {"workspace": str(workspace.expanduser().resolve()), **{k: v for k, v in params.items() if v is not None}}
    return request(db_path, method, "/api/history/" + resource, history_only=True,
                   **({"params": arguments} if method == "GET" else {"body": arguments}))


@click.group()
def history():
    """Find source-backed local conversations without waiting for analytics."""


@history.command()
@scope_options
def status(db_path, workspace):
    """Inspect indexing, freshness, consent and scope coverage."""
    echo_json(send(db_path, workspace, "status"))


@history.command()
@scope_options
@click.option("--include-content/--no-content", default=False)
@click.option("--include-tools/--no-tools", default=False)
@click.option("--retention-days", type=click.IntRange(1, 3650), default=90)
def configure(db_path, workspace, include_content, include_tools, retention_days):
    """Replace this workspace's History consent; omission revokes content."""
    echo_json(send(db_path, workspace, "configure", method="POST", include_content=include_content,
                   include_tools=include_tools, retention_days=retention_days))


@history.command()
@scope_options
@click.option("--wait/--no-wait", default=False)
@click.option("--timeout", type=click.IntRange(1, 600), default=60)
def sync(db_path, workspace, wait, timeout):
    """Queue independent incremental indexing, optionally wait for the backlog."""
    result = send(db_path, workspace, "sync", method="POST")
    deadline = monotonic() + timeout
    while wait:
        result = send(db_path, workspace, "status")
        if not result.get("sync_requested") and not result.get("backlog") and not result.get('indexing') and not result.get('scanning'):
            break
        if monotonic() >= deadline:
            raise click.ClickException("History is still indexing; inspect reflect history status.")
        sleep(0.2)
    echo_json(result)


@history.command()
@scope_options
@click.option("--period", type=click.Choice(["day", "week", "month", "all"]), default="all")
@click.option("--agent")
@click.option("--parent-id")
@click.option("--limit", type=click.IntRange(1, 200), default=100)
@click.option("--offset", type=click.IntRange(min=0), default=0)
def sessions(db_path, workspace, period, agent, parent_id, limit, offset):
    """List lightweight sessions. Missing native times remain unavailable."""
    since = None if period == "all" else (datetime.now(UTC) - timedelta(days={"day": 1, "week": 7, "month": 30}[period])).isoformat()
    echo_json(send(db_path, workspace, "sessions", since=since, agent=agent, parent_id=parent_id, limit=limit, offset=offset))


@history.command()
@scope_options
@click.argument("query")
@click.option("--mode", type=click.Choice(["lexical", "phrase", "substring"]), default="lexical")
@click.option("--match-mode", type=click.Choice(["all_terms", "any_terms"]), default="all_terms")
@click.option("--agent")
@click.option("--role", type=click.Choice(["user", "assistant", "tool"]))
@click.option("--tool")
@click.option("--since")
@click.option("--until")
@click.option("--session-id")
@click.option("--parent-id")
@click.option("--limit", type=click.IntRange(1, 100), default=10)
@click.option("--offset", type=click.IntRange(min=0), default=0)
@click.option("--max-bytes", type=click.IntRange(2048, 262144), default=65536)
def search(db_path, workspace, query, **options):
    """Search redacted messages; exact substring mode requires 3+ characters."""
    echo_json(send(db_path, workspace, "search", query=query, **options))


@history.command()
@scope_options
@click.argument("session_id")
@click.option("--revision")
@click.option("--ordinal", type=click.IntRange(min=0))
def earlier(db_path, workspace, session_id, revision, ordinal):
    """Find earlier exchanges for tickets mentioned in a session or one user message."""
    echo_json(send(db_path, workspace, "earlier", session_id=session_id, revision=revision, ordinal=ordinal))


@history.command()
@scope_options
@click.argument("session_id")
@click.option("--revision")
@click.option("--around", type=click.IntRange(min=0))
@click.option("--before", type=click.IntRange(0, 100), default=8)
@click.option("--after", type=click.IntRange(0, 100), default=8)
@click.option("--offset", type=click.IntRange(min=0), default=0)
@click.option("--limit", type=click.IntRange(1, 200), default=100)
@click.option("--max-bytes", type=click.IntRange(2048, 262144), default=131072)
def messages(db_path, workspace, session_id, **options):
    """Read a bounded message window; stale revision references fail explicitly."""
    echo_json(send(db_path, workspace, "messages", session_id=session_id, **options))


@history.command()
@scope_options
@click.argument("query")
@click.option("--max-bytes", type=click.IntRange(8192, 262144), default=65536)
def context(db_path, workspace, query, max_bytes):
    """Retrieve cited windows from up to five sessions without a model call."""
    echo_json(send(db_path, workspace, "context", query=query, max_bytes=max_bytes))
