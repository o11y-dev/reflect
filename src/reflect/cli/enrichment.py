from pathlib import Path

import click

from reflect.cli.backend import request, submit
from reflect.cli.common import REFLECT_HOME, echo_json


def project(fn):
    return click.option("--db-path", type=Path, default=REFLECT_HOME / "state" / "reflect.db")(
        click.option("--project-root", type=Path, default=Path.cwd)(fn)
    )


@click.group()
def intent():
    """Configure and inspect optional task interpretation."""


@click.group()
def delivery():
    """Inspect local commits and provider changes."""


@intent.command()
@project
@click.option("--agent", type=click.Choice(["codex", "claude"]))
@click.option("--model", default="")
@click.option("--daily-budget", default=20)
@click.option("--native", is_flag=True)
@click.option("--pilot-days", type=click.IntRange(0,30), default=0)
@click.option("--discover-host", "discover_hosts", multiple=True)
@click.option("--provider", type=click.Choice(["github", "gitlab"]))
@click.option("--repository", default="")
def configure(db_path, project_root, **options):
    """Replace project opt-ins. Omit agent to switch off model analysis."""
    echo_json(
        request(
            db_path,
            "PUT",
            "/api/enrichment/project",
            body=dict(project_root=str(project_root.resolve()), **options),
        )
    )


@intent.command()
@project
@click.option("--session")
def status(db_path, project_root, session):
    params = {"project_root": str(project_root.resolve())}
    if session:
        params["session"] = session
    echo_json(request(db_path, "GET", "/api/enrichment/intent", params=params))


@intent.command()
@project
@click.option("--session")
def preview(db_path, project_root, session):
    """Preview a bounded task without invoking an agent."""
    echo_json(
        request(
            db_path,
            "POST",
            "/api/enrichment/preview",
            body={"project_root": str(project_root.resolve()), "session": session, "period": "all"},
        )
    )


@intent.command("analyze")
@click.pass_context
@project
@click.option("--period", type=click.Choice(["day", "week", "month", "all"]), default="week")
@click.option("--wait/--no-wait", default=True)
@click.option("--session")
@click.option("--json", "as_json", is_flag=True)
def analyze(ctx, db_path, project_root, period, wait, session, as_json):
    submit(
        db_path,
        "/api/enrichment/" + ctx.info_name,
        {"project_root": str(project_root.resolve()), "period": period, "session": session},
        wait=wait,
        as_json=as_json,
    )


delivery.add_command(analyze, "sync")


@delivery.command("list")
@project
@click.option("--offset", default=0)
@click.option("--period", type=click.Choice(["day", "week", "month", "all"]))
def delivery_list(db_path, project_root, offset, period):
    """List prepared changes. Use sync --period to refresh the window."""
    echo_json(
        request(
            db_path,
            "GET",
            "/api/enrichment/delivery",
            params={
                "project_root": str(project_root.resolve()),
                "offset": offset,
                **({"period": period} if period else {}),
            },
        )
    )


@delivery.command()
@project
@click.argument("identity")
def show(db_path, project_root, identity):
    echo_json(
        request(
            db_path,
            "GET",
            "/api/enrichment/delivery",
            params={"project_root": str(project_root.resolve()), "identity": identity},
        )
    )
