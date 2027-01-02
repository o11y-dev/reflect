#!/usr/bin/env python3
"""
Reflect CLI composition root and local telemetry entry point.

Reads the bounded local OTLP trace segments first
(`~/.reflect/state/otlp/otel-traces.active.jsonl`).

When the default local paths are in use, reflect can also normalize either:
  1. Local JSONL hook spans from `.state/local_spans/`
  2. Rich local session stores such as Copilot `events.jsonl`, Claude project
     transcripts, OpenCode SQLite, and historical Gemini sessions

into the same canonical SQLite preparation pipeline.

When available, sibling OTLP log segments are also read as a
secondary enrichment source to fill missing per-session model metadata.

Usage:
    # From collector file exporter (recommended)
    python3 src/reflect/core.py \\
        --otlp-traces ~/.reflect/state/otlp/otel-traces.active.jsonl

    # Open the local browser report
    python3 src/reflect/core.py \\
        --otlp-traces ~/.reflect/state/otlp/otel-traces.active.jsonl

"""

from __future__ import annotations

import io
import json as _json_stdlib
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import TYPE_CHECKING
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import quote

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from reflect.cli.backend import request as backend_request
from reflect.cli.backend import submit as backend_submit

if TYPE_CHECKING:
    pass

from reflect.agent_capabilities import (
    AgentCapability,
    AgentSupport,
    agent_capabilities,
    get_agent_capability,
    normalize_agent_key,
    setup_agent_capabilities,
    skill_agent_capabilities,
)
from reflect.cli.agents import agents as background_agents
from reflect.cli.agents import doctor_mcp
from reflect.cli.backend import inspect_segment_preparation
from reflect.cli.common import REFLECT_HOME, echo_json
from reflect.cli.compare import compare as compare_commands
from reflect.cli.database import db as database_commands
from reflect.cli.database import ingest as ingest_command
from reflect.cli.diagnostics import diagnose as diagnose_commands
from reflect.cli.enrichment import delivery, intent
from reflect.cli.evaluate import evaluate as evaluate_commands
from reflect.cli.history import history as history_commands
from reflect.cli.impact import impact as impact_command
from reflect.cli.memory import memory as memory_commands
from reflect.cli.schema import schema as schema_commands
from reflect.hook_runtime import HookMigrationError, HookPipxMigrator, HookRuntime
from reflect.instrumentation import (
    _HOOK_CFG_ENDPOINT_KEY,
    _HOOK_CFG_PROTOCOL_KEY,
    _render_native_otel_panel,
)
from reflect.instrumentation import (
    _run_setup as _instrumentation_run_setup,
)
from reflect.mcp_clients import get_mcp_client_capability
from reflect.parsing import (
    _canonical_otlp_traces_path,
    _default_sessions_dir,
    _default_spans_dir,
)
from reflect.raw_segments import (
    closed_segment_paths,
    readable_segment_paths,
    segment_inventory,
)
from reflect.report_server import (
    default_otlp_traces,
    has_sql_report_snapshot,
    refresh_interval_from_env,
    run_browser_report,
)
from reflect.shell_completion import (
    SUPPORTED_SHELLS,
    CompletionInstallPlan,
    ShellCompletionManager,
    complete_loop_id,
    complete_observation_id,
    complete_session_id,
    complete_skill_id,
    complete_workflow_id,
)
from reflect.utils import _json_loads, logger

# ---------------------------------------------------------------------------
# Reflect home directory
# ---------------------------------------------------------------------------

HOOK_HOME = Path(
    os.environ.get(
        "IDE_OTEL_HOOK_HOME",
        Path.home() / ".local" / "share" / "opentelemetry-hooks",
    )
)

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

_AGENT_CAPABILITIES = agent_capabilities()
_SETUP_AGENT_CAPABILITIES = setup_agent_capabilities()
_SKILL_AGENT_CLI_NAMES = tuple(
    capability.skill_cli
    for capability in skill_agent_capabilities()
    if capability.skill_cli is not None
)


def _complete_setup_agent(
    _ctx: click.Context,
    _param: click.Parameter,
    incomplete: str,
) -> list[str]:
    candidates = {
        name
        for capability in _SETUP_AGENT_CAPABILITIES
        for name in capability.setup_names
    }
    lowered = incomplete.lower()
    return sorted(name for name in candidates if name.lower().startswith(lowered))


def _complete_skill_agent_cli(
    _ctx: click.Context,
    _param: click.Parameter,
    incomplete: str,
) -> list[str]:
    lowered = incomplete.lower()
    return [name for name in _SKILL_AGENT_CLI_NAMES if name.startswith(lowered)]


def _agent_support_summary(capability: AgentCapability) -> dict[str, str]:
    return {
        "support_status": capability.support.value,
        "telemetry_path": capability.telemetry_path,
        "mcp_client": (
            capability.mcp.surface.value
            if capability.mcp is not None
            else "Not declared"
        ),
    }


def _agent_path(capability: AgentCapability) -> Path:
    return capability.home()


def _count_path_entries(path: Path, *, max_entries: int = 5000) -> int:
    if not path.exists():
        return 0
    count = 0
    try:
        for _ in path.rglob("*") if path.is_dir() else [path]:
            count += 1
            if count >= max_entries:
                return count
    except OSError:
        return 0
    return count


def _detect_agents() -> list[dict]:
    agents: list[dict] = []
    for capability in _AGENT_CAPABILITIES:
        path = _agent_path(capability)
        detected = path.exists()
        agents.append({
            "name": capability.display_name,
            "key": capability.key,
            "setup_aliases": capability.setup_names[1:],
            "env": capability.env_names[0],
            "env_aliases": capability.env_names[1:],
            "path_kind": "home",
            "local_skill_path": capability.local_skill_path,
            "hook_agent": capability.hook_agent,
            "global_path": capability.global_skill_path,
            "recommendation": capability.recommendation,
            **_agent_support_summary(capability),
            "path": path,
            "detected": detected,
            "entries": _count_path_entries(path) if detected else 0,
        })
    return agents


def _summarize_file(path: Path | None) -> str:
    if path is None or not path.exists():
        return "missing"
    try:
        size = path.stat().st_size
    except OSError:
        return "present"
    return _summarize_bytes(size)


def _summarize_bytes(size: int) -> str:
    value = float(max(size, 0))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def _summarize_segment_inventory(path: Path) -> str:
    inventory = segment_inventory(path)
    active = "active" if inventory.active_exists else "no active segment"
    return (
        f"{active}, {inventory.closed_count} closed, "
        f"{_summarize_bytes(inventory.total_bytes)} total"
    )


def _count_glob(path: Path, pattern: str) -> int:
    if not path.exists() or not path.is_dir():
        return 0
    return sum(1 for _ in path.glob(pattern))


_UPDATE_CACHE_PATH = REFLECT_HOME / "state" / "update-check.json"
_UPDATE_CACHE_TTL_SECONDS = 60 * 60 * 12
_UPDATE_PYPI_JSON_URL = "https://pypi.org/pypi/o11y-reflect/json"


def _installed_reflect_version() -> str:
    try:
        return importlib_metadata.version("o11y-reflect")
    except importlib_metadata.PackageNotFoundError:
        return "0.0.0"


def _source_checkout_reflect_version() -> str | None:
    pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if not pyproject_path.is_file():
        return None
    try:
        project = tomllib.loads(pyproject_path.read_text(encoding="utf-8")).get("project")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    if not isinstance(project, dict) or project.get("name") != "o11y-reflect":
        return None
    version = project.get("version")
    return version if isinstance(version, str) and version.strip() else None


def _current_reflect_version() -> str:
    return _source_checkout_reflect_version() or _installed_reflect_version()


def _version_key(version: str) -> tuple[object, ...]:
    parts: list[object] = []
    for token in re.findall(r"\d+|[A-Za-z]+", version or ""):
        parts.append(int(token) if token.isdigit() else token.lower())
    return tuple(parts)


def _is_newer_version(candidate: str | None, current: str) -> bool:
    if not candidate:
        return False
    return _version_key(candidate) > _version_key(current)


def _load_update_cache() -> dict:
    if not _UPDATE_CACHE_PATH.exists():
        return {}
    try:
        return _json_loads(_UPDATE_CACHE_PATH.read_text())
    except Exception as exc:
        logger.warning("Failed to read update cache %s: %s", _UPDATE_CACHE_PATH, exc)
        return {}


def _save_update_cache(payload: dict) -> None:
    _UPDATE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _UPDATE_CACHE_PATH.write_text(_json_stdlib.dumps(payload, indent=2) + "\n")


def _fetch_latest_reflect_version(timeout: float = 1.5) -> str | None:
    url = os.environ.get("REFLECT_UPDATE_PYPI_JSON_URL", _UPDATE_PYPI_JSON_URL)
    try:
        with urllib_request.urlopen(url, timeout=timeout) as response:
            payload = _json_loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib_error.URLError):
        return None
    info = payload.get("info") if isinstance(payload, dict) else None
    version = info.get("version") if isinstance(info, dict) else None
    return version if isinstance(version, str) and version.strip() else None


def _release_update_status(*, allow_remote: bool) -> dict:
    current_version = _current_reflect_version()
    installed_version = _installed_reflect_version()
    source_version = _source_checkout_reflect_version()
    cache = _load_update_cache()
    latest_version = cache.get("latest_version") if isinstance(cache.get("latest_version"), str) else None
    checked_at = cache.get("checked_at") if isinstance(cache.get("checked_at"), str) else None
    source = "cache" if latest_version else "unknown"
    cache_fresh = False

    if checked_at:
        try:
            checked_dt = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
            cache_fresh = (datetime.now(UTC) - checked_dt).total_seconds() < _UPDATE_CACHE_TTL_SECONDS
        except ValueError:
            checked_at = None

    if allow_remote and (not cache_fresh or not latest_version):
        fetched_version = _fetch_latest_reflect_version()
        if fetched_version:
            latest_version = fetched_version
            checked_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            source = "remote"
            _save_update_cache({
                "latest_version": latest_version,
                "checked_at": checked_at,
            })

    update_available = _is_newer_version(latest_version, current_version)
    return {
        "current_version": current_version,
        "installed_version": installed_version,
        "source_version": source_version,
        "source_checkout": source_version is not None,
        "latest_version": latest_version,
        "checked_at": checked_at,
        "update_available": update_available,
        "source": source,
    }


def _file_signature(path: Path) -> tuple[int, str] | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        stat = path.stat()
        return stat.st_size, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _directory_signature(path: Path) -> dict[str, tuple[int, str]]:
    signature: dict[str, tuple[int, str]] = {}
    if not path.exists() or not path.is_dir():
        return signature
    for child in sorted(p for p in path.rglob("*") if p.is_file()):
        rel = child.relative_to(path).as_posix()
        file_sig = _file_signature(child)
        if file_sig is not None:
            signature[rel] = file_sig
    return signature


def _find_repo_reflect_dir() -> Path | None:
    candidate = Path.cwd() / "reflect" / "src" / "reflect"
    return candidate if candidate.exists() else None


def _find_pipx_reflect_package_dir() -> Path | None:
    base = Path.home() / ".local" / "pipx" / "venvs" / "o11y-reflect" / "lib"
    if not base.exists():
        return None
    for python_dir in sorted(base.glob("python*/site-packages/reflect")):
        if python_dir.exists():
            return python_dir
    return None


def _detect_live_install_drift() -> dict | None:
    repo_reflect = _find_repo_reflect_dir()
    pipx_reflect = _find_pipx_reflect_package_dir()
    if repo_reflect is None or pipx_reflect is None:
        return None

    mismatches: list[str] = []
    for rel_path in (
        "dashboard_queries.py",
        "dashboard_server.py",
        "preparation.py",
        "preparation_pipeline.py",
        "data/index.html",
    ):
        source_sig = _file_signature(repo_reflect / rel_path)
        live_sig = _file_signature(pipx_reflect / rel_path)
        if source_sig is None or live_sig is None:
            continue
        if source_sig != live_sig:
            mismatches.append(rel_path)

    if not mismatches:
        return None

    return {
        "component": "Live pipx install",
        "summary": f"{len(mismatches)} published file(s) differ from the repo checkout: {', '.join(mismatches)}.",
        "remediation": "Reinstall or re-sync the pipx package before validating the live dashboard.",
    }


def _bundled_reflect_skill_dir() -> Path | None:
    packaged = Path(__file__).parent / "data" / "skills" / "reflect"
    repo_copy = Path.cwd() / "reflect" / "skills" / "reflect"
    if repo_copy.exists():
        return repo_copy
    if packaged.exists():
        return packaged
    return None


def _detect_skill_drift(agents: list[dict]) -> dict | None:
    reflect_source = _bundled_reflect_skill_dir()
    if reflect_source is None:
        return None

    bundled_root = Path(__file__).parent / "data" / "skills"
    source_dirs = {
        "reflect": reflect_source,
        **{
            name: bundled_root / name
            for name in ("reflect-skills", "reflect-usage", "reflect-history")
            if (bundled_root / name / "SKILL.md").exists()
        },
    }
    source_signatures = {
        name: signature
        for name, source_dir in source_dirs.items()
        if (signature := _directory_signature(source_dir))
    }
    if not source_signatures:
        return None

    drifted_targets: list[str] = []
    missing_targets: list[str] = []
    for agent in agents:
        if not agent.get("detected"):
            continue
        global_root = Path(agent["global_path"]).expanduser()
        for skill_name, source_signature in source_signatures.items():
            global_skill = global_root / skill_name
            target = f"{agent['name']}/{skill_name}"
            if not global_skill.exists():
                missing_targets.append(target)
            elif _directory_signature(global_skill) != source_signature:
                drifted_targets.append(target)

    if not drifted_targets and not missing_targets:
        return None

    details: list[str] = []
    if drifted_targets:
        details.append(f"out of date for {', '.join(drifted_targets)}")
    if missing_targets:
        details.append(f"missing for {', '.join(missing_targets)}")

    return {
        "component": "Reflect skill copies",
        "summary": "Global skill distribution is " + "; ".join(details) + ".",
        "remediation": "Run reflect setup to refresh global installed skill copies.",
    }


def _claude_hooks_registered() -> bool | None:
    settings_path = Path.home() / ".claude" / "settings.json"
    if not settings_path.exists():
        return None
    try:
        settings = _json_loads(settings_path.read_text())
    except Exception:
        return False
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        return False
    for event in [*_HOOK_EVENTS, *_HOOK_EVENTS_WITH_MATCHER]:
        entries = hooks.get(event, [])
        if not any("otel-hook" in str(entry) for entry in entries):
            return False
    return True


