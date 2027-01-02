"""Thin paired-evaluation commands and read-only intervention availability checks."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Literal

import click
from pydantic import ConfigDict

from reflect.cli import backend
from reflect.cli.common import REFLECT_HOME, echo_json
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
        click.option('--comparison-purpose', type=click.Choice(['intervention', 'empty_context_overhead']),
                     help='Freeze an explicit comparison purpose; defaults to intervention.'),
        click.option('--authentication', type=click.Choice(['current', 'openai_api_key']),
                     help='Native Codex: current login or OPENAI_API_KEY for this run.'),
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


def _plan(catalog, *, agent, model, runner_config, rate_card, scenarios, repeats, seed, timeout, comparison_purpose=None, authentication=None):
    if agent == "codex":
        if runner_config:
            raise ValueError("--runner-config requires --agent external")
        if not model:
            raise ValueError("Choose --model for the live Codex agent")
        adapter = CodexAgent(model, authentication=authentication)
    else:
        if authentication is not None:
            raise ValueError('--authentication requires --agent codex')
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
        comparison_purpose=comparison_purpose,
    )
    return runner, adapter, plan


@evaluate.command("plan")
@click.option('--save', is_flag=True, help='Save through the shared local backend; zero agent calls.')
@click.option('--demo', is_flag=True, help='Use the reference simulation, with no model calls.')
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state/reflect.db')
@_settings
@click.pass_obj
@_errors
def plan_evaluation(catalog, save, demo, db_path, **settings):
    """Print or save a frozen plan; make zero agent calls."""
    if save:
        if settings['runner_config'] or settings['agent'] != 'codex' or catalog.root != ScenarioCatalog().root:
            raise ValueError('Saved plans use the packaged scenarios and built-in adapters')
        rates = EvaluationRateCard.model_validate_json(settings['rate_card'].read_text()).model_dump() if settings['rate_card'] else None
        echo_json(backend.request(db_path, 'POST', '/api/evaluations', body={
            'demo': demo, 'scenarios': list(settings['scenarios']), 'model': settings['model'],
            'repeats': settings['repeats'], 'seed': settings['seed'],
            'timeout_seconds': settings['timeout'], 'rate_card': rates,
            'comparison_purpose': settings['comparison_purpose'], 'authentication': settings['authentication']}))
        return
    if demo:
        raise ValueError('--demo requires --save; use evaluate demo for a local simulation')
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
    store = EvaluationStore.create(output, plan)
    try:
        runner.run_saved(store, agent)
    finally:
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
@click.option('--plan', 'plan_id', help='Execute an exact saved plan through its durable job.')
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state/reflect.db')
@_settings
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    help="New local evidence directory, never overwritten.",
)
@click.pass_obj
@_errors
def run_evaluation(catalog, output, plan_id, db_path, **settings):
    """Invoke the selected agent for both variants; may incur provider charges."""
    if plan_id:
        from click.core import ParameterSource
        context = click.get_current_context()
        if output or any(context.get_parameter_source(name) == ParameterSource.COMMANDLINE for name in settings):
            raise ValueError('A saved plan cannot be overridden; create a new plan instead')
        backend.submit(db_path, f'/api/evaluations/{plan_id}/run', as_json=True)
        return
    if output is None:
        raise ValueError('Choose --output or --plan')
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


@evaluate.command('inspect')
@click.argument('identity')
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state/reflect.db')
def inspect_evaluation(identity, db_path):
    """Read a registered result without starting an agent."""
    from urllib.parse import quote
    echo_json(backend.request(db_path, 'GET', '/api/evaluations/' + quote(identity, safe='')))


@evaluate.command('preflight')
@click.argument('question')
@click.option('--path', 'project', required=True, type=click.Path(exists=True,file_okay=False,path_type=Path))
@click.option('--skill-version', 'skill_version_id')
@click.option('--purpose', type=click.Choice(['intervention','empty_context_overhead']), default='intervention',show_default=True)
@click.option('--db-path', type=click.Path(path_type=Path),default=REFLECT_HOME / 'state/reflect.db')
@_errors
def preflight_context(question, project, skill_version_id, purpose, db_path):
    """Inspect available extra context without a model; exit 2 when blocked."""
    report = backend.request(db_path,'POST','/api/evaluations/preflight',body={
        'question':question,'path':str(project.resolve()),'skill_version_id':skill_version_id,'purpose':purpose,
    })
    echo_json(report)
    if not report['can_compare']:
        raise click.exceptions.Exit(2)


@evaluate.command('migrate')
@click.argument('experiment', type=click.Path(exists=True, file_okay=False, path_type=Path))
@_errors
def migrate_evaluation(experiment):
    """Explicitly upgrade old local evidence, preserving the original database."""
    EvaluationStore(experiment).migrate()
    click.echo('Evaluation artifact migrated; original evidence retained.')


@evaluate.group('pilot')
def pilot():
    """Run the bounded historical Codex discovery/reuse cycle in an isolated project."""


@pilot.command('prepare')
@click.option('--output', required=True, type=click.Path(path_type=Path))
@click.option('--source-root', required=True, type=click.Path(exists=True, path_type=Path))
@click.option('--model', default='gpt-6.1-sol', show_default=True)
@click.option('--authentication', type=click.Choice(['current', 'openai_api_key']),
              default='current', show_default=True)
@click.option('--db-path', type=click.Path(path_type=Path))
@click.option('--timeout', type=click.FloatRange(min=0, min_open=True, max=1800), default=180)
@_errors
def prepare_pilot(output, source_root, model, authentication, db_path, timeout):
    database = (db_path or output.with_name(output.name + '.db')).expanduser().resolve()
    backend.prepare_scoped_evaluation(database)
    echo_json(backend.request(database, 'POST', '/api/evaluation-pilots', body={
        'root': str(output.resolve()), 'source_root': str(source_root.resolve()), 'model': model,
        'timeout_seconds': timeout, 'max_invocations': 10, 'authentication': authentication}))


@pilot.command('collect')
@click.argument('identity')
@click.option('--db-path', required=True, type=click.Path(path_type=Path))
@click.option('--wait/--no-wait', default=True)
def collect_pilot(identity, db_path, wait):
    """Collect three sessions, then queue scoped refresh and real discovery."""
    backend.submit(db_path, f'/api/evaluation-pilots/{identity}/collect', wait=wait, as_json=True)


@pilot.command('show')
@click.argument('identity')
@click.option('--db-path', required=True, type=click.Path(path_type=Path))
def show_pilot(identity, db_path):
    echo_json(backend.request(db_path, 'GET', f'/api/evaluation-pilots/{identity}'))


@pilot.command('plan')
@click.argument('identity')
@click.option('--version', 'version_id', required=True)
@click.option('--db-path', required=True, type=click.Path(path_type=Path))
def plan_pilot(identity, version_id, db_path):
    """Freeze the exact approved skill from this pilot for held-out comparison."""
    echo_json(backend.request(db_path, 'POST', f'/api/evaluation-pilots/{identity}/plan',
                              body={'version_id': version_id}))
