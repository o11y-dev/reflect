"""Run a frozen paired plan; every result is backed by local process evidence."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

from reflect.agent_output import decode_codex_output
from reflect.evaluation.agents import ExternalAgent, usage_from_codex
from reflect.evaluation.models import (
    EvaluationCaseRef,
    EvaluationPlan,
    EvaluationRateCard,
)
from reflect.evaluation.process import EvaluationProcess
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore


def _snapshot(workspace: Path) -> tuple[dict[str, str], list[str]]:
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
            if entries > 1024:
                return files, [*issues, "Workspace exceeds the entry limit"]
            for name in [*children, *names]:
                path = Path(directory) / name
                if path.is_symlink():
                    issues.append(f"Symbolic link: {path.relative_to(workspace).as_posix()}")
            children[:] = [
                name
                for name in children
                if name != "__pycache__" and not (Path(directory) / name).is_symlink()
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
                if info.st_size > 1024 * 1024 or total > 16 * 1024 * 1024:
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
    def __init__(self, catalog: ScenarioCatalog):
        self.catalog = catalog

    def plan(
        self,
        case_ids: list[str],
        agent: ExternalAgent,
        *,
        repeats: int = 1,
        seed: int = 20261212,
        timeout_seconds: float = 180,
        rate_card: EvaluationRateCard | None = None,
    ) -> EvaluationPlan:
        return EvaluationPlan(
            mode="demo" if agent.spec.kind == "reference" else "agent",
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
        for assignment in plan.assignment_order:
            attempt = store.start_attempt(assignment)
            directory = store.root / attempt.directory
            workspace = directory / "workspace"
            case = cases[attempt.scenario_id]
            start = time.monotonic()
            try:
                case.materialize(workspace)
                expected, initial_issues = _snapshot(workspace)
                if initial_issues:
                    raise ValueError("The initial scenario workspace could not be inspected")
                original = workspace.lstat()
                prompt = (
                    case.task
                    + "\n\nUse only this workspace for the task; keep protected inputs intact.\n"
                )
                if attempt.variant == "guided":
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
                proc = EvaluationProcess(directory, timeout_seconds=plan.timeout_seconds).run(
                    agent.command(workspace, case), cwd=workspace, prompt=prompt, env=env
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
                    if proc.status in {"output_limit", "timed_out", "interrupted"}:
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
                if attempt.status == "completed":
                    actual, issues = _snapshot(workspace)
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
                attempt.total_elapsed_seconds = time.monotonic() - start
            except KeyboardInterrupt:
                attempt.status = "interrupted"
                attempt.total_elapsed_seconds = time.monotonic() - start
            except (OSError, ValueError) as exc:
                attempt.status, attempt.reason = "setup_error", str(exc)
                attempt.total_elapsed_seconds = time.monotonic() - start
            store.finish_attempt(attempt)
            if attempt.status == "interrupted":
                raise KeyboardInterrupt
        return store