def _detect_hook_drift() -> dict | None:
    if HookRuntime.discover() is None:
        return None

    config_path = HOOK_HOME / "otel_config.json"
    issues: list[str] = []
    if not config_path.exists():
        issues.append("hook export config is missing")
    else:
        try:
            config = _json_loads(config_path.read_text())
        except Exception:
            issues.append("hook export config could not be read")
        else:
            if config.get("IDE_OTEL_LOCAL_SPANS") != "true":
                issues.append("IDE_OTEL_LOCAL_SPANS is not enabled")
            if not config.get(_HOOK_CFG_ENDPOINT_KEY):
                issues.append(f"{_HOOK_CFG_ENDPOINT_KEY} is missing from hook config")
            protocol = config.get(_HOOK_CFG_PROTOCOL_KEY)
            if not protocol:
                issues.append(f"{_HOOK_CFG_PROTOCOL_KEY} is missing from hook config")
            elif protocol not in {"grpc", "http/protobuf"}:
                issues.append(
                    f"{_HOOK_CFG_PROTOCOL_KEY} has unsupported value in hook config: {protocol}"
                )

    claude_status = _claude_hooks_registered()
    if claude_status is False:
        issues.append("Claude Code hooks are incomplete")

    if not issues:
        return None

    return {
        "component": "Hook wiring",
        "summary": "; ".join(issues) + ".",
        "remediation": "Run reflect setup to repair hook export config and Claude hook registration.",
    }


def _collect_update_advisor(*, allow_remote: bool) -> dict:
    agents = _detect_agents()
    local_issues = [
        issue
        for issue in (
            _detect_live_install_drift(),
            _detect_skill_drift(agents),
            _detect_hook_drift(),
        )
        if issue is not None
    ]
    return {
        "release": _release_update_status(allow_remote=allow_remote),
        "local_issues": local_issues,
    }


def _build_startup_update_notice(advisor: dict | None = None) -> str | None:
    advisor = advisor or _collect_update_advisor(allow_remote=False)
    release = advisor["release"]
    issues = [
        issue for issue in advisor["local_issues"]
        if issue["component"] != "Hook wiring"
    ]
    fragments: list[str] = []
    if release["update_available"]:
        fragments.append(
            f"v{release['latest_version']} is available (current: v{release['current_version']})"
        )
    if issues:
        fragments.append(f"{len(issues)} local drift issue(s) detected")
    if not fragments:
        return None
    return f"{'; '.join(fragments)}. Run reflect doctor for details."


def _render_update_advisor_panel(console, advisor: dict) -> None:
    from rich import box
    from rich.panel import Panel
    from rich.table import Table

    release = advisor["release"]
    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("Component", style="bold cyan")
    table.add_column("Status", no_wrap=True)
    table.add_column("Details")
    table.add_column("Next step", overflow="fold")

    installed_version = str(
        release.get("installed_version") or release["current_version"]
    )
    source_version = release.get("source_version")
    source_checkout = bool(release.get("source_checkout"))
    if source_checkout and source_version != installed_version:
        release_status = "[yellow]source checkout[/]"
        release_details = (
            f"Running source v{source_version} with environment metadata "
            f"v{installed_version}."
        )
        release_next = "Run poetry install to sync environment metadata."
    elif source_checkout:
        release_status = "[green]source checkout[/]"
        release_details = (
            f"Running source v{source_version}; environment metadata matches."
        )
        release_next = "No environment sync needed."
    elif release["update_available"]:
        release_status = "[yellow]update available[/]"
        release_details = (
            f"Installed v{release['current_version']}; latest release is v{release['latest_version']}."
        )
        release_next = "Run reflect update --apply to upgrade the pipx package."
    elif release["latest_version"]:
        release_status = "[green]current[/]"
        release_details = f"Installed v{release['current_version']} matches the latest known release."
        release_next = "No package action needed."
    else:
        release_status = "[dim]unknown[/]"
        release_details = f"Installed v{release['current_version']}; latest release could not be checked."
        release_next = "Re-run reflect doctor when network access is available."

    if release["checked_at"]:
        release_details += f" Last checked: {release['checked_at']}."
    table.add_row("Package release", release_status, release_details, release_next)

    for issue in advisor["local_issues"]:
        table.add_row(
            issue["component"],
            "[yellow]drift[/]",
            issue["summary"],
            issue["remediation"],
        )

    if not advisor["local_issues"]:
        table.add_row(
            "Local install state",
            "[green]healthy[/]",
            "No skill, hook, or live-install drift was detected.",
            "No local repair needed.",
        )

    console.print(Panel(table, title="Update advisor", border_style="cyan"))


@click.group(invoke_without_command=True)
@click.option(
    "--otlp-traces",
    type=click.Path(path_type=Path),
    default=None,
    help="OTLP JSON traces file from the collector file exporter.",
)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite store used for SQL-backed browser report endpoints.",
)
@click.option(
    "--demo",
    is_flag=True,
    help="Run with bundled sample data. Great for first-time users or screenshots.",
)
@click.option("--foreground", is_flag=True, help="Keep the browser report server attached to this terminal.")
@click.pass_context
def main(
    ctx: click.Context,
    otlp_traces: Path | None,
    db_path: Path,
    demo: bool,
    foreground: bool,
) -> None:
    """Open the local Reflect browser report."""
    if ctx.invoked_subcommand is not None:
        return

    update_notice = _build_startup_update_notice()
    if update_notice:
        click.echo(f"reflect notice: {update_notice}")

    if not foreground and not demo:
        _start_background_report_server(
            db_path=db_path,
            otlp_traces=otlp_traces,
            refresh=True,
        )
        return

    run_browser_report(
        otlp_traces=otlp_traces,
        demo=demo,
        db_path=db_path,
        refresh=True,
        refresh_interval_seconds=refresh_interval_from_env(),
    )


main.add_command(compare_commands)
main.add_command(evaluate_commands)
main.add_command(diagnose_commands)
main.add_command(database_commands)
main.add_command(ingest_command)
main.add_command(impact_command)
main.add_command(intent)
main.add_command(delivery)
main.add_command(history_commands)
main.add_command(background_agents)
main.add_command(memory_commands)
main.add_command(schema_commands)
from reflect.cli.backend import jobs as jobs_commands

main.add_command(jobs_commands)


def _completion_plan_lines(plan: CompletionInstallPlan) -> tuple[str, ...]:
    lines = [
        f"Shell completion install plan ({plan.shell}):",
        f"  Script: {plan.script_path}",
    ]
    if plan.config_path is None:
        lines.append("  Shell config: unchanged (autoload directory)")
    else:
        lines.extend(
            (
                f"  Shell config: {plan.config_path}",
                "  Managed block:",
                *(plan.managed_block or "").splitlines(),
            )
        )
    return tuple(lines)


@main.command("completion")
@click.option(
    "--shell",
    type=click.Choice(SUPPORTED_SHELLS, case_sensitive=False),
    default=None,
    help="Shell to target. Defaults to the current $SHELL.",
)
@click.option(
    "--install",
    is_flag=True,
    help="Install and activate completion for the selected shell.",
)
def completion(shell: str | None, install: bool) -> None:
    """Generate or install autocomplete for every Reflect command."""
    manager = ShellCompletionManager(main)
    selected_shell = shell.lower() if shell else manager.detect_shell()
    if selected_shell is None:
        supported = ", ".join(SUPPORTED_SHELLS)
        raise click.ClickException(
            f"Could not detect a supported shell from $SHELL; pass --shell ({supported})."
        )
    if not install:
        click.echo(manager.source(selected_shell), nl=False)
        return
    plan = manager.plan(selected_shell)
    for line in _completion_plan_lines(plan):
        click.echo(line)
    result = manager.install(plan)
    state = "Installed" if result.changed else "Already current"
    click.echo(f"{state}: {result.script_path}")
    if result.config_path is not None:
        click.echo(f"Activated from: {result.config_path}")
    click.echo("Restart the shell or source its configuration to enable autocomplete.")


def _demo_otlp_traces() -> Path:
    bundled = Path(__file__).parent / "data" / "demo-traces.json"
    if not bundled.exists():
        bundled = Path(__file__).resolve().parents[2] / "state" / "demo-traces.json"
    if not bundled.exists():
        raise click.ClickException("Demo data was not found; reinstall Reflect or run from the repository root")
    return bundled










def _format_usage_duration(duration_ms: int) -> str:
    total_seconds = max(duration_ms, 0) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def _render_usage_report(console: Console, report) -> None:
    totals = report.totals
    coverage = report.measurements.coverage
    metrics = report.measurements.metrics
    if report.session is not None:
        session = report.session
        label = (session.native_title or "").strip() or (session.title or "").strip() or session.first_prompt
        title = Text(f"Usage · {' '.join((label or 'Untitled session').split())}")
        context = Text(" · ".join(filter(None, (session.agent, session.id, session.workspace or session.repository))))
    else:
        title = f"Global usage · {report.period}"
        context = "All matching local sessions"

    summary = Table.grid(expand=True, padding=(0, 2))
    summary.add_column(style="bold")
    summary.add_column(justify="right", style="orange3")
    summary.add_column(style="bold")
    summary.add_column(justify="right", style="orange3")
    summary.add_row("Sessions", f"{totals.sessions:,}", "Prompts", f"{totals.prompts:,}")
    summary.add_row("Request usage observations", f"{totals.request_usage_observations:,}", "Tool calls", f"{totals.tool_calls:,}")
    summary.add_row("Aggregate usage observations", f"{totals.aggregate_usage_observations:,}", "Unclassified usage", f"{totals.unclassified_usage_observations:,}")
    summary.add_row("MCP calls", f"{totals.mcp_calls:,}", "Subagents", f"{totals.subagent_launches:,}")
    summary.add_row("Failures", f"{totals.failures:,}", "Recovered", f"{totals.recovered_failures:,}")
    cost = "Unavailable" if coverage.get("cost_status") == "unavailable" else f"${totals.estimated_cost_usd:,.2f}"
    summary.add_row("Duration", _format_usage_duration(totals.duration_ms), "Observed estimated cost", cost)
    console.print(Panel(summary, title=title, subtitle=context, border_style="orange3"))

    tokens = Table(title="Tokens", border_style="grey37")
    tokens.add_column("Input", justify="right")
    tokens.add_column("Output", justify="right")
    tokens.add_column("Cache write", justify="right")
    tokens.add_column("Cache read", justify="right")
    tokens.add_column("Reasoning", justify="right")
    tokens.add_row(
        f"{totals.input_tokens:,}",
        f"{totals.output_tokens:,}",
        f"{totals.cache_creation_tokens:,}",
        f"{totals.cache_read_tokens:,}",
        f"{totals.reasoning_tokens:,}",
    )
    console.print(tokens)
    console.print(
        f"[dim]Pricing: {coverage.get('cost_status', 'unavailable')} · "
        f"{coverage.get('complete_priced_usage', coverage.get('priced_usage', 0))}/"
        f"{coverage.get('observed_usage', 0)} usage records fully priced. "
        "Reasoning tokens are a subset of output.[/dim]"
    )
    measured = Table(title="Observed measurements", border_style="grey37")
    measured.add_column("Metric")
    measured.add_column("Value", justify="right")
    for label, key in (("Completed turns", "completed_turns"), ("Mean input tokens per eligible turn", "mean_input_tokens"),
                       ("Maximum tool calls per eligible turn", "max_tool_calls_per_turn"), ("Model switches", "model_switches")):
        value = metrics.get(key)
        measured.add_row(label, "Unavailable" if value is None else f"{value:,.2f}" if isinstance(value, float) else f"{value:,}")
    ratio = metrics.get("cache_read_ratio")
    measured.add_row("Cache-read ratio", "Unavailable" if ratio is None else f"{ratio:.1%}")
    idle = metrics.get("idle_total_ms")
    measured.add_row("Observed idle", "Unavailable" if idle is None else _format_usage_duration(int(idle)))
    console.print(measured)
    quality_table = Table(title='Heuristic quality · session lifetime',border_style='grey37')
    quality_table.add_column('Session')
    quality_table.add_column('Score',justify='right')
    quality_table.add_column('Coverage',justify='right')
    quality_table.add_column('Rules')
    for sid,evidence in report.quality.items():
        quality_table.add_row(sid,'Unavailable' if evidence.score is None else f'{evidence.score:.1f}',
            f'{evidence.coverage_pct:.0f}%',evidence.rules_fingerprint[:12])
    console.print(quality_table)
    git = report.git_activity
    console.print(
        "Captured Git activity: "
        f"{git.get('total_operations', 0)} operations · "
        f"{git.get('distinct_commits', 0)} distinct commits · "
        f"{git.get('created_pull_requests', 0)} PRs / {git.get('created_merge_requests', 0)} MRs created · "
        f"{git.get('merged_pull_requests', 0)} PRs / {git.get('merged_merge_requests', 0)} MRs merged."
    )
    provenance = report.token_provenance
    console.print(
        "[dim]Token provenance: "
        f"{provenance.exact_sessions} exact · "
        f"{provenance.estimated_sessions} estimated · "
        f"{provenance.unavailable_sessions} unavailable[/dim]"
    )

    for heading, entries in (("Models", report.models), ("Tools", report.tools), ("Agents", report.agents)):
        if not entries:
            continue
        table = Table(title=heading, border_style="grey37")
        table.add_column(heading[:-1])
        table.add_column("Uses", justify="right")
        if heading != "Tools":
            table.add_column("Tokens", justify="right")
            table.add_column("Cost", justify="right")
        for entry in entries:
            row = [entry.name, f"{entry.count:,}"]
            if heading != "Tools":
                row.extend(
                    [
                        f"{entry.input_tokens + entry.output_tokens:,}",
                        f"${entry.estimated_cost_usd:,.2f}",
                    ]
                )
            table.add_row(*row)
        console.print(table)

    for limitation in report.limitations:
        console.print(f"[yellow]Note:[/yellow] {limitation}")




@main.command("refresh")
@click.option("--analysis-days", type=click.IntRange(min=1), default=None,
              help="Analyse recent activity (default: 7 days or REFLECT_ANALYSIS_WINDOW_DAYS).")
@click.option("--all-history", is_flag=True, help="Explicitly analyse all retained history.")
@click.option("--session", "analysis_sessions", multiple=True,
              help="Explicitly refresh analysis for a retained session; repeat for multiple sessions.")
@click.option(
    "--otlp-traces",
    type=click.Path(path_type=Path),
    default=None,
    help="OTLP JSON traces file. Defaults to the configured local trace file.",
)
@click.option(
    "--native-sessions/--no-native-sessions",
    default=True,
    help="Include discoverable native agent session stores.",
)
@click.option(
    "--spans-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Hook JSONL directory. Defaults to the configured local spans directory.",
)
@click.option(
    "--keep-processed-raw",
    is_flag=True,
    help="Retain closed OTLP segments after successful normalization.",
)
@click.option("--json", "as_json", is_flag=True, help="Print the refresh result as JSON.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite telemetry store.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the durable background job.")
def refresh_snapshot(
    analysis_days: int | None,
    all_history: bool,
    analysis_sessions: tuple[str, ...],
    otlp_traces: Path | None,
    native_sessions: bool,
    spans_dir: Path | None,
    keep_processed_raw: bool,
    as_json: bool,
    db_path: Path,
    wait: bool = True) -> None:
    'Explicitly ingest telemetry and rebuild the prepared local snapshot.'
    if all_history and (analysis_days is not None or analysis_sessions):
        raise click.UsageError('--all-history cannot be combined with --analysis-days or --session')
    from reflect.config import analysis_window_days
    backend_submit(db_path, '/api/refresh', {'otlp_traces': str((otlp_traces or default_otlp_traces()).resolve()) if (otlp_traces or default_otlp_traces()) else None, 'include_native_sessions': native_sessions, 'spans_dir': str(spans_dir.resolve()) if spans_dir else None, 'keep_processed_raw': keep_processed_raw, 'analysis_days': None if all_history else analysis_days or analysis_window_days(), 'analysis_session_ids': list(analysis_sessions) or None}, wait=wait, as_json=as_json)


