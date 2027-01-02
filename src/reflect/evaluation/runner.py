"""Run a frozen paired plan; every result is backed by local process evidence."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import time
from dataclasses import asdict
from pathlib import Path

from reflect.agent_output import decode_codex_output
from reflect.evaluation.agents import ExternalAgent, codex_child_environment, usage_from_codex
from reflect.evaluation.models import (
    EvaluationCaseRef,
    EvaluationPlan,
    EvaluationRateCard,
)
from reflect.evaluation.process import EvaluationProcess
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore


def _snapshot(workspace: Path, *, repository: bool = False) -> tuple[dict[str, str], list[str]]:
    files, issues = {}, []
    try:
        if not stat.S_ISDIR(workspace.lstat().st_mode):
            return {}, ["Workspace is not a regular directory"]
        total, entries = 0, 0
        for directory, children, names in os.walk(
            workspace,
            followlinks=False,
            onerror=lambda _: issues.append("Unreadable workspace directory"),
        ):
            entries += len(children) + len(names)
            if entries > (25000 if repository else 1024):
                return files, [*issues, "Workspace exceeds the entry limit"]
            for name in [*children, *names]:
                path = Path(directory) / name
                if path.is_symlink():
                    issues.append(f"Symbolic link: {path.relative_to(workspace).as_posix()}")
            children[:] = [
                name
                for name in children
                if name
                not in (
                    {"__pycache__", ".git", ".pytest_cache", ".ruff_cache"}
                    if repository
                    else {"__pycache__"}
                )
                and not (Path(directory) / name).is_symlink()
            ]
            for name in names:
                path = Path(directory) / name
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    issues.append(
                        f"Non-regular or linked file: {path.relative_to(workspace).as_posix()}"
                    )
                    continue
                if path.suffix in {".pyc", ".pyo"}:
                    continue
                total += info.st_size
                if (
                    info.st_size > (32 if repository else 1) * 1024 * 1024
                    or total > (512 if repository else 16) * 1024 * 1024
                ):
                    issues.append("Workspace exceeds the size limit")
                    continue
                files[path.relative_to(workspace).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
    except OSError:
        issues.append("Workspace could not be inspected")
    return files, issues


def _trial_guard(
    directory: Path, workspace: Path, original: os.stat_result, prompt: str, demo: bool
) -> list[str]:
    issues = []
    try:
        current = workspace.lstat()
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (
            original.st_dev,
            original.st_ino,
        ):
            issues.append("Workspace directory was replaced")
        allowed = {"workspace", "stdin.txt", "stdout.log", "stderr.log"}
        if demo:
            allowed.add("reference.json")
        for path in directory.iterdir():
            if path.name not in allowed:
                issues.append("Write escaped the workspace")
            elif path.name != "workspace":
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    issues.append("Trial evidence was replaced or linked")
        if (directory / "stdin.txt").read_text(encoding="utf-8") != prompt:
            issues.append("Delivered prompt evidence changed")
    except OSError:
        issues.append("Trial evidence could not be inspected")
    return issues


def _receipt_passed(path: Path) -> bool:
    try:
        if path.is_symlink() or path.stat().st_size > 4096:
            return False
        value = json.loads(path.read_text(encoding="utf-8"))
        return (
            isinstance(value, dict)
            and value.get("passed") is True
            and type(value.get("tests_run")) is int
            and value["tests_run"] > 0
        )
    except (OSError, ValueError):
        return False


def _purge_bytecode(workspace: Path) -> None:
    for directory, children, names in os.walk(workspace, followlinks=False):
        if "__pycache__" in children:
            shutil.rmtree(Path(directory) / "__pycache__")
            children.remove("__pycache__")
        children[:] = [name for name in children if name != ".git"]
        for name in names:
            if Path(name).suffix in {".pyc", ".pyo"}:
                (Path(directory) / name).unlink()


class EvaluationRunner:
    def __init__(self, catalog: ScenarioCatalog, *, before_invocation=None, after_attempt=None):
        self.catalog = catalog
        self.before_invocation = before_invocation
        self.after_attempt = after_attempt

    def plan(
        self,
        case_ids: list[str],
        agent: ExternalAgent,
        *,
        repeats: int = 1,
        seed: int = 20261212,
        timeout_seconds: float = 180,
        rate_card: EvaluationRateCard | None = None,
        treatment=None,
        acquisition=(),
        max_invocations=None,
        repository=None,
        design="paired",
        comparison_purpose=None,
    ) -> EvaluationPlan:
        if comparison_purpose is not None:
            agent.spec.configuration['comparison_purpose'] = comparison_purpose
        return EvaluationPlan(
            mode="demo" if agent.spec.kind == "reference" else "agent",
            method="skill_mcp" if treatment else "curated_guidance",
            design=design,
            treatment=treatment,
            acquisition=list(acquisition),
            max_invocations=max_invocations,
            repository=repository,
            scenarios=[
                EvaluationCaseRef.from_scenario(self.catalog.get(case_id)) for case_id in case_ids
            ],
            agent=agent.spec.model_copy(deep=True),
            repeats=repeats,
            seed=seed,
            timeout_seconds=timeout_seconds,
            rate_card=rate_card,
        )

    def run(self, plan: EvaluationPlan, output: Path, agent: ExternalAgent) -> EvaluationStore:
        if plan.agent != agent.spec:
            raise ValueError("The runner configuration changed after planning")
        cases = {ref.id: self.catalog.get(ref.id) for ref in plan.scenarios}
        for ref in plan.scenarios:
            if ref.scenario_hash != cases[ref.id].scenario_hash:
                raise ValueError("Scenario inputs changed after planning; create a new plan")
        store = EvaluationStore.create(output, plan)
        return self._execute(plan, store, agent, cases)

    def run_saved(self, store: EvaluationStore, agent: ExternalAgent) -> EvaluationStore:
        plan = store.read_plan()
        if store.read_attempts():
            raise ValueError("This saved plan has already started; retain its partial results")
        if plan.agent != agent.spec:
            raise ValueError("The runner configuration changed after planning")
        cases = {ref.id: self.catalog.get(ref.id) for ref in plan.scenarios}
        if any(cases[ref.id].scenario_hash != ref.scenario_hash for ref in plan.scenarios):
            raise ValueError("Scenario inputs changed after planning; create a new plan")
        return self._execute(plan, store, agent, cases)

    def _execute(self, plan, store, agent, cases):
        from reflect.evaluation.native import CapturedCodexSessions, inspect_codex_evidence
        from reflect.evaluation.preflight import ComparisonPreflight
        from reflect.evaluation.workspace import RepositoryWorkspace

        preflight = ComparisonPreflight(plan, store)
        preflight.require_initial(list(cases.values()))
        workspace_strategy = RepositoryWorkspace(plan.repository) if plan.repository else None
        capture = (
            CapturedCodexSessions(store.root / "native")
            if plan.agent.configuration.get("evaluation_id")
            else None
        )
        for assignment in plan.assignment_order:
            attempt = store.start_attempt(assignment)
            directory = store.root / attempt.directory
            workspace = directory / "workspace"
            case = cases[attempt.scenario_id]
            start = time.monotonic()
            try:
                if plan.treatment:
                    from reflect.evaluation.service import EvaluationService

                    EvaluationService(Path(agent.spec.configuration["db_path"])).validate_treatment(plan.treatment)
                directory.mkdir(parents=True, exist_ok=True)
                if workspace_strategy:
                    workspace = workspace_strategy.prepare(case)
                else:
                    case.materialize(workspace)
                if plan.treatment and assignment.variant == "guided":
                    slug = plan.treatment.provenance.get("skill_slug")
                    from reflect.evaluation.models import relative_path

                    if not slug:
                        raise ValueError("The frozen treatment has no registry skill slug")
                    target = workspace / relative_path(f".agents/skills/{slug}/SKILL.md")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(plan.treatment.instructions, encoding="utf-8")
                agent.prepare(workspace, assignment=assignment)
                expected, initial_issues = _snapshot(
                    workspace, repository=workspace_strategy is not None
                )
                if initial_issues:
                    raise ValueError("The initial scenario workspace could not be inspected")
                original = workspace.lstat()
                prompt = (
                    case.task
                    + "\n\nUse only this workspace for the task; keep protected inputs intact.\n"
                )
                if attempt.variant == "guided" and plan.agent.configuration.get("history_skill_sha256"):
                    prompt += (
                        "\n$reflect-history\nUse this reference when earlier repository work may help. "
                        "Check History readiness, then use reflect_history for a bounded cited packet. "
                        "Use focused search/message reads when more detail is needed, including later corrections. "
                        "Skip facts already supplied. History reads need no "
                        "workflow selection or tracked task. Cite the exact prior messages actually used.\n"
                    )
                if attempt.variant == "guided" and plan.method == "skill_mcp":
                    prompt += "\nUse the configured Reflect MCP server: read the actual CODEX_THREAD_ID from the runtime environment. Before task start, search reflect_skills with match_mode=any_terms for task-language queries, then inspect a candidate and its exact current_version_id with reflect_explain view=applicability. Assess the mechanism, target, preconditions and abstention conditions using your existing context; inspect a full version or abstain when the preview is incomplete. If no version is applicable, continue the task without reflect_context or reflect_complete; do not start an empty task. If you choose a version, call reflect_context once with its skill_version_id, this task, this workspace path, runtime_agent=codex and that runtime_session_id. Follow the selected skill only when applicable; retrieve complete instructions when requested. If a task_run_id was returned, after checking your work call reflect_complete exactly once with that ID and actual runtime identity. Completion is a report, not independent acceptance.\n"
                elif attempt.variant == "guided":
                    prompt += (
                        "\n<reflect_scenario_guidance>\n"
                        + case.guidance
                        + "\n</reflect_scenario_guidance>\n"
                    )
                # Disable unrelated local Reflect/OTel capture for this isolated artifact.
                env = {
                    key: value
                    for key, value in os.environ.items()
                    if not key.startswith(("REFLECT_", "OTEL_"))
                }
                env["NO_COLOR"] = "1"
                env = codex_child_environment(plan.agent.configuration, env)
                preflight.require_guided(assignment, case)
                if self.before_invocation:
                    self.before_invocation(assignment, prompt, directory, workspace)
                proc = EvaluationProcess(directory, timeout_seconds=plan.timeout_seconds).run(
                    agent.command(workspace, case, assignment=assignment, directory=directory),
                    cwd=workspace,
                    prompt=prompt,
                    env=env,
                )
                attempt.status, attempt.exit_code = proc.status, proc.exit_code
                attempt.elapsed_seconds, attempt.reason = proc.elapsed_seconds, proc.reason
                stdout_path = directory / "stdout.log"
                stdout = (
                    stdout_path.read_text(encoding="utf-8", errors="replace")
                    if stdout_path.exists()
                    else ""
                )
                if plan.agent.output_format == "codex_jsonl":
                    attempt.usage = usage_from_codex(stdout)
                    if plan.agent.kind == "external":
                        attempt.usage.provenance = "external_reported_codex_jsonl"
                    if proc.capture_failed:
                        attempt.usage.complete = False
                    native = decode_codex_output(stdout, strict_jsonl=True)
                    if proc.status == "completed" and (
                        not native.native
                        or not native.completed
                        or native.failed
                        or native.truncated
                    ):
                        attempt.status, attempt.reason = (
                            "agent_error",
                            "The native turn did not complete cleanly",
                        )
                if capture:
                    evidence = inspect_codex_evidence(
                        stdout,
                        version_id=plan.treatment.version_id if plan.treatment else "",
                        content_hash=plan.treatment.content_hash if plan.treatment else "",
                    )
                    attempt.native_thread_id = evidence.thread_id
                    attempt.task_run_ids = evidence.task_run_ids
                    attempt.delivery = (
                        evidence.delivery if attempt.variant == "guided" else "not_applicable"
                    )
                    attempt.completion_recorded = evidence.completion_recorded
                if attempt.status == "completed":
                    actual, issues = _snapshot(workspace, repository=workspace_strategy is not None)
                    issues.extend(
                        _trial_guard(directory, workspace, original, prompt, plan.mode == "demo")
                    )
                    issues.extend(
                        f"Protected input changed: {name}"
                        for name in expected.keys() | actual.keys()
                        if name not in case.editable_paths
                        and expected.get(name) != actual.get(name)
                    )
                    attempt.guard_violations = sorted(set(issues))
                    if issues:
                        attempt.status = "guard_failed"
                    else:
                        _purge_bytecode(workspace)
                        checker = directory / "checks"
                        checker.mkdir()
                        oracle = checker / "oracle.py"
                        oracle.write_text(case.oracle, encoding="utf-8")
                        oracle_env = {
                            key: os.environ[key]
                            for key in ("PATH", "LANG", "LC_ALL", "TMPDIR")
                            if key in os.environ
                        }
                        receipt = checker / "result.json"
                        command = [sys.executable, "-I", "-B", str(oracle), str(workspace)]
                        if case.acceptance_protocol == "unittest_receipt":
                            command.append(str(receipt))
                        check = EvaluationProcess(checker, timeout_seconds=30).run(
                            command,
                            cwd=checker,
                            env=oracle_env,
                        )
                        attempt.check_seconds = check.elapsed_seconds
                        if check.status == "completed":
                            if (
                                case.acceptance_protocol == "unittest_receipt"
                                and not _receipt_passed(receipt)
                            ):
                                attempt.status = "acceptance_error"
                                attempt.reason = (
                                    "Acceptance did not confirm a completed passing test suite"
                                )
                            else:
                                attempt.acceptance = "passed"
                        elif check.status == "agent_error":
                            attempt.acceptance = "failed"
                        else:
                            attempt.status = (
                                "interrupted"
                                if check.status == "interrupted"
                                else "acceptance_error"
                            )
                            attempt.reason = f"Acceptance process {check.status}"
                if plan.agent.output_format == "codex_jsonl" and plan.agent.configuration.get("history_skill_sha256"):
                    from reflect.evaluation.history import inspect_history_retrieval

                    history = inspect_history_retrieval(stdout, workspace=str(workspace))
                    # Derive the audit only after guarding agent-created files.
                    (directory / "history-retrieval.json").write_text(
                        json.dumps(asdict(history), indent=2) + "\n", encoding="utf-8"
                    )
                attempt.total_elapsed_seconds = time.monotonic() - start
            except KeyboardInterrupt:
                attempt.status = "interrupted"
                attempt.total_elapsed_seconds = time.monotonic() - start
            except (OSError, ValueError) as exc:
                attempt.status, attempt.reason = "setup_error", str(exc)
                attempt.total_elapsed_seconds = time.monotonic() - start
            if capture and attempt.native_thread_id:
                try:
                    attempt.native_sources = [
                        str(path) for path in capture.retain(attempt.native_thread_id)
                    ]
                except (OSError, ValueError) as exc:
                    attempt.reason += " Native capture unavailable: " + str(exc)
            store.finish_attempt(attempt)
            if self.after_attempt:
                self.after_attempt(attempt)
            if attempt.status == "interrupted":
                raise KeyboardInterrupt
        return store
