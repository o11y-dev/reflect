"""Run a frozen paired plan; every result is backed by local process evidence."""

from __future__ import annotations

import hashlib
import os
import shutil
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
    for directory, children, names in os.walk(workspace, followlinks=False):
        for name in [*children, *names]:
            path = Path(directory) / name
            if path.is_symlink():
                issues.append(f"Symbolic link: {path.relative_to(workspace).as_posix()}")
        children[:] = [
            name
            for name in children
            if name not in {".git", "__pycache__"} and not (Path(directory) / name).is_symlink()
        ]
        for name in names:
            path = Path(directory) / name
            if path.is_symlink():
                continue
            if not path.is_file():
                issues.append(f"Non-regular file: {path.relative_to(workspace).as_posix()}")
                continue
            if path.suffix in {".pyc", ".pyo"}:
                continue
            if path.stat().st_size > 1024 * 1024:
                issues.append(f"Oversized file: {path.relative_to(workspace).as_posix()}")
                continue
            files[path.relative_to(workspace).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return files, issues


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
        for assignment in plan.assignment_order:
            attempt = store.start_attempt(assignment)
            directory = store.root / attempt.directory
            workspace = directory / "workspace"
            case = cases[attempt.scenario_id]
            start = time.monotonic()
            try:
                case.materialize(workspace)
                expected, _ = _snapshot(workspace)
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
                    native = decode_codex_output(stdout)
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
                        check = EvaluationProcess(checker, timeout_seconds=30).run(
                            [sys.executable, "-I", "-B", str(oracle), str(workspace)],
                            cwd=checker,
                            env=oracle_env,
                        )
                        attempt.check_seconds = check.elapsed_seconds
                        if check.status == "completed":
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