@main.command("usage")
@click.option("--session", "session_id", shell_complete=complete_session_id, help="Inspect one session ID.")
@click.option("--global", "global_scope", is_flag=True, help="Aggregate all matching local sessions.")
@click.option("--agent", help="Limit global usage to one agent name or ID.")
@click.option(
    "--period",
    type=click.Choice(["day", "week", "month", "all"]),
    help="Evidence period. Defaults to week.",
)
@click.option(
    "--refresh",
    is_flag=True,
    help="Ingest local telemetry before reporting. Slower on large native session stores.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option("--json", "as_json", is_flag=True, help="Print the usage report as JSON.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite telemetry store.",
)
def usage(
    session_id: str | None,
    global_scope: bool,
    agent: str | None,
    period: str | None,
    refresh: bool,
    wait: bool,
    as_json: bool,
    db_path: Path,
) -> None:
    'Show exact local usage for the current session or a global period.'
    if session_id and global_scope:
        raise click.UsageError('--session and --global cannot be used together')
    if agent and not global_scope:
        raise click.UsageError('--agent is only valid with --global')
    from reflect.usage import UsageReport, UsageService
    if not session_id and not global_scope:
        hints = UsageService.environment_session_hints()
        if len(hints) != 1:
            raise click.ClickException('Pass --session ID or --global when the runtime session is unavailable or ambiguous')
        session_id = hints[0].session_id
    if refresh:
        traces = default_otlp_traces()
        body = {'otlp_traces': str(traces.expanduser().resolve()) if traces else None,
                'include_native_sessions': True, 'native_session_ids': [session_id] if session_id else [],
                'analysis_session_ids': [session_id] if session_id else None}
        backend_submit(db_path, '/api/refresh', body, wait=wait, as_json=as_json)
        return
    payload = backend_request(db_path, 'POST', '/api/usage', body={'session_id': session_id, 'global_scope': global_scope, 'period': period or 'week', 'agent': agent})
    if as_json:
        echo_json(payload)
    else:
        _render_usage_report(Console(), UsageReport.model_validate(payload))


@main.command("improve")
@click.argument("observation_id", required=False, shell_complete=complete_observation_id)
@click.option("--demo", is_flag=True, help="Use bundled sample telemetry in an isolated database.")
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON.")
@click.option(
    "--path",
    "scope_path",
    type=click.Path(path_type=Path, exists=True),
    help="Use prior evidence for the matching repository or workspace.",
)
@click.option(
    "--session",
    "session_id",
    help="Use one session and its child-agent sessions. Pass 'current' for the active runtime.",
)
@click.option("--global", "global_scope", is_flag=True, help="Use all local sessions in one explicit time range.")
@click.option(
    "--period",
    type=click.Choice(["day", "week", "month", "all"]),
    help="Global evidence period.",
)
@click.option(
    "--refresh/--no-refresh",
    default=None,
    help="Refresh local telemetry before reading; the default reads the existing snapshot.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite improvement ledger.",
)
def improve(
    observation_id: str | None,
    demo: bool,
    as_json: bool,
    scope_path: Path | None,
    session_id: str | None,
    global_scope: bool,
    period: str | None,
    refresh: bool | None,
    wait: bool,
    db_path: Path,
) -> None:
    'Show scoped actionable improvements or inspect OBSERVATION_ID.'
    selectors = int(scope_path is not None) + int(session_id is not None) + int(global_scope)
    if period and not global_scope:
        raise click.UsageError('--period requires --global')
    if global_scope and not period:
        raise click.UsageError('--global requires --period')
    if selectors > 1:
        raise click.UsageError('Select --path, --session, or --global --period')
    if refresh and not demo:
        backend_submit(db_path, '/api/refresh', wait=wait, as_json=as_json)
        return
    if demo:
        resource = '/api/demo/improvements'
        params = {'observation_id': observation_id} if observation_id else {}
    elif observation_id:
        resource = '/api/findings/' + quote(observation_id, safe='')
        params = {}
    else:
        resource = '/api/improvements'
        params = {k: v for k,v in {'path': str((scope_path or Path.cwd()).resolve()) if not (session_id or global_scope) else None, 'session_id': session_id, 'global_scope': global_scope, 'period': period, 'detail': 'full' if as_json else 'summary'}.items() if v is not None}
    payload = backend_request(db_path, 'GET', resource, params=params)
    if as_json:
        echo_json(payload)
    elif observation_id:
        click.echo(payload.get('title', observation_id))
        click.echo(payload.get('summary', ''))
        for item in payload.get('evidence', []):
            click.echo('  - ' + item.get('summary_redacted', ''))
    else:
        table = Table(title='Observed Improvements', border_style='orange3')
        for column in ('ID', 'Finding', 'Impact', 'Rule score', 'State'):
            table.add_column(column)
        for item in payload.get('findings', payload.get('observations', [])):
            table.add_row(item['id'], item['title'], str(item['impact_score']),
                          f"{item['rule_score']:.2f} rule score", item['status'])
        Console(force_terminal=True).print(table)
        for limitation in payload.get('limitations', []):
            click.echo(f'Note: {limitation}')


def _render_improvement_detail(console: Console, observation, *, ledger=None) -> None:
    body = [
        f"[bold]{observation.title}[/bold]",
        observation.summary,
        "",
        f"Impact: {observation.impact_score:.0f}/100  •  Severity: {observation.severity.value}",
        (
            f"Rule score: {observation.rule_score:.2f}  •  Sessions: "
            f"{observation.scope_affected_session_count if observation.scope_affected_session_count is not None else observation.affected_session_count}"
        ),
        f"Rule: {observation.rule_id} v{observation.rule_version}",
    ]
    if observation.resolved_scope:
        body.extend(
            [
                f"Scope: {observation.resolved_scope.label}",
                f"Latest source evidence: {observation.latest_source_at or 'unknown'}",
            ]
        )
    if observation.candidate_id:
        body.extend(
            [
                "",
                f"Proposed workflow: {observation.candidate_id} ({observation.candidate_status.value})",
                f"Review: reflect workflows show {observation.candidate_id}",
            ]
        )
    console.print(Panel("\n".join(body), title=observation.id, border_style="orange3"))
    if observation.evidence:
        evidence = Table(title="Evidence", border_style="dim")
        evidence.add_column("Entity")
        evidence.add_column("Summary")
        for item in observation.evidence[:20]:
            evidence.add_row(f"{item.entity_type}:{item.entity_id}", item.summary_redacted)
        console.print(evidence)
    if ledger is not None and ledger.support_execution_units:
        units = Table(title="Supporting Execution Units", border_style="dim")
        units.add_column("Execution", style="cyan")
        units.add_column("Session")
        units.add_column("Agent")
        units.add_column("Workspace")
        units.add_column("Started")
        units.add_column("Evidence", justify="right")
        units.add_column("Why")
        for item in ledger.support_execution_units:
            units.add_row(
                item.execution_unit_id,
                item.session_id,
                item.agent or "unknown",
                item.workspace or "unknown",
                item.started_at[:19],
                str(item.evidence_count),
                item.evidence_summaries[0] if item.evidence_summaries else "",
            )
        console.print(units)
        console.print(
            "[dim]Inspect one run with: reflect usage --session <SESSION_ID> --json[/dim]"
        )


