"""Thin, local paired-evaluation commands; no telemetry backend is required."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Literal

import click
from pydantic import ConfigDict

from reflect.evaluation.agents import CodexAgent, ExternalAgent, ReferenceAgent
from reflect.evaluation.models import EvaluationRateCard
from reflect.evaluation.report import build_report, render_report
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore
from reflect.schema.base import ReflectModel


class ExternalRunnerConfig(ReflectModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    command: list[str]
    model: str | None = None
    output_format: Literal["plain", "codex_jsonl"] = "plain"


def _errors(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc

    return wrapped


@click.group()
@click.option(
    "--scenario-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Trusted local scenario pack; defaults to the six packaged cases.",
)
@click.pass_context
def evaluate(ctx, scenario_dir):
    """Test additional guidance with paired tasks and independent acceptance."""
    ctx.obj = ScenarioCatalog(scenario_dir)


@evaluate.command("list")
@click.pass_obj
@_errors
def list_cases(catalog):
    """List engineering questions and cases without running anything."""
    for case in catalog.list():
        click.echo(
            f"{case.id} — {case.title}\n  {case.value_question}\n  For: {', '.join(case.audiences)}; edits: {', '.join(case.editable_paths)}"
        )


@evaluate.command("show")
@click.argument("scenario")
@click.pass_obj
@_errors
def show_case(catalog, scenario):
    """Inspect the common task, repository files and exact extra guidance."""
    case = catalog.get(scenario)
    click.echo(
        f"{case.title}\n{case.value_question}\n\nCommon task\n{case.task}\n\nPublic repository files\n"
        + "\n".join(case.files)
    )
    click.echo(
        f"\nAllowed edits: {', '.join(case.editable_paths)}\n\nAdditional scenario guidance\n{case.guidance}\n\nScenario SHA256: {case.scenario_hash}"
    )
    click.echo(
        "Acceptance: independent trusted checks run outside the agent workspace; protected inputs must remain intact."
    )


def _settings(fn):
    for option in (
        click.option(
            "--agent", type=click.Choice(["codex", "external"]), default="codex", show_default=True
        ),
        click.option(
            "--model", help="Requested model, required for Codex; inherited authentication is used."
        ),
        click.option(
            "--runner-config",
            type=click.Path(exists=True, dir_okay=False, path_type=Path),
            help="External argv/stdin adapter JSON.",
        ),
        click.option(
            "--rate-card",
            type=click.Path(exists=True, dir_okay=False, path_type=Path),
            help="Explicit three-bucket USD estimate JSON; absent means unavailable.",
        ),
        click.option(
            "--scenario",
            "scenarios",
            multiple=True,
            default=("retry-recovery",),
            show_default=True,
            help="Repeat the option for additional cases.",
        ),
        click.option("--repeats", type=click.IntRange(1, 20), default=1, show_default=True),
        click.option("--seed", type=int, default=20261212, show_default=True),
        click.option(
            "--timeout",
            type=click.FloatRange(min=0, max=3600, min_open=True),
            default=180,
            show_default=True,
            help="Seconds per agent invocation; acceptance has a separate 30s limit.",
        ),
    ):
        fn = option(fn)
    return fn


def _plan(catalog, *, agent, model, runner_config, rate_card, scenarios, repeats, seed, timeout):
    if agent == "codex":
        if runner_config:
            raise ValueError("--runner-config requires --agent external")
        if not model:
            raise ValueError("Choose --model for the live Codex agent")
        adapter = CodexAgent(model)
    else:
        if not runner_config:
            raise ValueError("Choose --runner-config for --agent external")
        config = ExternalRunnerConfig.model_validate_json(runner_config.read_text())
        if model and config.model and model != config.model:
            raise ValueError("--model conflicts with the external runner configuration")
        adapter = ExternalAgent(
            config.command, model=model or config.model, output_format=config.output_format
        )
    rates = EvaluationRateCard.model_validate_json(rate_card.read_text()) if rate_card else None
    runner = EvaluationRunner(catalog)
    plan = runner.plan(
        list(scenarios),
        adapter,
        repeats=repeats,
        seed=seed,
        timeout_seconds=timeout,
        rate_card=rates,
    )
    return runner, adapter, plan


@evaluate.command("plan")
@_settings
@click.pass_obj
@_errors
def plan_evaluation(catalog, **settings):
    """Print a frozen plan and assignment order; make zero agent calls."""
    _, _, plan = _plan(catalog, **settings)
    click.echo(
        json.dumps(
            {
                "plan": plan.model_dump(),
                "plan_hash": plan.plan_hash,
                "assignment_order": [item.model_dump() for item in plan.assignment_order],
            },
            indent=2,
        )
    )


def _run(runner, agent, plan, output):
    click.echo(
        f"{'DEMO / SIMULATION' if plan.mode == 'demo' else 'LIVE AGENT EVALUATION'}: {len(plan.assignment_order)} invocations; {plan.timeout_seconds:g}s agent timeout each."
    )
    click.echo(
        "Baseline receives no additional scenario guidance from this runner; other provider context is unverified."
    )
    click.echo(
        f"Retaining evidence in {output}. Ctrl-C stops execution; use evaluate report to inspect partial evidence."
    )
    store = runner.run(plan, output, agent)
    result = build_report(store)
    for fmt, suffix in (("html", "html"), ("markdown", "md"), ("json", "json")):
        (store.root / f"report.{suffix}").write_text(render_report(result, fmt), encoding="utf-8")
    click.echo(
        f"Complete pairs {result.pairs.complete}/{result.pairs.planned}; both accepted {result.pairs.both_accepted}; baseline only {result.pairs.baseline_only}; guided only {result.pairs.guided_only}; neither {result.pairs.neither_accepted}."
    )
    click.echo(
        f"Report: {store.root / 'report.html'}\nUnknown usage and estimates remain unavailable. Review acceptance and coverage before judging value."
    )


@evaluate.command("run")
@_settings
@click.option(
    "--output",
    required=True,
    type=click.Path(path_type=Path),
    help="New local evidence directory, never overwritten.",
)
@click.pass_obj
@_errors
def run_evaluation(catalog, output, **settings):
    """Invoke the selected agent for both variants; may incur provider charges."""
    runner, agent, plan = _plan(catalog, **settings)
    _run(runner, agent, plan, output)


@evaluate.command("demo")
@click.option(
    "--scenario", "scenarios", multiple=True, help="Defaults to all packaged/custom cases."
)
@click.option("--repeats", type=click.IntRange(1, 20), default=1, show_default=True)
@click.option("--seed", type=int, default=20261212, show_default=True)
@click.option(
    "--output", required=True, type=click.Path(path_type=Path), help="New evidence directory."
)
@click.pass_obj
@_errors
def demo(catalog, scenarios, repeats, seed, output):
    """Exercise the workflow with identical reference repairs, without model calls."""
    agent, runner = ReferenceAgent(), EvaluationRunner(catalog)
    plan = runner.plan(
        list(scenarios) or [case.id for case in catalog.list()], agent, repeats=repeats, seed=seed
    )
    _run(runner, agent, plan, output)


@evaluate.command("report")
@click.argument("experiment", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option(
    "--format",
    "format_",
    type=click.Choice(["html", "markdown", "json"]),
    default="markdown",
    show_default=True,
)
@click.option(
    "--output", type=click.Path(path_type=Path), help="New report file; otherwise prints to stdout."
)
@_errors
def report_evaluation(experiment, format_, output):
    """Regenerate an aggregate report from SQLite, including partial experiments."""
    report = render_report(build_report(EvaluationStore(experiment)), format_)
    if output:
        with output.open("x", encoding="utf-8") as target:
            target.write(report)
        click.echo(str(output))
    else:
        click.echo(report)
