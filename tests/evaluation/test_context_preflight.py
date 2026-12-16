"""Availability checks neither select skills implicitly nor start paid work."""

import json

import pytest

from tests.evaluation.test_evaluation_service import approved as approved
from tests.memory.test_repository_symbols import observed_repo as observed_repo


def test_covered_repository_fact_is_read_only_and_does_not_approve_instructions(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, _ = observed_repo
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    conn.execute("PRAGMA query_only=ON")
    before = conn.total_changes
    report = ContextPreflight(conn).require("Find Widget", path=root)
    assert report.status == "available" and report.can_compare
    assert len(report.memories) == 1 and report.memories[0].content_hash
    assert report.applicability == "unassessed" and report.selection_basis == "none"
    assert conn.total_changes == before
    assert conn.execute("SELECT COUNT(*) FROM mcp_task_runs").fetchone()[0] == 0


def test_uncovered_task_stops_before_a_runner_or_budget_can_start(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight, PreflightBlocked
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, _ = observed_repo
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    starts = []
    with pytest.raises(PreflightBlocked) as failure:
        ContextPreflight(conn).require("Find UnobservedImplementation", path=root)
        starts.append("runner or budget")
    assert starts == []
    assert failure.value.report.status == "empty"
    assert not failure.value.report.can_compare
    assert failure.value.report.memories == []


def test_empty_context_requires_declared_overhead_question(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight

    conn, root, _ = observed_repo
    check = ContextPreflight(conn)
    normal = check.inspect("Find UnknownSymbol", path=root)
    control = check.require("Find UnknownSymbol", path=root, purpose="empty_context_overhead")
    assert not normal.can_compare and control.can_compare
    assert control.status == "empty" and control.memories == []


@pytest.mark.parametrize("invalid", ["stale", "wrong_scope", "redundant"])
def test_unusable_facts_do_not_qualify_as_an_intervention(observed_repo, invalid):
    from reflect.evaluation.preflight import ContextPreflight
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    if invalid == "stale":
        source.write_text("class Changed: pass\n")
    path = root.parent / "unrelated" if invalid == "wrong_scope" else root
    question = "Find Widget in worker.py" if invalid == "redundant" else "Find Widget"
    report = ContextPreflight(conn).inspect(question, path=path)
    assert report.status == "empty" and not report.can_compare


def test_ordinary_project_instructions_are_not_counted_as_extra_memory(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight
    from reflect.memory import MemoryService

    conn, root, _ = observed_repo
    (root / "AGENTS.md").write_text("Use Widget and verify changes.\n")
    MemoryService(conn).sync_path(root, home_root=root / "unused-home")
    report = ContextPreflight(conn).inspect("Find Widget", path=root)
    assert report.status == "empty" and report.memories == []


def test_unavailable_storage_is_not_reported_as_an_empty_match(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight

    conn, root, _ = observed_repo
    conn.execute("DROP TABLE memories")
    report = ContextPreflight(conn).inspect("Find Widget", path=root)
    assert report.status == "unavailable" and not report.can_compare


def test_retrieved_workflow_is_not_selected_by_preflight(approved):
    from reflect.evaluation.preflight import ContextPreflight

    _, app, candidate, _, _, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    with app.read() as service:
        report = ContextPreflight(service.conn).inspect("Check boundaries", path=project)
    assert report.skills == [] and report.status == "empty"
    assert report.selection_basis == "none" and report.applicability == "unassessed"


def test_explicit_eligible_skill_is_available_without_claiming_correct_selection(approved):
    from reflect.evaluation.preflight import ContextPreflight

    _, app, candidate, _, version, project = approved
    with app.workflow_action(candidate, action_kind="apply") as service:
        service.workflows.apply(candidate, project_root=project)
    with app.read() as service:
        before = service.conn.total_changes
        report = ContextPreflight(service.conn).require(
            "ZXQ", path=project, skill_version_id=version
        )
        assert service.conn.total_changes == before
        assert service.conn.execute("SELECT COUNT(*) FROM mcp_task_runs").fetchone()[0] == 0
    assert report.status == "available" and report.skills[0].version_id == version
    assert report.selection_basis == "caller_selected" and report.applicability == "unassessed"


@pytest.mark.parametrize("invalid", ["uninstalled", "changed_file", "wrong_scope"])
def test_invalid_explicit_selection_is_blocked_not_replaced(approved, invalid):
    from reflect.evaluation.preflight import ContextPreflight

    _, app, candidate, _, version, project = approved
    if invalid != "uninstalled":
        with app.workflow_action(candidate, action_kind="apply") as service:
            service.workflows.apply(candidate, project_root=project)
    if invalid == "changed_file":
        (project / ".agents/skills/check-boundaries/SKILL.md").write_text("changed")
    with app.read() as service:
        report = ContextPreflight(service.conn).inspect(
            "Check boundaries",
            path=project.parent / "other" if invalid == "wrong_scope" else project,
            skill_version_id=version,
        )
    assert report.status == "unavailable" and not report.can_compare and report.skills == []


def test_report_withholds_source_text_and_instructions(observed_repo):
    from reflect.evaluation.preflight import ContextPreflight
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter

    conn, root, source = observed_repo
    source.write_text('"""DO_NOT_EXPORT_SOURCE_PROSE"""\nclass Widget: pass\n')
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    report = ContextPreflight(conn).inspect("Find Widget", path=root)
    assert "DO_NOT_EXPORT_SOURCE_PROSE" not in report.model_dump_json()
    assert str(root) not in json.dumps(report.model_dump(mode="json"))


@pytest.mark.parametrize("change", ["before", "during", "missing_revision"])
@pytest.mark.parametrize("purpose", ["intervention", "empty_context_overhead"])
def test_service_abstains_on_stale_or_unknown_publication(observed_repo, monkeypatch, change, purpose):
    from pathlib import Path

    from reflect.evaluation.preflight import ContextPreflight
    from reflect.evaluation.service import EvaluationService
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter
    from reflect.store.evidence_revision import install_evidence_revision_tracking
    from reflect.store.snapshots import PublishedSnapshotStore
    from tests.backend_helpers import publish_actions

    conn, root, _ = observed_repo
    install_evidence_revision_tracking(conn)
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    publish_actions(db)
    service = EvaluationService(db)
    initial = service.preflight("Find Widget", path=root, purpose=purpose)
    assert initial["status"] == "available" and initial["can_compare"]
    original = ContextPreflight.inspect

    def mutate():
        if change == "missing_revision":
            conn.execute("DELETE FROM store_metadata WHERE key='canonical_mutation_revision'")
        else:
            conn.execute("UPDATE agents SET name='changed-after-publication'")
        conn.commit()

    def change_during_inspection(self, *args, **kwargs):
        report = original(self, *args, **kwargs)
        mutate()
        return report

    if change == "during":
        monkeypatch.setattr(ContextPreflight, "inspect", change_during_inspection)
    else:
        mutate()
    blocked = service.preflight("Find Widget", path=root, purpose=purpose)
    assert blocked["status"] == "unavailable" and not blocked["can_compare"]
    assert blocked["reason"] == "source_publication_not_current"
    assert blocked["memories"] == blocked["skills"] == []
    assert blocked["instruction_authority"] == "none" and blocked["applicability"] == "unassessed"
    assert conn.execute("SELECT COUNT(*) FROM mcp_task_runs").fetchone()[0] == 0
    monkeypatch.setattr(ContextPreflight, "inspect", original)
    install_evidence_revision_tracking(conn)
    conn.commit()
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision="after-source-change")
    assert service.preflight("Find Widget", path=root, purpose=purpose)["can_compare"]


def test_http_and_cli_share_preflight_without_creating_jobs_or_tasks(observed_repo, monkeypatch):
    import asyncio
    from pathlib import Path

    from click.testing import CliRunner

    from reflect.backend_client import BackendClient
    from reflect.backend_lifecycle import BackendLocator
    from reflect.core import main
    from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter
    from reflect.store.evidence_revision import install_evidence_revision_tracking
    from reflect.store.sqlite import mark_snapshot
    from tests.backend_helpers import bind_backend, publish_actions

    conn, root, _ = observed_repo
    install_evidence_revision_tracking(conn)
    RepositorySymbolMemoryAdapter(conn).sync(session_ids={"s"})
    mark_snapshot(conn, ready=True)
    db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    publish_actions(db)
    runner = bind_backend(monkeypatch, db)
    initial_jobs = len(runner.jobs.list())

    async def inspect(question, purpose="intervention"):
        client = BackendClient(await BackendLocator(db).ensure())
        return await client.request(
            "POST",
            "/api/evaluations/preflight",
            body={"question": question, "path": str(root), "purpose": purpose},
        )

    for question, expected in (("Find Widget", True), ("Find MissingSymbol", False)):
        api = asyncio.run(inspect(question))
        cli = CliRunner().invoke(
            main, ["evaluate", "preflight", question, "--path", str(root), "--db-path", str(db)]
        )
        assert cli.exit_code == (0 if expected else 2), cli.output
        payload = json.loads(cli.output)
        assert payload["can_compare"] == api["can_compare"] == expected
        assert payload["memories"] == api["memories"]
        assert payload["applicability"] == api["applicability"] == "unassessed"
    assert asyncio.run(inspect("Find MissingSymbol", "empty_context_overhead"))["can_compare"]
    conn.execute("UPDATE agents SET name='unpublished-change'")
    conn.commit()
    api = asyncio.run(inspect("Find Widget"))
    cli = CliRunner().invoke(
        main, ["evaluate", "preflight", "Find Widget", "--path", str(root), "--db-path", str(db)]
    )
    assert cli.exit_code == 2, cli.output
    payload = json.loads(cli.output)
    assert payload["status"] == api["status"] == "unavailable"
    assert not payload["can_compare"] and not api["can_compare"]
    assert payload["memories"] == api["memories"] == []
    assert len(runner.jobs.list()) == initial_jobs
    assert conn.execute("SELECT COUNT(*) FROM mcp_task_runs").fetchone()[0] == 0