@main.command("ask")
@click.argument("question")
@click.option("--json", "as_json", is_flag=True, help="Print the answer packet as JSON.")
@click.option("--task-file", type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.option("--path", "context_path", type=click.Path(path_type=Path, exists=True))
@click.option("--skill-version", "skill_version_id", help="Exact reviewed, installed version chosen after inspecting applicability.")
@click.option(
    "--refresh/--no-refresh",
    default=None,
    help="Refresh telemetry first; the default reads an existing snapshot.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite improvement ledger.",
)
def ask(
    question: str,
    as_json: bool,
    task_file: Path | None,
    context_path: Path | None,
    skill_version_id: str | None,
    refresh: bool | None,
    wait: bool,
    db_path: Path,
) -> None:
    'Answer QUESTION from reviewed workflows, linked evidence, and scoped memory.'
    if refresh:
        backend_submit(db_path, '/api/refresh', wait=wait, as_json=as_json)
        return
    payload = backend_request(db_path, 'POST', '/api/answers', body={'question': question, 'path': str((context_path or Path.cwd()).resolve()), 'task_file': str(task_file.resolve()) if task_file else None, 'skill_version_id': skill_version_id})
    if as_json:
        echo_json(payload)
    else:
        click.echo(payload['answer'])
        for skill in payload.get('selected_skills', []):
            click.echo(skill['instructions'])
            if skill.get('instructions_truncated'):
                click.echo(f"Instructions truncated. Retrieve the exact version: reflect skills show {skill['version_id']} --view instructions")
        for limitation in payload.get('limitations', []):
            click.echo(f'Note: {limitation}')


@main.group("workflows")
def workflows() -> None:
    """Review and manage durable workflow proposals."""


_WORKFLOW_BEHAVIOR_TYPES = ("loop", "recovery", "verification", "exploration", "proven_pattern")
_WORKFLOW_STATUSES = ("pending", "approved", "stale", "rejected")


def _print_workflow_table(candidates, *, title: str = "Workflows") -> None:
    table = Table(title=title, border_style="orange3")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Behavior")
    table.add_column("Workflow")
    table.add_column("Origin")
    table.add_column("Support", justify="right")
    table.add_column("Rule score", justify="right")
    table.add_column("State")
    for candidate in candidates:
        content = candidate.content or {}
        source = content.get("source") or {}
        source_kind = str(source.get("kind") or candidate.provenance.get("source") or "")
        if source_kind in {"agent_authored", "skill_extraction"}:
            origin = f"agent draft ({source.get('agent')})" if source.get("agent") else "agent draft"
        elif source_kind == "manual_skill_file":
            origin = "imported skill"
        else:
            origin = "rule blueprint"
        table.add_row(
            candidate.id,
            str(content.get("behavior_type") or "proven_pattern").replace("_", " "),
            str(content.get("slug") or candidate.title),
            origin,
            str(candidate.support_execution_unit_count),
            f"{candidate.rule_score:.2f}",
            candidate.status.value,
        )
    Console(force_terminal=True).print(table)


@workflows.command("list")
@click.option("--json", "as_json", is_flag=True)
@click.option("--type", "behavior_type", type=click.Choice(_WORKFLOW_BEHAVIOR_TYPES))
@click.option("--status", type=click.Choice(_WORKFLOW_STATUSES))
@click.option(
    "--refresh/--no-refresh",
    default=None,
    help="Refresh telemetry first; the default reads an existing snapshot.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def workflows_list(
    as_json: bool,
    behavior_type: str | None,
    status: str | None,
    refresh: bool | None,
    wait: bool,
    db_path: Path,
) -> None:
    'List pending, active, and rolled-back workflows.'
    if refresh:
        backend_submit(db_path, '/api/refresh', wait=wait, as_json=as_json)
        return
    from reflect.improvements.models import WorkflowCandidateRecord
    payload = backend_request(db_path, 'GET', '/api/workflows', params={k:v for k,v in {'type': behavior_type, 'status': status, 'limit': 500}.items() if v is not None})
    records = payload.get('workflows', payload.get('candidates', []))
    if as_json:
        echo_json(records)
    else:
        _print_workflow_table([WorkflowCandidateRecord.model_validate(item) for item in records])


def _read_workflow_skill(path: Path, behavior_type: str) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise click.ClickException("SKILL.md must start with YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise click.ClickException("SKILL.md frontmatter is missing its closing --- line")
    metadata: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() in {"name", "description"}:
            metadata[key.strip()] = value.strip().strip("'\"")
    try:
        name = _validate_skill_name(metadata.get("name"))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    description = metadata.get("description", "").strip()
    if not description:
        raise click.ClickException("SKILL.md frontmatter requires a description")
    source_markdown = text[end + 5:].strip()
    if not source_markdown:
        raise click.ClickException("SKILL.md requires workflow instructions after frontmatter")
    return {
        "name": name,
        "description": description,
        "content": source_markdown,
        "behavior_type": behavior_type,
        "source_kind": "manual_skill_file",
    }


@workflows.command("add")
@click.argument("skill_file", required=False, type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.option("--finding", "finding_id", help="Create a draft from a finding and preserve its measurement provenance.")
@click.option("--type", "behavior_type", type=click.Choice(_WORKFLOW_BEHAVIOR_TYPES), default="proven_pattern", show_default=True)
@click.option(
    "--source-agent",
    metavar="NAME",
    help="Record NAME as the coding agent that authored this draft.",
    shell_complete=_complete_skill_agent_cli,
)
@click.option(
    "--from-workflow",
    "source_workflow_id",
    metavar="ID",
    help="Link the draft to an existing workflow's bounded source-session evidence.",
    shell_complete=complete_workflow_id,
)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def workflows_add(
    skill_file: Path | None,
    finding_id: str | None,
    behavior_type: str,
    source_agent: str | None,
    source_workflow_id: str | None,
    db_path: Path,
) -> None:
    'Stage an existing SKILL.md as a pending workflow; do not install it.'
    if finding_id:
        if skill_file or source_workflow_id:
            raise click.UsageError('--finding cannot be combined with SKILL_FILE or --from-workflow')
        context = backend_request(db_path, 'GET', '/api/findings/' + quote(finding_id, safe='') + '/workflow-draft')
        result = backend_request(db_path, 'POST', '/api/workflows', body={'finding_id': finding_id, 'content': context['content']})
    else:
        if skill_file is None:
            raise click.UsageError('Pass SKILL_FILE or --finding ID')
        result = backend_request(db_path, 'POST', '/api/workflow-imports', body={'skill': _read_workflow_skill(skill_file, behavior_type), 'source_agent': source_agent, 'source_workflow_id': source_workflow_id})
    echo_json(result)
    if source_agent:
        click.echo(f'Authorship: agent draft ({source_agent})' + (f' from {source_workflow_id}' if source_workflow_id else ''))
    click.echo('Nothing was installed. Review the exact project preview before applying.')


@workflows.command("show")
@click.argument("candidate_id", shell_complete=complete_workflow_id)
@click.option("--json", "as_json", is_flag=True)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def workflows_show(candidate_id: str, as_json: bool, db_path: Path) -> None:
    'Show a workflow proposal and its review state.'
    candidate = backend_request(db_path, 'GET', '/api/workflows/' + quote(candidate_id, safe=''))
    candidate['preview'] = backend_request(db_path, 'GET', '/api/workflows/' + quote(candidate_id, safe='') + '/preview', params={'project_root': str(Path.cwd())})
    if as_json:
        echo_json(candidate)
    else:
        click.echo(candidate['title'])
        click.echo(candidate['preview'].get('target_path', ''))
        click.echo(candidate['preview'].get('diff', ''))
        for risk in candidate['preview'].get('warnings', []):
            click.echo(f'Note: {risk}')
        click.echo(f'Enable: reflect workflows apply {candidate_id}')


@workflows.command("apply")
@click.argument("candidate_id", shell_complete=complete_workflow_id)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def workflows_apply(candidate_id: str, db_path: Path) -> None:
    'Approve and apply CANDIDATE_ID as a repo-local skill.'
    preview = backend_request(db_path, 'GET', '/api/workflows/' + quote(candidate_id, safe='') + '/preview', params={'project_root': str(Path.cwd())})
    result = backend_request(db_path, 'POST', '/api/workflows/' + quote(candidate_id, safe='') + '/apply', body={'project_root': str(Path.cwd()), 'review': {key:preview[key] for key in ('revision_hash','target_path','previous_hash','proposed_hash')}})
    click.echo(f"Applied {candidate_id} at {result['target_path']}")
    click.echo(f'Rollback: reflect workflows rollback {candidate_id}')


@workflows.command("rollback")
@click.argument("candidate_id", shell_complete=complete_workflow_id)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def workflows_rollback(candidate_id: str, db_path: Path) -> None:
    'Roll back the active application of CANDIDATE_ID.'
    result = backend_request(db_path, 'POST', '/api/workflows/' + quote(candidate_id, safe='') + '/rollback', body={})
    click.echo(f"Rolled back {candidate_id} at {result['target_path']}")


from reflect.cli.backend import register_workflow_dispositions

register_workflow_dispositions(workflows)


@main.group("loops", invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True)
@click.option("--kind", type=click.Choice(["agent_native", "stalled", "productive"]))
@click.option(
    "--status",
    type=click.Choice(["detected", "acknowledged", "promoted", "dismissed", "resolved"]),
)
@click.option(
    "--refresh/--no-refresh",
    default=None,
    help="Refresh loop detection first; the default reads the existing loop registry.",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
@click.pass_context
def loops(
    ctx: click.Context,
    as_json: bool,
    kind: str | None,
    status: str | None,
    refresh: bool | None,
    wait: bool,
    db_path: Path,
) -> None:
    'Inspect agent-native continuations and observed behavioral loops.'
    if ctx.invoked_subcommand:
        return
    if refresh:
        backend_submit(db_path, '/api/refresh', wait=wait, as_json=as_json)
        return
    payload = backend_request(db_path, 'GET', '/api/loops', params={k:v for k,v in {'kind': kind, 'status': status, 'limit': 500}.items() if v is not None})
    if as_json:
        echo_json(payload)
    else:
        from reflect.improvements.models import LoopRecord
        _print_loops([LoopRecord.model_validate(item) for item in payload['loops']])


def _print_loops(records, *, refresh: dict[str, int] | None = None) -> None:
    table = Table(title="Observed Loops", border_style="orange3")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Kind")
    table.add_column("Loop")
    table.add_column("Sessions", justify="right")
    table.add_column("Occurrences", justify="right")
    table.add_column("Rule score", justify="right")
    table.add_column("State")
    for item in records:
        table.add_row(
            item.id,
            item.kind.value,
            item.title,
            str(item.affected_session_count),
            str(item.occurrence_count),
            f"{item.rule_score:.2f}",
            item.status.value,
        )
    Console(force_terminal=True).print(table)
    if refresh:
        if refresh.get("prepared"):
            click.echo("Refreshed telemetry and the loop registry.")
            return
        click.echo(
            f"Detected {refresh.get('agent_native', 0)} agent-native, "
            f"{refresh.get('stalled', 0)} stalled, and "
            f"{refresh.get('productive', 0)} productive loop pattern(s)."
        )




@loops.command("show")
@click.argument("loop_id", shell_complete=complete_loop_id)
@click.option("--json", "as_json", is_flag=True)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
def loops_show(loop_id: str, as_json: bool, db_path: Path) -> None:
    "Show one loop's classification and bounded source-session evidence."
    from reflect.improvements.models import LoopDetail
    payload = backend_request(db_path, 'GET', '/api/loops/' + quote(loop_id, safe=''))
    detail = LoopDetail.model_validate(payload)
    if as_json:
        echo_json(detail.model_dump(mode="json"))
        return
    loop = detail.loop
    click.echo(f"{loop.title} ({loop.id})")
    click.echo(
        f"Kind: {loop.kind.value} · State: {loop.status.value} · "
        f"Rule score: {loop.rule_score:.2f}"
    )
    click.echo(loop.summary)
    if loop.kind.value == "agent_native":
        click.echo(
            f"{loop.affected_session_count} session(s) · "
            f"{loop.occurrence_count} native continuation signal(s)"
        )
    else:
        click.echo(
            f"{loop.affected_session_count} session(s) · "
            f"{loop.occurrence_count} repeated action(s) · "
            f"{loop.state_change_count} observed state change(s)"
        )
    for occurrence in detail.occurrences[:20]:
        outcome = f" · {occurrence.outcome}" if occurrence.outcome else ""
        click.echo(
            f"  {occurrence.session_id} · {occurrence.repeat_count} repeats · "
            f"{occurrence.error_count} errors{outcome}"
        )


@loops.command("build")
@click.argument("loop_id", shell_complete=complete_loop_id)
@click.option(
    "--agent",
    default=None,
    help="Coding-agent CLI used to author the skill draft.",
    shell_complete=_complete_skill_agent_cli,
)
@click.option("--json", "as_json", is_flag=True)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the durable background job.")
def loops_build(loop_id: str, agent: str | None, as_json: bool, db_path: Path, wait: bool = True) -> None:
    'Ask an agent to draft one pending skill from a selected loop.'
    project_root = str(Path.cwd().resolve())
    selected = _resolve_skills_agent(db_path, project_root, agent, interactive=not as_json)
    backend_submit(db_path, '/api/loops/' + quote(loop_id, safe='') + '/build',
                   {'agent': selected, 'project_root': project_root}, wait=wait, as_json=as_json)


@main.command("feedback")
@click.argument("session_id", shell_complete=complete_session_id)
@click.option(
    "--outcome",
    type=click.Choice(["good", "bad", "no-change-correct", "corrected"], case_sensitive=False),
    required=True,
)
@click.option("--reason", default=None, help="Optional concise reason; stored only in the local database.")
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the refresh job to finish.")
@click.option(
    "--refresh/--no-refresh",
    default=False,
    help="Explicitly ingest telemetry before recording; never refreshes by default.",
)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def feedback(
    session_id: str,
    outcome: str,
    reason: str | None,
    wait: bool,
    refresh: bool,
    db_path: Path,
) -> None:
    'Record an explicit outcome for SESSION_ID.'
    if refresh:
        backend_submit(db_path, '/api/refresh', wait=wait)
        return
    echo_json(backend_request(db_path, 'POST', '/api/feedback/' + quote(session_id, safe=''), body={'outcome': outcome.lower(), 'reason': reason}))


def _report_server_daemon(
    *,
    db_path: Path,
    otlp_traces: Path | None = None,
    refresh: bool = False,
):
    from reflect.report_server import ReportServerConfig, ReportServerDaemon

    port = int(os.environ.get("REFLECT_PORT", "8765"))
    config = ReportServerConfig(
        port=port,
        db_path=db_path.expanduser().resolve(),
        otlp_traces=otlp_traces.expanduser().resolve() if otlp_traces is not None else None,
        refresh=refresh,
        refresh_interval_seconds=refresh_interval_from_env(),
    )
    return ReportServerDaemon(config, state_dir=REFLECT_HOME / "state")


def _start_background_report_server(
    *,
    db_path: Path,
    otlp_traces: Path | None = None,
    refresh: bool,
) -> None:
    import webbrowser

    from rich.console import Console

    daemon = _report_server_daemon(
        db_path=db_path,
        otlp_traces=otlp_traces,
        refresh=refresh,
    )
    console = Console(force_terminal=True)
    if (
        not refresh
        and not daemon.status().running
        and not has_sql_report_snapshot(db_path)
    ):
        raise click.ClickException(
            f"No report snapshot found at {db_path}. "
            "Run `reflect server --refresh start` to create one."
        )
    existing_status = daemon.status()
    if refresh and existing_status.running and not existing_status.refresh:
        console.print("[yellow]Restarting the snapshot-only report server with refresh enabled.[/]")
        daemon.stop()
    try:
        pid, started = daemon.start()
    except RuntimeError as exc:
        status = daemon.status()
        console.print(f"[yellow]{exc}.[/]")
        console.print(f"  Existing address: [link={status.url}]{status.url}[/link]")
        console.print("  Choose another port with REFLECT_PORT=<port> reflect")
        return
    status = daemon.status()
    if started:
        console.print(f"[green]\u2713[/] Reflect dashboard started in the background (PID {pid})")
    else:
        console.print(f"[green]\u2713[/] Reflect dashboard is already running (PID {pid})")
        if refresh:
            try:
                refresh_result = daemon.request_refresh()
            except (OSError, RuntimeError, ValueError) as exc:
                console.print(f"[yellow]Could not request a dashboard refresh: {exc}[/]")
            else:
                refresh_state = refresh_result.get("preparation") or {}
                state = refresh_state.get("state", "requested") if isinstance(refresh_state, dict) else "requested"
                console.print(f"  Refresh:   {state}")
        webbrowser.open(status.url)
    console.print(f"  Dashboard: [link={status.url}]{status.url}[/link]")
    console.print(f"  Log:       {status.log_file}")
    if status.refresh:
        console.print(f"  Refresh:   every {status.refresh_interval_seconds} seconds")
    console.print("  Manage:    reflect server status | reflect server stop")


# ---------------------------------------------------------------------------
# Skills command
# ---------------------------------------------------------------------------

_DISCOVERY_HARNESSES = '/api/discovery/harnesses'


def _interactive_pick(
    items: list[str],
    *,
    multi: bool,
) -> list[int]:
    """Raw-terminal interactive picker. Returns list of selected indices.

    *multi=True*: space to toggle checkboxes, all start checked.
    *multi=False*: radio — arrows move cursor, Enter confirms.

    Falls back to a Click prompt when stdin is not a TTY or when the platform
    does not support raw-terminal mode (e.g. Windows without ``tty``/``termios``).
    """
    import sys

    n = len(items)
    if not sys.stdin.isatty():
        return list(range(n)) if multi else [0]

    try:
        import termios
        import tty
    except ImportError:
        # Platform (e.g. Windows) does not support raw-terminal mode.
        hint = "type one label" if not multi else "comma-separated labels, empty=all"
        click.echo(hint)
        label_map = {_agent_key(label): index for index, label in enumerate(items)}
        for label in items:
            click.echo(f"  - {label}")
        if multi:
            raw = click.prompt("Select by label (empty for all)", default="", show_default=False)
            if not raw.strip():
                return list(range(n))
            picked = []
            for part in raw.split(","):
                key = _agent_key(part.strip())
                if key in label_map:
                    picked.append(label_map[key])
            return sorted(set(picked)) or list(range(n))
        choice = click.prompt("Select by label", default=items[0], show_default=True)
        return [label_map.get(_agent_key(choice), 0)]

    from rich.console import Console as _Console

    selected = [True] * n if multi else [False] * n
    if not multi:
        selected[0] = True
    cursor = 0

    hint = (
        "[dim]↑↓ move  Space toggle  a=all  n=none  Enter confirm[/dim]"
        if multi
        else "[dim]↑↓ move  Enter confirm[/dim]"
    )

    _in_raw_mode = False

    def _render() -> int:
        """Render the list and return the number of lines printed."""
        buf = io.StringIO()
        buf_con = _Console(file=buf, force_terminal=True, highlight=False)
        buf_con.print(hint)
        lines = 1
        buf_con.print()
        lines += 1
        for i, label in enumerate(items):
            arrow = "▶ " if i == cursor else "  "
            mark = "[green]●[/green]" if selected[i] else "[dim]○[/dim]"
            if i == cursor:
                buf_con.print(f"  {arrow}{mark} [bold]{label}[/bold]")
            else:
                buf_con.print(f"  {arrow}{mark} {label}")
            lines += 1
        output = buf.getvalue()
        if _in_raw_mode:
            # In raw mode \n only moves down — no carriage return — causing a
            # staircase. Replace with \r\n so each line starts at column 0.
            output = output.replace("\n", "\r\n")
        sys.stdout.write(output)
        sys.stdout.flush()
        return lines

    lines_drawn = _render()

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        _in_raw_mode = True
        while True:
            sys.stdout.write(f"\033[{lines_drawn}A\033[J")
            sys.stdout.flush()
            lines_drawn = _render()
            ch = sys.stdin.read(1)
            if ch in ("\r", "\n"):
                break
            elif ch == " " and multi:
                selected[cursor] = not selected[cursor]
            elif ch == "a" and multi:
                selected = [True] * n
            elif ch == "n" and multi:
                selected = [False] * n
            elif ch == "\x1b":
                seq = sys.stdin.read(2)
                if seq == "[A":  # up arrow
                    cursor = (cursor - 1) % n
                    if not multi:
                        selected = [False] * n
                        selected[cursor] = True
                elif seq == "[B":  # down arrow
                    cursor = (cursor + 1) % n
                    if not multi:
                        selected = [False] * n
                        selected[cursor] = True
            elif ch == "\x03":
                raise KeyboardInterrupt
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    return [i for i, s in enumerate(selected) if s]


def _resolve_skills_agent(db_path: Path, project_root: str, agent: str | None, *, interactive: bool) -> str:
    if agent is not None and agent not in _SKILL_AGENT_CLI_NAMES:
        supported = ', '.join(_SKILL_AGENT_CLI_NAMES)
        if shutil.which(agent) is None:
            raise click.ClickException(
                f"Agent CLI '{agent}' was not found on PATH. Supported names: {supported}."
            )
        raise click.ClickException(f"Unsupported skill agent CLI: {agent}. Choose one of: {supported}")

    params = {'project_root': project_root}
    if agent is not None:
        params['agent'] = agent
    options = backend_request(db_path, 'GET', _DISCOVERY_HARNESSES, params=params)
    harnesses = {item['id']: item for item in options['harnesses']}
    if agent is not None:
        selected = harnesses.get(agent)
        if selected is None:
            raise click.ClickException(f"Unsupported skill agent CLI: {agent}.")
        if not selected['available']:
            raise click.ClickException(selected['reason'])
        return agent

    available = [key for key, item in harnesses.items() if item['available']]
    if not available:
        raise click.ClickException(
            "No supported agent CLI found. Run `reflect skills harnesses` to see availability."
        )
    preferred = options['preferred']
    if preferred in available:
        return preferred
    if len(available) == 1:
        return available[0]
    if not interactive or not sys.stdin.isatty():
        raise click.ClickException(f"Multiple authoring CLIs are available. Pass --agent with one of: {', '.join(available)}.")

    click.echo('Choose an agent to author skills for this project.')
    labels = [f"{harnesses[key]['label']} ({key})" for key in available]
    selected = available[_interactive_pick(labels, multi=False)[0]]
    backend_request(db_path, 'PUT', _DISCOVERY_HARNESSES + '/preference',
                    body={'project_root': project_root, 'agent': selected})
    return selected





# Strict kebab-case: lowercase letters, digits, and hyphens only; 1-64 chars.
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$|^[a-z0-9]$")


def _validate_skill_name(name: object) -> str:
    """Return *name* if it is a safe path component, otherwise raise ``ValueError``."""
    if not isinstance(name, str):
        raise ValueError(f"Skill name must be a string, got {type(name).__name__!r}")
    if not _SKILL_NAME_RE.match(name):
        raise ValueError(
            f"Skill name {name!r} is not a valid kebab-case identifier "
            "(use lowercase letters, digits, and hyphens only; 1-64 chars)"
        )
    return name


@main.group(invoke_without_command=True)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite store used to derive SQL graph evidence for skill extraction.",
)
@click.option("--json", "as_json", is_flag=True, help="Return the Skills v2 registry as JSON.")
@click.option("--query", help="Search indexed skill metadata without selecting instructions.")
@click.option("--match-mode", type=click.Choice(["all_terms", "any_terms"]), default="all_terms",
              show_default=True, help="Use any_terms for task-language queries; applicability stays unassessed.")
@click.option(
    "--status",
    "lifecycle",
    type=click.Choice(["pending", "active", "stale", "retired", "rejected"]),
    help="Filter the registry by lifecycle state.",
)
@click.pass_context
def skills(
    ctx: click.Context,
    db_path: Path,
    as_json: bool,
    lifecycle: str | None,
    query: str | None,
    match_mode: str,
) -> None:
    'Inspect the durable Skills v2 registry without reconciling sources.'
    if ctx.invoked_subcommand:
        return
    if query is None:
        payload = backend_request(db_path, 'GET', '/api/skills', params={k:v for k,v in {'status': lifecycle, 'limit': 500}.items() if v is not None})
    else:
        payload = backend_request(db_path, 'GET', '/api/skill-search', params={k:v for k,v in {
            'query': query, 'match_mode': match_mode, 'lifecycle': lifecycle}.items() if v is not None})
    if as_json:
        echo_json(payload)
    else:
        from reflect.improvements.models import SkillRecord
        _print_skill_registry([SkillRecord.model_validate(item) for item in payload['skills']])
        if query is not None:
            click.echo("Lexical retrieval; applicability unassessed. Inspect an exact version before selecting it.")
            for skill in payload['skills']:
                terms = payload['matched_query_terms'].get(skill['id'], [])
                click.echo(f"{skill['slug']}: matched terms: {', '.join(terms) or '(browse)'}")
            if payload['truncated']:
                click.echo("Results are bounded; refine the query or filters to inspect other candidates.")


@skills.command("sync")
@click.option(
    "--path",
    "scan_paths",
    type=click.Path(path_type=Path),
    multiple=True,
    help="Additional skill root or SKILL.md to reconcile into the registry.",
)
@click.option(
    "--status",
    "lifecycle",
    type=click.Choice(["pending", "active", "stale", "retired", "rejected"]),
    help="Filter the returned registry by lifecycle state.",
)
@click.option("--json", "as_json", is_flag=True, help="Print the sync result as JSON.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the durable background job.")
def skills_sync(
    scan_paths: tuple[Path, ...],
    lifecycle: str | None,
    as_json: bool,
    db_path: Path,
    wait: bool = True) -> None:
    'Reconcile skill files, workflow drafts, usage, and measurements.'
    backend_submit(db_path, '/api/skills/sync', {'scan_paths': [str(p.resolve()) for p in (scan_paths or _default_skill_scan_paths())], 'lifecycle': lifecycle}, wait=wait, as_json=as_json)




def _default_skill_scan_paths() -> list[Path]:
    roots = [
        Path.cwd() / ".agents" / "skills",
        Path.home() / ".agents" / "skills",
        Path.home() / ".codex" / "skills",
        Path.home() / ".claude" / "skills",
        Path.home() / ".cursor" / "skills",
    ]
    for agent_info in _detect_agents():
        global_path = agent_info.get("global_path")
        if global_path:
            roots.append(Path(str(global_path)))
    unique: dict[str, Path] = {}
    for root in roots:
        resolved = root.expanduser().resolve()
        if resolved.exists():
            unique[str(resolved)] = resolved
    return list(unique.values())


def _print_skill_registry(records, *, refresh: dict[str, int] | None = None) -> None:
    table = Table(title="Skills v2", border_style="orange3")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Skill")
    table.add_column("Origin")
    table.add_column("Version", justify="right")
    table.add_column("Evidence", justify="right")
    table.add_column("Installs", justify="right")
    table.add_column("Uses", justify="right")
    table.add_column("Measures", justify="right")
    table.add_column("State")
    for item in records:
        origin = item.origin.value.replace("_", " ")
        if item.source_agent:
            origin = f"{origin} ({item.source_agent})"
        table.add_row(
            item.id,
            item.slug,
            origin,
            str(item.current_version or "—"),
            str(item.evidence_count),
            str(item.installation_count),
            str(item.usage_count),
            str(item.measurement_count),
            item.lifecycle_state.value,
        )
    Console(force_terminal=True).print(table)
    if refresh:
        click.echo(
            "Synced "
            f"{refresh.get('filesystem_skills', 0)} filesystem skill(s), "
            f"{refresh.get('workflow_skills', 0)} internal workflow implementation(s), and "
            f"{refresh.get('usage', 0)} observed usage link(s)."
        )


@skills.command('harnesses')
@click.option('--project-root', type=click.Path(path_type=Path), default=Path.cwd)
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state' / 'reflect.db')
@click.option('--json', 'as_json', is_flag=True)
def skills_harnesses(project_root: Path, db_path: Path, as_json: bool) -> None:
    """List local authoring CLIs and the preference for this project."""
    options = backend_request(db_path, 'GET', _DISCOVERY_HARNESSES,
                              params={'project_root': str(project_root.expanduser().resolve())})
    if as_json:
        echo_json(options)
        return
    for harness in options['harnesses']:
        status = 'available' if harness['available'] else harness['reason']
        preferred = ' · preferred' if options['preferred'] == harness['id'] else ''
        click.echo(f"{harness['label']} ({harness['id']}) · {status}{preferred}")


@skills.command("discover")
@click.option("--otlp-traces", type=click.Path(path_type=Path), default=None)
@click.option("--sessions-dir", type=click.Path(path_type=Path), default=None)
@click.option("--spans-dir", type=click.Path(path_type=Path), default=None)
@click.option(
    "--period",
    type=click.Choice(["day", "week", "month", "all"]),
    default="week",
    show_default=True,
    help="Evidence period.",
)
@click.option(
    "--refresh/--no-refresh",
    default=None,
    help="Refresh SQLite evidence first; the default reuses an existing snapshot.",
)
@click.option("--demo", is_flag=True)
@click.option("--maintenance", is_flag=True, help="Propose evidence-linked skill reuse, updates or new drafts; review before deployment.")
@click.option("--agent", default=None, shell_complete=_complete_skill_agent_cli)
@click.option("--yes", "yes", is_flag=True, help="Run without interactive selection.")
@click.option("--json", "as_json", is_flag=True, help="Return the durable job as JSON.")
@click.option("--project-root", type=click.Path(path_type=Path), default=Path.cwd)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the durable background job.")
def skills_discover(
    otlp_traces: Path | None,
    sessions_dir: Path | None,
    spans_dir: Path | None,
    period: str,
    refresh: bool | None,
    demo: bool,
    maintenance: bool,
    agent: str | None,
    yes: bool,
    as_json: bool,
    project_root: Path,
    db_path: Path,
    wait: bool = True) -> None:
    'Use a coding agent to discover evidence-backed pending skill drafts.'
    project = str(project_root.expanduser().resolve())
    selected = _resolve_skills_agent(db_path, project, agent, interactive=not (yes or as_json))
    backend_submit(db_path, '/api/skills/discover', {
        'agent': selected, 'project_root': project, 'period': period,
        'refresh': bool(refresh),
        'otlp_traces': str(otlp_traces.resolve()) if otlp_traces else None,
        'sessions_dir': str(sessions_dir.resolve()) if sessions_dir else None,
        'spans_dir': str(spans_dir.resolve()) if spans_dir else None, 'demo': demo,
        **({'maintenance': True} if maintenance else {}),
    }, wait=wait, as_json=as_json)


@skills.command("learning")
@click.argument("entity_id")
@click.option("--json", "as_json", is_flag=True)
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
def skills_learning(entity_id: str, as_json: bool, db_path: Path) -> None:
    "Inspect a task's automatic maintenance assessment and evidence graph."
    payload = backend_request(db_path, 'GET', '/api/entities/' + quote(entity_id, safe=''))
    kind = payload.get('kind')
    entity = payload.get('entity') or {}
    assessment = entity.get('learning') if kind == 'task_run' else entity if kind == 'skill_completion_assessment' else None
    if not payload.get('found') or assessment is None:
        raise click.ClickException('No recorded skill-completion assessment was found.')
    if as_json:
        echo_json(assessment)
        return
    click.echo(f"{assessment['task_run_id']} · {assessment['evidence_state']}")
    for decision in assessment['decisions']:
        base = decision.get('base')
        suffix = f" · {base['version_id']}" if base else ''
        click.echo(f"{decision['action']}: {decision['reason']}{suffix}")
    if assessment['authoring_required']:
        click.echo('A reviewed instruction proposal is still required; no authoring was started.')


@skills.command("show")
@click.argument("skill_id", shell_complete=complete_skill_id)
@click.option("--json", "as_json", is_flag=True)
@click.option("--view", type=click.Choice(["full", "applicability", "instructions"]), default="full",
              help="Compact views require an exact skill version ID.")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
def skills_show(skill_id: str, as_json: bool, db_path: Path, view: str) -> None:
    "Show a skill's versions, evidence, installations, and usage summary."
    from reflect.improvements.models import SkillDetail
    if view != "full":
        payload = backend_request(db_path, 'GET', '/api/entities/' + quote(skill_id, safe=''), params={'view': view})
        if as_json:
            echo_json(payload)
        elif not payload.get('found'):
            raise click.ClickException('Skill version not found.')
        elif view == "instructions":
            click.echo(payload['entity']['version']['content_markdown'], nl=False)
        else:
            entity = payload['entity']
            click.echo(f"{entity['slug']} ({entity['version_id']})")
            click.echo(entity['description'])
            click.echo("Applicability: unassessed. Confirm all preconditions before use.")
            for key, label in (('preconditions', 'Requires'), ('abstain_when', 'Abstain')):
                for value in entity[key]:
                    click.echo(f"  {label}: {value}")
            if entity['preview_truncated']:
                click.echo("Preview incomplete; inspect the full version before deciding.")
            elif not entity['conditions_available']:
                click.echo("Conditions unavailable; inspect the full version before deciding.")
        return
    payload = backend_request(db_path, 'GET', '/api/skills/' + quote(skill_id, safe=''))
    detail = SkillDetail.model_validate({key: value for key, value in payload.items() if key in SkillDetail.model_fields})
    pending = payload.get('analysis_pending', False)
    if as_json:
        echo_json({**detail.model_dump(mode="json"),
                   "analysis_state": "pending" if pending else "ready",
                   "analysis_pending": pending, "evidence_state": "recorded" if pending else "current"})
        return
    if pending:
        click.echo("Recorded evidence; current analysis and impact validation is pending.")
    skill = detail.skill
    click.echo(f"{skill.slug} ({skill.id})")
    click.echo(f"State: {skill.lifecycle_state.value} · Origin: {skill.origin.value}")
    click.echo(
        f"Versions: {skill.version_count} · Evidence: {skill.evidence_count} · "
        f"Installs: {skill.installation_count} · Uses: {skill.usage_count} · "
        f"Measurements: {skill.measurement_count}"
    )
    click.echo(skill.description)
    for version in detail.versions:
        source = version.source_kind
        if version.source_agent:
            source = f"{source} ({version.source_agent})"
        click.echo(f"  v{version.version} {version.status.value} · {source} · {version.content_hash[:12]}")
    for installation in detail.installations:
        click.echo(f"  {installation.status} · {installation.target_kind} · {installation.path}")


@skills.command('preview')
@click.argument('skill_id', shell_complete=complete_skill_id)
@click.option('--project-root', type=click.Path(path_type=Path), default=Path.cwd)
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state' / 'reflect.db')
@click.option('--json', 'as_json', is_flag=True)
def skills_preview(skill_id: str, project_root: Path, db_path: Path, as_json: bool) -> None:
    """Show the exact proposed repository-local skill change."""
    preview = backend_request(db_path, 'GET', '/api/skills/' + quote(skill_id, safe='') + '/preview',
                              params={'project_root': str(project_root.expanduser().resolve())})
    if as_json:
        echo_json(preview)
        return
    click.echo(f"{preview['change_kind']} · {preview['target_path']}")
    if preview['diff']:
        click.echo(preview['diff'], nl=False)


@skills.command('dismiss')
@click.argument('skill_id', shell_complete=complete_skill_id)
@click.option('--db-path', type=click.Path(path_type=Path), default=REFLECT_HOME / 'state' / 'reflect.db')
def skills_dismiss(skill_id: str, db_path: Path) -> None:
    """Dismiss a pending Reflect skill draft."""
    echo_json(backend_request(db_path, 'POST', '/api/skills/' + quote(skill_id, safe='') + '/dismiss', body={}))


@skills.command("apply")
@click.argument("skill_id", shell_complete=complete_skill_id)
@click.option("--project-root", type=click.Path(path_type=Path), default=Path.cwd)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
def skills_apply(skill_id: str, project_root: Path, db_path: Path) -> None:
    'Apply a reviewed pending skill version to a Git repository.'
    echo_json(backend_request(db_path, 'POST', '/api/skills/' + quote(skill_id, safe='') + '/apply', body={'project_root': str(project_root.resolve())}))


@skills.command("rollback")
@click.argument("skill_id", shell_complete=complete_skill_id)
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
)
def skills_rollback(skill_id: str, db_path: Path) -> None:
    'Roll back the active installation owned by a Reflect skill version.'
    echo_json(backend_request(db_path, 'POST', '/api/skills/' + quote(skill_id, safe='') + '/rollback', body={}))


# ---------------------------------------------------------------------------
# Setup command
# ---------------------------------------------------------------------------

_HOOK_EVENTS = [
    "SessionStart", "SessionEnd",
    "SubagentStart", "SubagentStop",
    "UserPromptSubmit", "Stop",
]
_HOOK_EVENTS_WITH_MATCHER = [
    "PreToolUse", "PostToolUse", "PostToolUseFailure",
]


# Pin to a specific release tag so skill distribution is reproducible.
# Update this when a new opentelemetry-skill release should be adopted.
_OTEL_SKILL_REF = "main"  # TODO: pin to a release tag once the project cuts one
_OTEL_SKILL_ZIP = f"https://github.com/o11y-dev/opentelemetry-skill/archive/refs/heads/{_OTEL_SKILL_REF}.zip"


def _fetch_opentelemetry_skill(console) -> Path | None:
    """Download opentelemetry-skill from GitHub and cache it. Returns the skill dir or None."""
    # Derive from current REFLECT_HOME at call time so test patches take effect.
    skill_dir = REFLECT_HOME / "cache" / "opentelemetry-skill" / _OTEL_SKILL_REF
    if (skill_dir / "SKILL.md").exists():
        console.print(f"  [green]\u2713[/] opentelemetry-skill already cached ({skill_dir})")
        return skill_dir

    console.print("  [yellow]\u2022[/] Fetching opentelemetry-skill from GitHub...")
    try:
        with urllib_request.urlopen(_OTEL_SKILL_ZIP, timeout=30) as resp:
            data = resp.read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            # The zip contains a single top-level dir like "opentelemetry-skill-main/"
            top = next(n for n in zf.namelist() if n.endswith("/") and n.count("/") == 1)
            if skill_dir.exists():
                shutil.rmtree(skill_dir)
            skill_dir.mkdir(parents=True, exist_ok=True)
            skill_root = skill_dir.resolve()
            for member in zf.namelist():
                if member == top or not member.startswith(top):
                    continue
                rel = member[len(top):]
                dest = skill_dir / rel
                resolved_dest = dest.resolve()
                if os.path.commonpath([str(skill_root), str(resolved_dest)]) != str(skill_root):
                    raise ValueError(f"Unsafe path in opentelemetry-skill archive: {member}")
                if member.endswith("/"):
                    resolved_dest.mkdir(parents=True, exist_ok=True)
                else:
                    resolved_dest.parent.mkdir(parents=True, exist_ok=True)
                    resolved_dest.write_bytes(zf.read(member))
        if (skill_dir / "SKILL.md").exists():
            console.print(f"  [green]\u2713[/] Fetched opentelemetry-skill \u2192 {skill_dir}")
            return skill_dir
        console.print("  [red]\u2717[/] opentelemetry-skill fetched but SKILL.md not found")
        return None
    except Exception as exc:
        console.print(f"  [red]\u2717[/] Failed to fetch opentelemetry-skill: {exc}")
        return None


def _agent_key(name: str) -> str:
    return name.lower().replace(" ", "-")


def _agent_selection_keys(agent: dict) -> set[str]:
    keys = {_agent_key(str(agent["name"]))}
    keys.update(_agent_key(str(alias)) for alias in agent.get("setup_aliases", []))
    return keys


def _setup_agent_alias_map(agents: list[dict]) -> dict[str, str]:
    alias_map: dict[str, str] = {}
    for agent in agents:
        canonical = _agent_key(str(agent["name"]))
        for key in _agent_selection_keys(agent):
            alias_map[key] = canonical
    return alias_map


def _resolve_setup_agent_name_keys(
    agent_names: tuple[str, ...],
    detected_agents: list[dict],
) -> tuple[set[str], set[str]]:
    alias_map = _setup_agent_alias_map(detected_agents)
    selected: set[str] = set()
    unknown: set[str] = set()
    for name in agent_names:
        key = _agent_key(name)
        canonical = alias_map.get(key)
        if canonical is None:
            unknown.add(key)
        else:
            selected.add(canonical)
    return selected, unknown


def _filter_agents_by_keys(agents: list[dict], keys: set[str] | None) -> list[dict]:
    if keys is None:
        return agents
    return [agent for agent in agents if _agent_key(str(agent["name"])) in keys]


def _distribute_skills(
    console,
    *,
    selected_agent_names: set[str] | None = None,
    local_agent_names: set[str] | None = None,
) -> None:
    """Distribute the Reflect helpers and OpenTelemetry skill to detected agents."""
    # Bundle reflect core skills for automatic setup distribution.
    bundled_skills_dir = Path(__file__).parent / "data" / "skills"

    available_skills: dict[str, Path] = {}

    reflect_skill = bundled_skills_dir / "reflect"
    if (reflect_skill / "SKILL.md").exists():
        available_skills["reflect"] = reflect_skill

    reflect_skills_helper = bundled_skills_dir / "reflect-skills"
    if (reflect_skills_helper / "SKILL.md").exists():
        available_skills["reflect-skills"] = reflect_skills_helper

    reflect_usage_helper = bundled_skills_dir / "reflect-usage"
    if (reflect_usage_helper / "SKILL.md").exists():
        available_skills["reflect-usage"] = reflect_usage_helper

    history_helper = bundled_skills_dir / "reflect-history"
    if (history_helper / "SKILL.md").exists():
        available_skills["reflect-history"] = history_helper

    otel_skill = _fetch_opentelemetry_skill(console)
    if otel_skill:
        available_skills["opentelemetry-skill"] = otel_skill

    if not available_skills:
        console.print("  [yellow]\u2022[/] No skills available to distribute.")
        return

    def _remove_legacy_skill_aliases(skill_base: Path) -> None:
        legacy = skill_base / "skills"
        if "reflect-skills" in available_skills and legacy.exists():
            shutil.rmtree(legacy)

    # Filter detected agents
    detected_agents = _filter_agents_by_keys(
        [a for a in _detect_agents() if a.get("detected")],
        selected_agent_names,
    )
    local_agent_names = local_agent_names or set()

    written_global_paths: set[Path] = set()
    for agent in detected_agents:
        # 1. Global path (expanded from ~/...)
        try:
            global_skill_path = Path(agent["global_path"]).expanduser()
            resolved_global_skill_path = global_skill_path.resolve()
            if resolved_global_skill_path in written_global_paths:
                console.print(
                    f"  [dim]•[/] {agent['name']}: global path already populated ({global_skill_path})"
                )
            else:
                written_global_paths.add(resolved_global_skill_path)
                global_skill_path.mkdir(parents=True, exist_ok=True)
                for skill_name, skill_src in available_skills.items():
                    dest = global_skill_path / skill_name
                    if dest.exists():
                        shutil.rmtree(dest)
                    shutil.copytree(skill_src, dest)
                _remove_legacy_skill_aliases(global_skill_path)
                console.print(f"  [green]\u2713[/] Distributed skills to [bold]{agent['name']}[/] global path")
        except Exception as e:
            console.print(f"  [red]\u2717[/] Failed to distribute to {agent['name']} global: {e}")

        if _agent_key(str(agent["name"])) not in local_agent_names:
            continue
        try:
            local_skill_base = Path.cwd() / str(agent["local_skill_path"])
            local_skill_base.mkdir(parents=True, exist_ok=True)
            for skill_name, skill_src in available_skills.items():
                dest = local_skill_base / skill_name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(skill_src, dest)
            _remove_legacy_skill_aliases(local_skill_base)
            console.print(f"  [green]\u2713[/] Distributed skills to [bold]{agent['name']}[/] local project path")
        except Exception as e:
            console.print(f"  [red]\u2717[/] Failed to distribute to {agent['name']} local project path: {e}")


def _resolve_setup_agent_selection(
    console,
    *,
    agent_names: tuple[str, ...],
    all_agents: bool,
) -> set[str] | None:
    for name in agent_names:
        capability = get_agent_capability(name)
        if capability is None:
            continue
        if capability.support is AgentSupport.HISTORICAL:
            raise click.ClickException(
                f"{capability.display_name} support is Historical: existing telemetry "
                "remains readable, but Reflect will not configure new collection for it. "
                "Use Antigravity for current Gemini-family simulations."
            )
        if capability.support is AgentSupport.PLANNED:
            raise click.ClickException(
                f"{capability.display_name} setup is not implemented yet. "
                "Reflect only inventories its local configuration."
            )

    detected = [
        agent
        for agent in _detect_agents()
        if agent.get("detected")
        and agent.get("support_status")
        in {AgentSupport.SUPPORTED.value, AgentSupport.PARTIAL.value}
    ]
    if agent_names:
        selected, unknown = _resolve_setup_agent_name_keys(agent_names, detected)
        if unknown:
            raise click.ClickException(
                "Agent(s) not detected: " + ", ".join(sorted(unknown))
            )
        return selected
    if all_agents or not sys.stdin.isatty() or not detected:
        return {_agent_key(str(agent["name"])) for agent in detected}

    console.print("\n[bold]Agents to instrument[/]")
    labels = [
        f"{agent['name']} ({agent.get('support_status') or 'planned'})"
        for agent in detected
    ]
    selected_indexes = _interactive_pick(labels, multi=True)
    return {_agent_key(str(detected[index]["name"])) for index in selected_indexes}


@main.command()
@click.option(
    "--capture-text/--no-capture-text",
    default=None,
    help=(
        "Opt in or out of storing prompt/response text in hook spans. "
        "Omit to preserve the existing hook setting; default hook behavior is off."
    ),
)
@click.option(
    "--text-capture-mode",
    type=click.Choice(["metadata", "masked", "full"], case_sensitive=False),
    default=None,
    help=(
        "Non-interactive setup choice for local/private hook storage: "
        "metadata=no text, masked=text with redaction, full=unmasked text."
    ),
)
@click.option(
    "--mask-captured-text/--no-mask-captured-text",
    default=True,
    show_default=True,
    help="Mask emails, tokens, and home paths when --capture-text is enabled.",
)
@click.option(
    "--text-max-chars",
    type=click.IntRange(min=1),
    default=None,
    help="Maximum characters of captured prompt/response text per event.",
)
@click.option(
    "--agent",
    "agent_names",
    multiple=True,
    help="Agent to instrument by name/key. Repeat to select multiple. Defaults to an interactive choice in a TTY, otherwise all detected agents.",
    shell_complete=_complete_setup_agent,
)
@click.option(
    "--all-agents",
    is_flag=True,
    help="Instrument all detected agents without prompting.",
)
@click.option(
    "--local-agent",
    "local_agent_names",
    multiple=True,
    help="Also install project-scoped hooks and skills for this selected agent. Repeat to select multiple.",
    shell_complete=_complete_setup_agent,
)
@click.option(
    "--shell-completion",
    is_flag=True,
    help="Preview and install autocomplete for the current shell.",
)
@click.option(
    "--autostart/--no-autostart",
    default=None,
    help=(
        "Enable persistent OTLP gateway and report server startup on supported systems. "
        "Defaults to enabled on macOS."
    ),
)
def setup(
    capture_text: bool | None,
    text_capture_mode: str | None,
    mask_captured_text: bool,
    text_max_chars: int | None,
    agent_names: tuple[str, ...],
    all_agents: bool,
    local_agent_names: tuple[str, ...],
    shell_completion: bool,
    autostart: bool | None,
) -> None:
    """Install opentelemetry-hooks, configure local data export, and suggest agent enablement."""
    from rich.console import Console
    console = Console(force_terminal=True)
    if text_capture_mode:
        mode = text_capture_mode.lower()
        capture_text = mode != "metadata"
        mask_captured_text = mode == "masked"
    elif capture_text is None and sys.stdin.isatty():
        console.print("\n[bold]Prompt/response text capture[/]")
        console.print("[dim]All reflect setup data is stored locally on this machine; no hosted service receives it.[/]")
        capture_modes = [
            "Metadata only - tokens, models, lengths, and hashes; no prompt/response text",
            "Masked text - local prompt/response text with email/token/home-path masking",
            "Full text - local unmasked prompt/response text",
        ]
        choice = _interactive_pick(capture_modes, multi=False)[0]
        if choice == 0:
            capture_text = False
        elif choice == 1:
            capture_text = True
            mask_captured_text = True
        else:
            capture_text = True
            mask_captured_text = False
    selected_agent_keys = _resolve_setup_agent_selection(console, agent_names=agent_names, all_agents=all_agents)
    detected_agents = [agent for agent in _detect_agents() if agent.get("detected")]
    local_agent_keys, unknown_local_agent_keys = _resolve_setup_agent_name_keys(
        local_agent_names,
        detected_agents,
    )
    if unknown_local_agent_keys:
        raise click.ClickException(
            "Agent(s) not detected: " + ", ".join(sorted(unknown_local_agent_keys))
        )
    unknown_local = local_agent_keys - selected_agent_keys if selected_agent_keys is not None else set()
    if unknown_local:
        raise click.ClickException(
            "--local-agent must also be selected with --agent: " + ", ".join(sorted(unknown_local))
        )
    _instrumentation_run_setup(
        console,
        reflect_home=REFLECT_HOME,
        hook_home=HOOK_HOME,
        detect_agents=_detect_agents,
        distribute_skills=_distribute_skills,
        capture_text=capture_text,
        mask_captured_text=mask_captured_text,
        text_max_chars=text_max_chars,
        selected_agent_names=selected_agent_keys,
        local_agent_names=local_agent_keys,
    )
    if shell_completion:
        manager = ShellCompletionManager(main)
        selected_shell = manager.detect_shell()
        if selected_shell is None:
            console.print(
                "[yellow]Shell autocomplete was not installed because $SHELL is unsupported. "
                "Run `reflect completion --help` for supported shells.[/yellow]"
            )
        else:
            try:
                plan = manager.plan(selected_shell)
                for line in _completion_plan_lines(plan):
                    console.print(line, markup=False, highlight=False)
                result = manager.install(plan)
            except OSError as exc:
                console.print(
                    "[yellow]Telemetry setup completed, but shell autocomplete could not be "
                    f"installed: {exc}. Run `reflect completion --install` after fixing shell "
                    "configuration permissions.[/yellow]"
                )
            else:
                state = "installed" if result.changed else "already current"
                console.print(f"[green]✓[/] Shell autocomplete {state}: {result.script_path}")
    else:
        console.print(
            "[dim]Shell autocomplete unchanged; run `reflect completion --install` "
            "or repeat setup with `--shell-completion`.[/dim]"
        )
    if autostart is not False:
        _enable_autostart(console, required=autostart is True)


@main.group("doctor", invoke_without_command=True)
@click.pass_context
def doctor(ctx) -> None:
    """Inspect local reflect health, or run focused doctor checks."""
    if ctx.invoked_subcommand is None:
        _run_doctor()


doctor.add_command(doctor_mcp)


@doctor.command("sessions")
@click.option("--agent", type=click.Choice(["codex", "cursor"]), default="codex", show_default=True)
@click.option("--date", "selected_date", type=click.DateTime(formats=["%Y-%m-%d"]),
              help="Native creation, latest update, or timestamped activity on this local day (default: today).")
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
@click.option("--json", "as_json", is_flag=True, help="Emit the full session comparison as JSON.")
def doctor_sessions(agent: str, selected_date: datetime | None, db_path: Path, as_json: bool) -> None:
    """Locate native sessions in the published default dashboard.

    The date selects local native records. The dashboard comparison uses the
    current configured window across all agents and its first 50 matches.
    Creation and latest-update metadata can omit intermediate historical activity.
    """
    from reflect.session_diagnostics import SessionDiagnosticError, diagnose_sessions

    try:
        report = diagnose_sessions(db_path, agent, (selected_date or datetime.now()).date())
    except SessionDiagnosticError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        echo_json(report)
        return
    click.echo(f"{agent} · {report['date']} · {report['native_count']} native sessions")
    click.echo(f"{report['day_start']} to {report['day_end']} (exclusive)")
    click.echo(report["day_evidence"])
    if publication := report["publication"]:
        click.echo(f"Published {publication['completed_at']} · {publication['generation']}")
        scope = report["dashboard"]
        click.echo(f"Default Sessions · all agents · {scope['range_days']} days · "
                   f"{scope['page_rows']} of {scope['total_matching']} matches · {scope['ancestor_rows']} additional parents")
    else:
        click.echo("No completed snapshot has been published.")
    if report["undated_native_count"]:
        click.echo(f"{report['undated_native_count']} native IDs lack date evidence.")
    for warning in report["warnings"]:
        click.echo(warning)
    for status, count in report["counts"].items():
        click.echo(f"{status.replace('_', ' ')}  {count}")
    for row in report["sessions"]:
        parent = f"  parent {row['parent_session_id']}" if row.get("parent_session_id") else ""
        newer = "  newer native activity" if row.get("day_activity_after_publication") else ""
        reason = f"  {row['reason'].replace('_', ' ')}" if row.get("reason") else ""
        click.echo(f"{row['session_id']}  {row['status'].replace('_', ' ')}{parent}{reason}{newer}")


def _delivery_agent_key(value: object) -> str:
    return normalize_agent_key(value)


def _load_agent_delivery(db_path: Path) -> dict[str, tuple[str, int]]:
    try:
        return backend_request(db_path, "GET", "/api/delivery")
    except click.ClickException:
        return {}


def _delivery_timestamp(value: str) -> str:
    if not value:
        return "never observed"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return value
    return parsed.strftime("%Y-%m-%d %H:%M UTC")


def _run_doctor() -> None:
    """Inspect local reflect, hook, and agent state and suggest the next telemetry step."""
    from rich import box
    from rich.console import Console, Group
    from rich.panel import Panel
    from rich.table import Table

    console = Console(force_terminal=True)
    hook_runtime = HookRuntime.discover()
    otel_hook = hook_runtime.executable if hook_runtime else None
    hook_report = hook_runtime.doctor_report() if hook_runtime else None
    hook_config = HOOK_HOME / "otel_config.json"
    spans_dir = _default_spans_dir()
    sessions_dir = _default_sessions_dir()
    traces_active_path = _canonical_otlp_traces_path()
    logs_active_path = traces_active_path.with_name("otel-logs.active.jsonl")
    traces_inventory = segment_inventory(traces_active_path)
    logs_inventory = segment_inventory(logs_active_path)
    segment_preparation = inspect_segment_preparation(
        REFLECT_HOME / "state" / "reflect.db",
        (*closed_segment_paths(traces_active_path), *closed_segment_paths(logs_active_path)),
    )
    agents = _detect_agents()
    detected_agents = [agent for agent in agents if agent["detected"]]
    span_files = _count_glob(spans_dir, "*.jsonl")
    session_files = _count_glob(sessions_dir, "*.json")
    update_advisor = _collect_update_advisor(allow_remote=True)
    hook_runtime_config: dict[str, str] = {}
    if hook_config.exists():
        try:
            loaded_hook_config = _json_loads(hook_config.read_text())
        except Exception:
            loaded_hook_config = {}
        if isinstance(loaded_hook_config, dict):
            hook_runtime_config = loaded_hook_config

    def _status_markup(ok: bool, present: str = "present", missing: str = "missing") -> str:
        return f"[green]{present}[/]" if ok else f"[red]{missing}[/]"

    console.print()
    console.print(
        Panel.fit(
            "[bold cyan]reflect doctor[/]\n[dim]Inspect local capture health, telemetry files, and supported agent homes.[/]",
            border_style="cyan",
        )
    )

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold")
    summary.add_column()
    summary.add_row("reflect home", _status_markup(REFLECT_HOME.exists()))
    summary.add_row("otel-hook", _status_markup(bool(otel_hook), present="installed", missing="missing"))
    summary.add_row("hook config", _status_markup(hook_config.exists()))
    summary.add_row("detected agents", f"[bold]{len(detected_agents)}[/] / {len(agents)}")
    summary.add_row("local spans", f"[bold]{span_files}[/] file(s)")
    summary.add_row("local sessions", f"[bold]{session_files}[/] file(s)")
    summary.add_row(
        "raw OTLP",
        f"[bold]{traces_inventory.closed_count + logs_inventory.closed_count}[/] "
        "closed segment(s)",
    )
    if segment_preparation.pending_count:
        backlog_markup = (
            f"[yellow]{segment_preparation.pending_count} pending closed segment(s), "
            f"{_summarize_bytes(segment_preparation.pending_bytes)}[/]"
        )
    elif segment_preparation.unclassified_count:
        backlog_markup = (
            f"[yellow]unknown — {segment_preparation.unclassified_count} closed segment(s), "
            f"{_summarize_bytes(segment_preparation.unclassified_bytes)}; store unavailable[/]"
        )
    else:
        backlog_markup = "[green]none[/]"
    summary.add_row("refresh backlog", backlog_markup)
    if segment_preparation.last_normalized_at:
        normalization_status = _delivery_timestamp(
            segment_preparation.last_normalized_at
        )
    elif segment_preparation.store_available:
        normalization_status = "none recorded"
    else:
        normalization_status = "store unavailable"
    summary.add_row("last normalization", normalization_status)
    if segment_preparation.processed_on_disk_count:
        summary.add_row(
            "processed raw on disk",
            f"{segment_preparation.processed_on_disk_count} segment(s), "
            f"{_summarize_bytes(segment_preparation.processed_on_disk_bytes)}",
        )
    if hook_report:
        exporter = hook_report.get("exporter")
        exporter = exporter if isinstance(exporter, dict) else {}
        delivery_status = str(exporter.get("status") or hook_report.get("status") or "unknown")
        delivery_markup = (
            f"[green]{delivery_status}[/]"
            if delivery_status in {"healthy", "healthy_recent", "ok"}
            else f"[yellow]{delivery_status}[/]"
        )
        summary.add_row("hook delivery", delivery_markup)
    from reflect.gateway import daemon_status as _gateway_status
    try:
        gateway_health = _gateway_status()
    except (OSError, PermissionError, ValueError):
        gateway_health = {"running": False, "conflict": False}
    raw_bytes = int(gateway_health.get("raw_bytes") or 0)
    raw_limit_bytes = int(gateway_health.get("raw_limit_bytes") or 0)
    raw_usage_ratio = float(gateway_health.get("raw_usage_ratio") or 0)
    raw_storage_summary = (
        f"{_summarize_bytes(raw_bytes)} / {_summarize_bytes(raw_limit_bytes)}"
        if raw_limit_bytes
        else "limit unavailable"
    )
    if gateway_health.get("running") and not gateway_health.get("accepting_telemetry", True):
        gateway_summary = (
            f"[red]capture blocked[/] [dim]({raw_storage_summary}); "
            "run reflect refresh[/]"
        )
    elif gateway_health.get("running") and raw_usage_ratio >= 0.8:
        gateway_summary = (
            f"[yellow]running near raw limit (PID {gateway_health['pid']})[/] "
            f"[dim]{raw_storage_summary}[/]"
        )
    elif gateway_health.get("running"):
        gateway_summary = (
            f"[green]running (PID {gateway_health['pid']})[/] "
            f"[dim]{raw_storage_summary}[/]"
        )
    elif gateway_health.get("conflict"):
        destination = gateway_health.get("listener_traces_path") or "unknown destination"
        gateway_summary = (
            f"[yellow]unmanaged listener (PID {gateway_health.get('listener_pid') or '?'})[/] "
            f"[dim]→ {destination}[/]"
        )
    else:
        gateway_summary = "[red]stopped[/]"
    summary.add_row("otlp gateway", gateway_summary)
    try:
        report_server = _report_server_daemon(
            db_path=REFLECT_HOME / "state" / "reflect.db"
        ).status()
    except (OSError, ValueError):
        report_server = None
    if report_server is not None and report_server.running:
        report_server_status = (
            f"[green]running (PID {report_server.pid})[/]  [dim]{report_server.url}[/]"
        )
    elif report_server is not None and report_server.port_in_use:
        report_server_status = f"[yellow]unmanaged listener[/]  [dim]{report_server.url}[/]"
    else:
        report_server_status = "[red]stopped[/]"
    summary.add_row("report server", report_server_status)
    console.print(Panel(summary, title="Overview", border_style="blue"))
    _render_update_advisor_panel(console, update_advisor)

    from reflect.pricing import load_pricing_status
    pricing_status = load_pricing_status(reflect_home=REFLECT_HOME)
    pricing_table = pricing_status.pricing_table
    pricing_live = pricing_table.source in {"live", "cache"}
    pricing_fallback = not pricing_live and bool(pricing_table.prices)
    pricing_ok = pricing_live or pricing_fallback
    pricing_details = Table.grid(padding=(0, 2))
    pricing_details.add_column(style="bold")
    pricing_details.add_column()
    if pricing_fallback:
        source_markup = f"[yellow]{pricing_table.source} ({len(pricing_table.prices)} model(s)) — sync failed, using bundled fallback[/]"
    else:
        source_markup = _status_markup(
            pricing_ok,
            present=f"{pricing_table.source} ({len(pricing_table.prices)} model(s))",
            missing="missing",
        )
    pricing_details.add_row("source", source_markup)
    pricing_details.add_row("pricing unit", pricing_table.pricing_unit)
    pricing_details.add_row("LiteLLM URL", pricing_status.model_prices_url)
    pricing_details.add_row(
        "cache",
        (
            f"{'fresh' if pricing_status.cache_fresh else 'stale/missing'}"
            + (
                f", age {pricing_status.cache_age_seconds // 3600}h"
                if pricing_status.cache_age_seconds is not None
                else ""
            )
        ),
    )
    pricing_details.add_row("cache path", str(pricing_status.cache_path))
    sample_models = ", ".join(sorted(pricing_table.prices.keys())[:5]) or "none"
    pricing_details.add_row("sample models", sample_models)
    if pricing_status.error:
        pricing_details.add_row("last error", f"[yellow]{pricing_status.error}[/]")
    panel_border = "green" if pricing_live else "yellow"
    console.print(Panel(pricing_details, title="Pricing", border_style=panel_border))

    exports = Table(box=box.SIMPLE_HEAVY, expand=True)
    exports.add_column("Signal", style="bold cyan")
    exports.add_column("Status", no_wrap=True)
    exports.add_column("Details")
    exports.add_column("Path", overflow="fold")
    exports.add_row(
        "OTLP traces",
        _status_markup(bool(readable_segment_paths(traces_active_path)), present="ready"),
        _summarize_segment_inventory(traces_active_path),
        str(traces_active_path),
    )
    if readable_segment_paths(logs_active_path):
        exports.add_row(
            "OTLP logs",
            _status_markup(True, present="ready"),
            _summarize_segment_inventory(logs_active_path),
            str(logs_active_path),
        )
    else:
        if otel_hook:
            exports.add_row(
                "OTLP logs",
                "[yellow]waiting[/]",
                "otel-hook log export is enabled (IDE_OTEL_ENABLE_LOGS); no log file written yet",
                str(logs_active_path),
            )
        else:
            exports.add_row(
                "OTLP logs",
                "[red]missing[/]",
                "Install otel-hook to enable log capture (IDE_OTEL_ENABLE_LOGS)",
                str(logs_active_path),
            )
    exports.add_row(
        "Hook spans",
        _status_markup(span_files > 0, present="capturing"),
        f"{span_files} jsonl file(s)",
        str(spans_dir),
    )
    exports.add_row(
        "Hook sessions",
        _status_markup(session_files > 0, present="capturing"),
        f"{session_files} json file(s)",
        str(sessions_dir),
    )
    console.print(Panel(exports, title="Telemetry files", border_style="magenta"))

    if hook_report:
        delivery = _load_agent_delivery(REFLECT_HOME / "state" / "reflect.db")
        registrations = hook_report.get("registrations")
        registrations = registrations if isinstance(registrations, list) else []
        delivery_table = Table(box=box.SIMPLE, expand=True, show_header=True)
        delivery_table.add_column("Agent", style="bold cyan")
        delivery_table.add_column("Registered", no_wrap=True)
        delivery_table.add_column("Delivered to Reflect", no_wrap=True)
        delivery_table.add_column("Events", justify="right", no_wrap=True)
        for registration in registrations:
            if not isinstance(registration, dict):
                continue
            agent = _delivery_agent_key(registration.get("agent"))
            registered_events = int(registration.get("registered_events") or 0)
            last_observed_at, event_count = delivery.get(agent, ("", 0))
            delivered = (
                f"[green]{_delivery_timestamp(last_observed_at)}[/]"
                if last_observed_at
                else "[yellow]never observed[/]"
            )
            delivery_table.add_row(
                agent,
                f"{registered_events} event(s)" if registered_events else "no",
                delivered,
                str(event_count),
            )
        state = hook_report.get("state")
        state = state if isinstance(state, dict) else {}
        exporter = hook_report.get("exporter")
        exporter = exporter if isinstance(exporter, dict) else {}
        writable = state.get("state_directory_writable")
        state_storage = (
            "writable" if writable is True else "not writable" if writable is False else "unknown"
        )
        detail = (
            f"Exporter: {exporter.get('status') or 'unknown'} · "
            f"pending batches: {int(state.get('batches') or 0)} · "
            f"hook state: {state_storage}. "
            "Registration confirms configuration; only a received event confirms delivery."
        )
        console.print(
            Panel(
                Group(delivery_table, detail),
                title="Hook registration vs delivery",
                border_style="yellow",
            )
        )

    _render_native_otel_panel(console, hook_runtime_config)

    if detected_agents:
        detected_table = Table(box=box.SIMPLE_HEAVY, expand=True)
        detected_table.add_column("Agent", style="bold")
        detected_table.add_column("Entries", justify="right", no_wrap=True)
        detected_table.add_column("Skills", justify="right", no_wrap=True)
        detected_table.add_column("Path", overflow="fold")
        detected_table.add_column("Recommended next step", overflow="fold")
        for agent in detected_agents:
            skills_count = 0
            global_skills_path = Path(agent["global_path"]).expanduser()
            try:
                if global_skills_path.is_dir():
                    skills_count = sum(1 for p in global_skills_path.iterdir() if p.is_dir())
            except OSError:
                pass
            detected_table.add_row(
                agent["name"],
                str(agent["entries"]),
                str(skills_count) if skills_count else "—",
                f"{agent['path']} [dim]({agent['env']})[/]",
                agent["recommendation"],
            )
        console.print(Panel(detected_table, title="Detected agent homes", border_style="green"))
    else:
        console.print(
            Panel(
                "[dim]No supported agent homes were detected yet.[/]\nRun [cyan]reflect setup[/] first, or point agent env overrides at existing homes.",
                title="Detected agent homes",
                border_style="green",
            )
        )

    integrations = Table(box=box.SIMPLE, expand=True, show_header=True)
    integrations.add_column("Integration", style="bold cyan")
    integrations.add_column("Env override", style="dim", no_wrap=True)
    integrations.add_column("Status", no_wrap=True)
    integrations.add_column("Telemetry path")
    matrix_agents = [
        agent
        for agent in agents
        if agent["support_status"] != AgentSupport.PLANNED.value
    ]
    for agent in matrix_agents:
        integrations.add_row(
            agent["name"],
            agent["env"],
            agent["support_status"],
            agent["telemetry_path"],
        )
    console.print(Panel(integrations, title="Support matrix", border_style="green"))

    mcp_clients = Table(box=box.SIMPLE, expand=True, show_header=True)
    mcp_clients.add_column("Agent", style="bold cyan")
    mcp_clients.add_column("Surface", no_wrap=True)
    mcp_clients.add_column("Configuration")
    for agent in matrix_agents:
        capability = get_mcp_client_capability(agent["name"])
        if capability is None:
            continue
        mcp_clients.add_row(
            capability.agent_name,
            capability.surface.value,
            capability.config_surface,
        )
    console.print(Panel(mcp_clients, title="MCP client matrix", border_style="green"))

    capture_configured = bool(
        hook_config.exists()
        or hook_report
        or traces_inventory.total_bytes
        or logs_inventory.total_bytes
        or span_files
        or session_files
        or gateway_health.get("running")
    )
    if segment_preparation.pending_count:
        action_line = (
            "[bold]Next:[/] run [cyan]reflect refresh[/] to ingest "
            f"{segment_preparation.pending_count} pending closed segment(s) "
            f"({_summarize_bytes(segment_preparation.pending_bytes)}) and delete them after "
            "successful normalization."
        )
    elif segment_preparation.unclassified_count:
        action_line = (
            "[bold]Next:[/] run [cyan]reflect refresh[/] to reconcile "
            f"{segment_preparation.unclassified_count} unclassified closed segment(s); "
            "doctor could not read the ingestion ledger."
        )
    elif capture_configured:
        action_line = (
            "[bold]Next:[/] run [cyan]reflect refresh[/] to ingest new telemetry and update "
            "the prepared snapshot."
        )
    else:
        action_line = (
            "[bold]Next:[/] run [cyan]reflect setup[/] or enable native telemetry on a "
            "supported agent."
        )

    next_steps_lines = [
        "- [bold]Use native telemetry first[/] where the agent supports it well.",
        "- Use [bold]hooks[/] when you need control, auditability, or process-boundary coverage.",
        "- Use [bold]session/log adapters[/] first for weaker or desktop-only integrations.",
    ]
    if any(agent["name"] == "Cursor" for agent in detected_agents):
        next_steps_lines.append(
            "- [bold]Cursor desktop[/] adapters explain flow and tools, but exact per-session tokens may still require provider-side usage context."
        )
    next_steps_lines.extend(["", action_line])

    console.print(
        Panel(
            "\n".join(next_steps_lines),
            title="Suggested next steps",
            border_style="yellow",
        )
    )
    console.print()


@doctor.command("cost")
@click.option("--db-path", type=click.Path(path_type=Path), default=REFLECT_HOME / "state" / "reflect.db")
@click.option("--alias-path", type=click.Path(path_type=Path), default=None, help="Override model alias JSON path.")
@click.option("--wait/--no-wait", default=True, show_default=True, help="Wait for the durable background job.")
def doctor_cost(db_path: Path, alias_path: Path | None, wait: bool = True) -> None:
    'Append missing model aliases from SQL data and refresh cost estimates.'
    backend_submit(db_path, '/api/maintenance/cost', {'alias_path': str(alias_path.resolve()) if alias_path else None}, wait=wait)


def _pipx_upgrade_package(pipx: str, package: str, *, force: bool = False) -> None:
    command = [pipx, "upgrade"]
    if force:
        command.append("--force")
    command.append(package)
    subprocess.check_call(command)


@main.command()
@click.option(
    "--apply",
    is_flag=True,
    help="Upgrade Reflect and migrate its bundled otel-hook command via pipx.",
)
def update(apply: bool) -> None:
    """Check reflect release drift and show concrete repair steps."""
    from rich.console import Console

    console = Console(force_terminal=True)
    advisor = _collect_update_advisor(allow_remote=True)

    console.print()
    console.print("[bold cyan]reflect update[/]\n")
    _render_update_advisor_panel(console, advisor)

    release = advisor["release"]
    if apply:
        pipx = shutil.which("pipx")
        if not pipx:
            console.print("[red]pipx is not installed or not on PATH.[/]")
            console.print("Install pipx, then run [bold]pipx upgrade o11y-reflect[/].")
            raise SystemExit(1)
        try:
            console.print(
                "Upgrading [bold]o11y-reflect[/] "
                "(including bundled [bold]opentelemetry-hooks[/])..."
            )
            _pipx_upgrade_package(pipx, "o11y-reflect")
            migration = HookPipxMigrator(pipx).migrate()
            if migration.action == "migrated":
                version = f" {migration.standalone_version}" if migration.standalone_version else ""
                console.print(
                    "[green]✓[/] Removed the standalone "
                    f"[bold]opentelemetry-hooks{version}[/] pipx environment."
                )
            elif migration.action == "repaired":
                console.print(
                    "[green]✓[/] Restored the public [bold]otel-hook[/] command from Reflect."
                )
            else:
                console.print(
                    "[green]✓[/] The public [bold]otel-hook[/] command is already owned by Reflect."
                )
            console.print(
                "[green]Package upgrade and hook validation finished.[/] "
                "Re-run [bold]reflect doctor[/] to refresh the cached status."
            )
        except (subprocess.CalledProcessError, HookMigrationError) as exc:
            console.print(f"[red]pipx upgrade or hook migration failed:[/] {exc}")
            raise SystemExit(getattr(exc, "returncode", 1) or 1) from exc

        if advisor["local_issues"]:
            console.print("Local drift remains. Run [bold]reflect setup[/] to refresh global hooks and skill copies.")
    else:
        if release["update_available"]:
            console.print(
                "Use [bold]reflect update --apply[/] to upgrade Reflect and its bundled hooks."
            )
        else:
            console.print("[green]No newer reflect release is available right now.[/]")
            console.print(
                "Use [bold]reflect update --apply[/] to force-check Reflect, its bundled hooks, "
                "and the otel-hook command handoff."
            )
        if advisor["local_issues"]:
            console.print("For local hook or skill drift, run [bold]reflect setup[/] to refresh global wiring.")
    console.print()


def _get_autostart_manager():
    from reflect.autostart import create_autostart_manager

    return create_autostart_manager(REFLECT_HOME)


def _enable_autostart(console, *, required: bool) -> bool:
    manager = _get_autostart_manager()
    if manager is None:
        if required:
            raise click.ClickException(
                "Persistent service startup is not supported on this operating system."
            )
        return False
    try:
        statuses = manager.enable()
    except (OSError, RuntimeError) as exc:
        if required:
            raise click.ClickException(str(exc)) from exc
        console.print(
            "[yellow]Telemetry setup completed, but automatic service startup could not "
            f"be enabled: {exc}[/yellow]"
        )
        console.print("  Run [bold]reflect autostart enable[/] after fixing the service error.")
        return False
    enabled = sum(status.enabled for status in statuses)
    console.print(
        f"[green]✓[/] Automatic startup enabled for {enabled} Reflect services "
        f"via {manager.platform_name}"
    )
    return True


def _require_autostart_manager():
    manager = _get_autostart_manager()
    if manager is None:
        raise click.ClickException(
            "Persistent service startup is not supported on this operating system."
        )
    return manager


def _render_autostart_status(console, statuses) -> None:
    for status in statuses:
        if status.enabled and status.loaded:
            state = "[green]enabled and loaded[/]"
        elif status.enabled:
            state = "[yellow]enabled for next login[/]"
        elif status.loaded:
            state = "[yellow]loaded without an installed definition[/]"
        else:
            state = "[red]disabled[/]"
        console.print(f"  {status.name:<14} {state}")
        console.print(f"    {status.definition_path}")


@main.group("autostart", invoke_without_command=True)
@click.pass_context
def autostart(ctx: click.Context) -> None:
    """Start the OTLP gateway and report server automatically after login."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(autostart_status)


@autostart.command("enable")
def autostart_enable() -> None:
    """Install and load persistent user services."""
    from rich.console import Console

    manager = _require_autostart_manager()
    try:
        statuses = manager.enable()
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    console = Console(force_terminal=True)
    console.print(f"[green]✓[/] Reflect auto-start enabled via {manager.platform_name}")
    console.print("  Services start after user login and remain local to this account.")
    _render_autostart_status(console, statuses)


@autostart.command("disable")
def autostart_disable() -> None:
    """Unload and remove persistent user services."""
    from rich.console import Console

    manager = _require_autostart_manager()
    try:
        statuses = manager.disable()
    except (OSError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    console = Console(force_terminal=True)
    console.print("[green]✓[/] Reflect auto-start disabled")
    _render_autostart_status(console, statuses)


@autostart.command("status")
def autostart_status() -> None:
    """Show persistent service registration state."""
    from rich.console import Console

    manager = _require_autostart_manager()
    console = Console(force_terminal=True)
    console.print(f"Reflect auto-start ({manager.platform_name})")
    _render_autostart_status(console, manager.status())


@main.group(invoke_without_command=True)
@click.option("--port", type=int, default=8765, help="Dashboard listen port (default 8765).")
@click.option(
    "--db-path",
    type=click.Path(path_type=Path),
    default=REFLECT_HOME / "state" / "reflect.db",
    help="SQLite store used by the dashboard.",
)
@click.option(
    "--otlp-traces",
    type=click.Path(path_type=Path),
    default=None,
    help="OTLP JSON traces file to ingest during refresh.",
)
@click.option(
    "--refresh/--no-refresh",
    default=False,
    help="Refresh telemetry before serving. Disabled by default for bounded snapshots.",
)
@click.pass_context
def server(
    ctx: click.Context,
    port: int,
    db_path: Path,
    otlp_traces: Path | None,
    refresh: bool,
) -> None:
    """Manage the background browser report server."""
    if otlp_traces is not None and not refresh:
        raise click.UsageError("--otlp-traces requires --refresh")
    ctx.ensure_object(dict)
    ctx.obj.update({
        "port": port,
        "db_path": db_path,
        "otlp_traces": otlp_traces,
        "refresh": refresh,
    })
    if ctx.invoked_subcommand is None:
        ctx.invoke(server_start)


@server.command("start")
@click.pass_context
def server_start(ctx: click.Context) -> None:
    """Start or open the background browser report server."""
    previous_port = os.environ.get("REFLECT_PORT")
    os.environ["REFLECT_PORT"] = str(ctx.obj["port"])
    try:
        _start_background_report_server(
            db_path=ctx.obj["db_path"],
            otlp_traces=ctx.obj["otlp_traces"],
            refresh=ctx.obj["refresh"],
        )
    finally:
        if previous_port is None:
            os.environ.pop("REFLECT_PORT", None)
        else:
            os.environ["REFLECT_PORT"] = previous_port


@server.command("stop")
@click.pass_context
def server_stop(ctx: click.Context) -> None:
    """Stop the background browser report server."""
    from rich.console import Console

    previous_port = os.environ.get("REFLECT_PORT")
    os.environ["REFLECT_PORT"] = str(ctx.obj["port"])
    try:
        daemon = _report_server_daemon(db_path=ctx.obj["db_path"])
        stopped = daemon.stop()
    finally:
        if previous_port is None:
            os.environ.pop("REFLECT_PORT", None)
        else:
            os.environ["REFLECT_PORT"] = previous_port
    console = Console(force_terminal=True)
    console.print("[green]\u2713[/] Reflect dashboard stopped" if stopped else "[yellow]Reflect dashboard is not running[/]")


@server.command("status")
@click.pass_context
def server_status(ctx: click.Context) -> None:
    """Show browser report server status."""
    from rich.console import Console

    previous_port = os.environ.get("REFLECT_PORT")
    os.environ["REFLECT_PORT"] = str(ctx.obj["port"])
    try:
        status = _report_server_daemon(db_path=ctx.obj["db_path"]).status()
    finally:
        if previous_port is None:
            os.environ.pop("REFLECT_PORT", None)
        else:
            os.environ["REFLECT_PORT"] = previous_port
    console = Console(force_terminal=True)
    if status.running:
        console.print(f"[green]running[/] (PID {status.pid})")
    else:
        console.print("[red]stopped[/]")
    console.print(f"  dashboard: {status.url}")
    console.print(f"  database:  {status.db_path}")
    console.print(f"  refresh:   {'enabled' if status.refresh else 'disabled'}")
    if status.refresh:
        console.print(f"  cadence:   every {status.refresh_interval_seconds} seconds")
    console.print(f"  log:       {status.log_file}")


@main.group(invoke_without_command=True)
@click.option("--grpc-port", type=int, default=4317, help="gRPC listen port (default 4317).")
@click.option("--http-port", type=int, default=4318, help="HTTP listen port (default 4318).")
@click.option("--foreground", is_flag=True, help="Run the gateway in the foreground (blocking).")
@click.pass_context
def gateway(ctx, grpc_port: int, http_port: int, foreground: bool) -> None:
    """Local OTLP gateway — receive traces and logs from agents, write to local files."""
    ctx.ensure_object(dict)
    ctx.obj["grpc_port"] = grpc_port
    ctx.obj["http_port"] = http_port
    if ctx.invoked_subcommand is not None:
        return
    if foreground:
        from reflect.gateway import start_gateway

        start_gateway(grpc_port=grpc_port, http_port=http_port)
    else:
        # Default (no subcommand, no --foreground): start as daemon
        ctx.invoke(gateway_start)


@gateway.command("start")
@click.pass_context
def gateway_start(ctx) -> None:
    """Start the gateway as a background daemon."""
    from rich.console import Console

    from reflect.gateway import daemon_start

    console = Console(force_terminal=True)
    grpc_port = ctx.obj["grpc_port"]
    http_port = ctx.obj["http_port"]
    try:
        pid = daemon_start(grpc_port=grpc_port, http_port=http_port)
    except RuntimeError as exc:
        console.print(f"[yellow]{exc}[/]")
        return
    console.print(
        f"[green]\u2713[/] Gateway started (PID {pid})"
        f"  gRPC :{grpc_port}  HTTP :{http_port}"
    )


@gateway.command("stop")
def gateway_stop() -> None:
    """Stop the background gateway daemon."""
    from rich.console import Console

    from reflect.gateway import daemon_stop

    console = Console(force_terminal=True)
    if daemon_stop():
        console.print("[green]\u2713[/] Gateway stopped")
    else:
        console.print("[yellow]Gateway is not running[/]")


@gateway.command("status")
def gateway_status() -> None:
    """Show gateway daemon status."""
    from rich.console import Console

    from reflect.gateway import daemon_status

    console = Console(force_terminal=True)
    status = daemon_status()
    if status["running"]:
        console.print(f"[green]running[/] (PID {status['pid']})")
    elif status.get("conflict"):
        console.print(
            f"[yellow]unmanaged listener[/] (PID {status.get('listener_pid') or '?'})"
            f" routes traces to {status.get('listener_traces_path') or 'an unknown destination'}"
        )
    else:
        console.print("[red]stopped[/]")
    console.print(f"  traces: {status['traces_path']} ({_summarize_file(Path(status['traces_path']))})")
    console.print(f"  logs:   {status['logs_path']} ({_summarize_file(Path(status['logs_path']))})")
    raw_storage = (
        f"{_summarize_bytes(int(status['raw_bytes']))} / "
        f"{_summarize_bytes(int(status['raw_limit_bytes']))}"
    )
    if not status["accepting_telemetry"]:
        console.print(f"  capture: [red]blocked[/] ({raw_storage}); run `reflect refresh`")
    elif float(status["raw_usage_ratio"]) >= 0.8:
        console.print(f"  capture: [yellow]near limit[/] ({raw_storage})")
    else:
        console.print(f"  capture: [green]accepting[/] ({raw_storage})")
    console.print(f"  log:    {status['log_file']}")


if __name__ == "__main__":
    main()
