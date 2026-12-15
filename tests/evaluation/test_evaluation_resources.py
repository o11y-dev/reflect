"""One saved plan/result across HTTP, CLI and read-only MCP; no paid model calls."""

import asyncio
import json

from click.testing import CliRunner

from reflect.backend_client import BackendClient
from reflect.backend_lifecycle import BackendLocator
from reflect.core import main
from tests.backend_helpers import bind_backend, execute_job, publish_actions
from tests.evaluation.test_evaluation_service import approved as approved
from tests.test_dashboard_sql_api import _seed_sql_report_db


def test_saved_demo_plan_job_and_mcp_share_the_same_report(tmp_path, monkeypatch):
    from reflect import mcp

    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    publish_actions(db)
    runner = bind_backend(monkeypatch, db)
    monkeypatch.setenv("REFLECT_DB_PATH", str(db))

    async def request(method, path, body=None):
        client = BackendClient(await BackendLocator(db).ensure())
        return await client.request(method, path, body=body)

    created = asyncio.run(
        request("POST", "/api/evaluations", {"demo": True, "scenarios": ["no-change"]})
    )
    identity = created["id"]
    assert created["state"] == "planned" and created["report"]["recorded_attempts"] == 0
    first = asyncio.run(request("POST", f"/api/evaluations/{identity}/run"))
    second = asyncio.run(request("POST", f"/api/evaluations/{identity}/run"))
    assert first["job_id"] == second["job_id"]
    execute_job(runner, first["job_id"])
    detail = asyncio.run(request("GET", f"/api/evaluations/{identity}"))
    assert detail["report"]["pairs"]["both_accepted"] == 1
    assert detail["state"] == "completed"
    replay = asyncio.run(request("POST", f"/api/evaluations/{identity}/run"))
    assert replay["job_id"] == first["job_id"] and replay["state"] == "succeeded"
    assert len(runner.jobs.list(kind="engineering_evaluation")) == 1
    assert "root" not in detail and str(tmp_path) not in json.dumps(detail)
    inspected = asyncio.run(mcp.reflect_evaluations(evaluation_id=identity))
    assert inspected == detail
    result = CliRunner().invoke(main, ["evaluate", "inspect", identity, "--db-path", str(db)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["report"] == detail["report"]


def test_cli_saved_plan_executes_through_shared_job(tmp_path, monkeypatch):
    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    publish_actions(db)
    bind_backend(monkeypatch, db)
    result = CliRunner().invoke(
        main,
        ["evaluate", "plan", "--save", "--demo", "--scenario", "no-change", "--db-path", str(db)],
    )
    assert result.exit_code == 0, result.output
    identity = json.loads(result.output)["id"]
    run = CliRunner().invoke(main, ["evaluate", "run", "--plan", identity, "--db-path", str(db)])
    assert run.exit_code == 0, run.output
    inspected = CliRunner().invoke(main, ["evaluate", "inspect", identity, "--db-path", str(db)])
    assert json.loads(inspected.output)["report"]["pairs"]["both_accepted"] == 1


def test_context_pin_requires_registered_running_guided_assignment(approved):
    import pytest

    from reflect.evaluation.agents import CycleCodexAgent
    from reflect.evaluation.runner import EvaluationRunner
    from reflect.evaluation.scenarios import ScenarioCatalog
    from reflect.evaluation.service import EvaluationService
    from reflect.evaluation.store import EvaluationStore

    db, _, _, _, version, project = approved
    service = EvaluationService(db)
    service.index.migrate()
    treatment = service.freeze_treatment(version, project)
    agent = CycleCodexAgent("selected", db_path=db, evaluation_id="saved")
    plan = EvaluationRunner(ScenarioCatalog()).plan(["no-change"], agent, treatment=treatment)
    store = EvaluationStore.create(project.parent / "evidence", plan)
    kwargs = {"path": project, "runtime_agent": "codex", "runtime_session_id": "real-thread"}
    assignment = next(item for item in plan.assignment_order if item.variant == "guided")
    with pytest.raises(KeyError):
        service.context_treatment(store.root, assignment.id, **kwargs)
    service.index.register(evaluation_id="saved", root=store.root, plan_hash=plan.plan_hash)
    with pytest.raises(ValueError, match="running"):
        service.context_treatment(store.root, assignment.id, **kwargs)
    store.start_attempt(assignment)
    assert service.context_treatment(store.root, assignment.id, **kwargs) == treatment
    with pytest.raises(ValueError, match="match"):
        service.context_treatment(store.root, assignment.id, **{**kwargs, "path": project.parent})
    with pytest.raises(ValueError, match="match"):
        service.context_treatment(store.root, assignment.id, **{**kwargs, "runtime_session_id": ""})


def test_zero_call_artifacts_do_not_wait_for_first_telemetry_publication(tmp_path, monkeypatch):
    db = tmp_path / "new.db"
    bind_backend(monkeypatch, db)

    async def create():
        client = BackendClient(await BackendLocator(db).ensure())
        return await client.request(
            "POST", "/api/evaluations", body={"demo": True, "scenarios": ["no-change"]}
        )

    detail = asyncio.run(create())
    assert detail["state"] == "planned" and detail["report"]["recorded_attempts"] == 0
    assert not db.exists()


def test_private_pilot_backend_never_enables_global_native_refresh(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from reflect.backend_runtime import action_store_path
    from reflect.store.evaluations import EvaluationIndex

    db = tmp_path / "private.db"
    index = EvaluationIndex(action_store_path(db))
    index.migrate()
    BackendLocator(db).prepare_scoped_evaluation()
    from reflect.backend_runtime import BackendJobRunner

    runner = BackendJobRunner(db, refresh_arguments={"include_native_sessions": False})
    runner.initialize_local_state()
    assert runner.next_refresh == float("inf")
    seen = []

    class Daemon:
        def __init__(self, config, **kwargs):
            seen.append(config)

        def status(self):
            return SimpleNamespace(running=False)

        def start(self):
            return 123, True

    async def ready(*args):
        pass

    monkeypatch.setattr("reflect.report_server.ReportServerDaemon", Daemon)
    monkeypatch.setattr("reflect.backend_lifecycle.instance_token", lambda path: "private")
    monkeypatch.setattr(BackendLocator, "_await_identity", ready)
    BackendLocator(db)._ensure_locked()
    assert seen[0].otlp_traces == Path("/dev/null") and seen[0].refresh


def test_saved_skill_execution_requires_application_and_restores_its_package(approved):
    from pathlib import Path

    import pytest

    from reflect.evaluation.agents import ReferenceAgent
    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.pilot import PILOT_REVISION
    from reflect.evaluation.runner import EvaluationRunner
    from reflect.evaluation.scenarios import ScenarioCatalog
    from reflect.evaluation.service import EvaluationService
    from reflect.evaluation.store import EvaluationStore
    from reflect.evaluation.workspace import RepositoryWorkspace

    db, app, candidate, _, version, project = approved
    service = EvaluationService(db)
    service.index.migrate()
    treatment = service.freeze_treatment(version, project)
    agent = ReferenceAgent()
    agent.spec.configuration["db_path"] = str(db)
    project.rmdir()
    repository = RepositorySpec(
        source_root=str(Path(__file__).resolve().parents[2]),
        revision=PILOT_REVISION,
        project_root=str(project),
        owner_id="fixture",
    )
    catalog = ScenarioCatalog()
    RepositoryWorkspace(repository).prepare(catalog.get("no-change"))
    # Seed 1 finishes with baseline, which temporarily removes the actual applied package.
    plan = EvaluationRunner(catalog).plan(
        ["no-change"], agent, seed=1, treatment=treatment, repository=repository
    )
    assert plan.assignment_order[-1].variant == "baseline"
    store = EvaluationStore.create(project.parent / "comparison", plan)
    service.index.register(evaluation_id="saved", root=store.root, plan_hash=plan.plan_hash)
    with pytest.raises(ValueError, match="preflight blocked"):
        service.run("saved")
    assert store.read_attempts() == []
    with app.workflow_action(candidate, action_kind="apply") as workflows:
        workflows.workflows.apply(candidate, project_root=project)
    detail = service.run("saved")
    assert detail["report"]["pairs"]["both_accepted"] == 1
    package = project / ".agents/skills/check-boundaries/SKILL.md"
    assert package.read_text() == treatment.instructions


def test_failed_preflight_exposes_error_and_allows_only_zero_attempt_retry(approved, monkeypatch):
    from reflect.backend_runtime import _execute_job
    from reflect.evaluation.agents import ReferenceAgent
    from reflect.evaluation.runner import EvaluationRunner
    from reflect.evaluation.scenarios import ScenarioCatalog
    from reflect.evaluation.service import EvaluationService
    from reflect.evaluation.store import EvaluationStore

    db, app, candidate, _, version, project = approved
    runner = bind_backend(monkeypatch, db)
    service = EvaluationService(db)
    agent = ReferenceAgent()
    agent.spec.configuration["db_path"] = str(db)
    plan = EvaluationRunner(ScenarioCatalog()).plan(
        ["no-change"], agent, treatment=service.freeze_treatment(version, project)
    )
    store = EvaluationStore.create(project.parent / "retry-evidence", plan)
    service.index.register(evaluation_id="retry", root=store.root, plan_hash=plan.plan_hash)

    async def request(method, path, key=None):
        client = BackendClient(await BackendLocator(db).ensure())
        return await client.request(method, path, idempotency_key=key)

    first = asyncio.run(request("POST", "/api/evaluations/retry/run", "first"))
    runner.jobs.claim(first["job_id"], owner="fixture")
    _execute_job(db, runner.jobs.path, first["job_id"], "fixture")
    detail = asyncio.run(request("GET", "/api/evaluations/retry"))
    assert detail["state"] == "failed" and "preflight blocked" in detail["execution"]["error"]
    assert store.read_attempts() == [] and store.invocation_count() == 0
    assert (
        asyncio.run(request("POST", "/api/evaluations/retry/run", "first"))["job_id"]
        == first["job_id"]
    )
    with app.workflow_action(candidate, action_kind="apply") as workflows:
        workflows.workflows.apply(candidate, project_root=project)
    retry = asyncio.run(request("POST", "/api/evaluations/retry/run", "second"))
    assert retry["job_id"] != first["job_id"]
    assert (
        asyncio.run(request("POST", "/api/evaluations/retry/run", "duplicate"))["job_id"]
        == retry["job_id"]
    )
    execute_job(runner, retry["job_id"])
    assert service.show("retry")["report"]["pairs"]["both_accepted"] == 1
    assert (
        asyncio.run(request("POST", "/api/evaluations/retry/run", "after"))["job_id"]
        == retry["job_id"]
    )
    assert len(store.read_attempts()) == store.invocation_count() == 2
