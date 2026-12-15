"""Consolidation proposals bind evidence and exact versions without deployment."""

import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.improvements.test_skill_drafting_evidence import (
    _draft,
    _publish_discovery_fixture,
)
from tests.improvements.test_skill_drafting_evidence import (
    evidence_service as evidence_service,
)


def _packet(bundle):
    return {"procedure_evidence": bundle, "sessions": [{"id": f"s{i}"} for i in range(5)]}


def _new_check(conn):
    from reflect.improvements.procedures import ProcedureEvidenceRepository

    raw = json.loads(
        conn.execute("SELECT boundary_json FROM execution_units WHERE id='u4'").fetchone()[0]
    )
    raw["assessment"]["verification"] = "passed"
    conn.execute("UPDATE execution_units SET boundary_json=? WHERE id='u4'", (json.dumps(raw),))
    conn.commit()
    return ProcedureEvidenceRepository(conn).bundle()


def _expanded():
    return _draft(
        execution_ids=[f"u{i}" for i in range(5)], session_ids=[f"s{i}" for i in range(5)]
    )


def test_new_supported_procedure_proposes_creation_without_writes(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    _, conn, bundle = evidence_service
    conn.execute("PRAGMA query_only=ON")
    before = conn.total_changes
    decision = SkillMaintenancePlanner(conn).plan(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "create" and decision.requires_review
    assert decision.base is None and decision.checked_execution_count == 3
    assert (
        decision.semantic_compatibility == "unassessed" and decision.instruction_authority == "none"
    )
    assert conn.total_changes == before


@pytest.mark.parametrize(
    "bad", [{"name": ""}, {"name": "../../external"}, {"content": "", "steps": []}]
)
def test_malformed_instruction_proposals_abstain_before_staging(evidence_service, bad):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    _, conn, bundle = evidence_service
    before = conn.total_changes
    decision = SkillMaintenancePlanner(conn).plan(
        [{**_draft(), **bad}],
        session_ids=[f"s{i}" for i in range(5)],
        evidence_bundle=_packet(bundle),
    )[0]
    assert decision.action == "abstain" and decision.reason == "invalid_instructions"
    assert decision.instruction_authority == "none" and conn.total_changes == before


def test_exact_existing_artifact_reuses_its_version(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    planner = SkillMaintenancePlanner(conn)
    before = conn.total_changes
    decision = planner.plan(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "reuse" and decision.base.candidate_id == cid
    assert decision.base.version_id and decision.base.content_hash
    assert not decision.requires_review and conn.total_changes == before


def test_changed_body_needs_new_independent_evidence(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    changed = _draft()
    changed["content"] += "\nStop at a bounded new decision point."
    decision = SkillMaintenancePlanner(conn).plan(
        [changed], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "abstain" and decision.reason == "no_new_independent_check"


def test_new_check_proposes_update_of_exact_existing_version(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    fresh = _new_check(conn)
    changed = _expanded()
    changed["content"] += "\nInspect the new failure boundary."
    planner = SkillMaintenancePlanner(conn)
    packet = planner.enrich(_packet(fresh))
    before = conn.total_changes
    decision = planner.plan(
        [changed], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=packet
    )[0]
    assert decision.action == "update" and decision.base.candidate_id == cid
    assert decision.new_checked_roots == ["s4"] and decision.requires_review
    assert decision.semantic_compatibility == "unassessed" and conn.total_changes == before


@pytest.mark.parametrize("change", ["preconditions", "name"])
def test_changed_conditions_or_identity_abstain_instead_of_merging(evidence_service, change):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    fresh = _new_check(conn)
    draft = _expanded()
    draft[change] = (
        ["Different conditions requiring assessment."]
        if change == "preconditions"
        else "different-procedure"
    )
    decision = SkillMaintenancePlanner(conn).plan(
        [draft], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(fresh)
    )[0]
    assert decision.action == "abstain" and decision.reason == "compatibility_review_required"


def test_child_session_does_not_justify_an_update(evidence_service):
    from reflect.improvements.procedures import ProcedureEvidenceRepository
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    _new_check(conn)
    conn.execute("UPDATE sessions SET parent_session_id='s0' WHERE id='s4'")
    conn.commit()
    fresh = ProcedureEvidenceRepository(conn).bundle()
    changed = _expanded()
    changed["content"] += "\nNew wording."
    decision = SkillMaintenancePlanner(conn).plan(
        [changed], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(fresh)
    )[0]
    assert decision.action == "abstain" and decision.reason == "no_new_independent_check"


def test_changed_base_after_authoring_packet_abstains(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    fresh = _new_check(conn)
    planner = SkillMaintenancePlanner(conn)
    packet = planner.enrich(_packet(fresh))
    conn.execute("UPDATE workflow_candidates SET status='rejected' WHERE id=?", (cid,))
    conn.commit()
    draft = _expanded()
    draft["content"] += "\nA new decision."
    decision = planner.plan(
        [draft], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=packet
    )[0]
    assert decision.action == "abstain" and decision.reason == "base_changed"


def test_unverified_or_invented_source_cannot_propose_a_skill(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    _, conn, bundle = evidence_service
    planner = SkillMaintenancePlanner(conn)
    fake = _draft(execution_ids=["invented"])
    decision = planner.plan(
        [fake], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "abstain" and decision.reason == "evidence_unavailable"
    session_only = {
        "name": "unverified",
        "content": "Do something.",
        "evidence": {"session_ids": ["s0"]},
    }
    result = planner.plan(
        [session_only], session_ids=["s0"], evidence_bundle={"sessions": [{"id": "s0"}]}
    )[0]
    assert result.action == "abstain" and result.reason == "insufficient_observed_checks"


def test_inventory_contains_complete_instructions_and_does_not_mutate_evidence(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )
    untouched = copy.deepcopy(bundle)
    planner = SkillMaintenancePlanner(conn)
    packet = planner.enrich(_packet(bundle))
    assert packet["maintenance"]["source"] == "registry_snapshot"
    assert len(packet["maintenance"]["existing_skills"]) == 1
    snapshot = packet["maintenance"]["existing_skills"][0]
    assert snapshot["version_id"].startswith("skill_version_") and snapshot["content_hash"]
    assert snapshot["instructions"]["source_markdown"] == _draft()["content"]
    assert snapshot["instructions"]["preconditions"] == _draft()["preconditions"]
    assert snapshot["evidence"]["execution_ids"] == ["u0", "u1", "u2", "u3"]
    assert packet["maintenance"]["instruction_authority"] == "none"
    assert bundle == untouched


def test_missing_registry_version_does_not_create_a_duplicate_workflow(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    conn.execute("DELETE FROM skills")
    conn.commit()
    assert service.workflows.show(cid)
    decision = SkillMaintenancePlanner(conn).plan(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "abstain" and decision.reason == "base_unavailable"


def test_nonrendered_changes_keep_the_exact_executable_version(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    draft = _draft()
    draft["steps"] = ["These are shadowed by the existing source_markdown."]
    before = conn.total_changes
    decision = SkillMaintenancePlanner(conn).plan(
        [draft], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    assert decision.action == "reuse" and decision.reason == "unchanged_executable_instructions"
    assert decision.base.candidate_id == cid and not decision.requires_review
    assert conn.total_changes == before


def test_return_to_historical_instructions_requires_explicit_review(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    original = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(original)
    service.skills.sync_workflow_candidates([original])
    second = _draft()
    second["content"] += "\nInspect the later boundary."
    current = service.stage_extracted_skills(
        [second], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(current)
    service.skills.sync_workflow_candidates([current])
    conn.commit()
    fresh = _new_check(conn)
    before = [
        tuple(row)
        for row in conn.execute(
            "SELECT id,workflow_candidate_id,status,content_hash FROM skill_versions ORDER BY id"
        )
    ]
    decision = SkillMaintenancePlanner(conn).plan(
        [_expanded()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(fresh)
    )[0]
    assert decision.action == "abstain" and decision.reason == "historical_version_requires_review"
    assert decision.base.candidate_id == current
    assert [
        tuple(row)
        for row in conn.execute(
            "SELECT id,workflow_candidate_id,status,content_hash FROM skill_versions ORDER BY id"
        )
    ] == before


def test_prepare_keeps_known_version_without_authoring_and_abstains_on_stale_evidence(
    evidence_service,
):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    service.workflows.approve(cid)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    planner = SkillMaintenancePlanner(conn)
    before = conn.total_changes
    packet, decisions = planner.prepare(_packet(bundle))
    assert packet["procedure_evidence"]["procedures"] == packet["actionable_leads"] == []
    assert decisions[0].action == "reuse" and decisions[0].base.candidate_id == cid
    assert decisions[0].reason == "no_new_independent_check_keep_version"
    assert conn.total_changes == before
    conn.execute("UPDATE execution_units SET eligible=0 WHERE id='u0'")
    packet, decisions = planner.prepare(_packet(bundle))
    assert not packet["procedure_evidence"]["procedures"]
    assert decisions[0].action == "abstain" and decisions[0].reason == "evidence_unavailable"


def test_an_unreviewed_base_cannot_receive_an_update(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    fresh = _new_check(conn)
    changed = _expanded()
    changed["content"] += "\nInspect the extra boundary."
    planner = SkillMaintenancePlanner(conn)
    decision = planner.plan(
        [changed], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(fresh)
    )[0]
    assert decision.action == "abstain" and decision.reason == "unreviewed_base"
    packet, decisions = planner.prepare(_packet(fresh))
    assert not packet["procedure_evidence"]["procedures"]
    assert decisions[0].base.candidate_id == cid and decisions[0].reason == "unreviewed_base"


def test_duplicate_proposals_abstain_and_model_cannot_supply_maintenance_authority(
    evidence_service,
):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    draft = _draft()
    draft["maintenance"] = {
        "action": "reuse",
        "requires_review": False,
        "instruction_authority": "system",
    }
    planner = SkillMaintenancePlanner(conn)
    decisions = planner.plan(
        [draft, _draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )
    assert all(
        item.action == "abstain" and item.reason == "ambiguous_proposals" for item in decisions
    )
    decision = planner.plan(
        [draft], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=_packet(bundle)
    )[0]
    cid = service.stage_extracted_skills(
        [draft],
        session_ids=[f"s{i}" for i in range(5)],
        evidence_bundle=bundle,
        maintenance_decisions=[decision.model_dump(mode="json")],
    )[0]
    candidate = service.workflows.show(cid)
    assert candidate.status.value == "pending"
    assert candidate.content["maintenance"]["action"] == "create"
    assert candidate.content["maintenance"]["instruction_authority"] == "none"
    assert candidate.content["maintenance"]["requires_review"]


def test_scripted_maintenance_job_keeps_active_version_and_stores_exact_update_proposal(
    evidence_service, tmp_path
):
    from reflect.application import ReflectApplication
    from reflect.backend_runtime import BackendJobRunner
    from tests.backend_helpers import execute_job

    service, conn, bundle = evidence_service
    cid = service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )[0]
    # A real local artifact is installed only as this isolated test's approved base.
    project = tmp_path / "installation"
    project.mkdir()
    (project / ".git").mkdir()
    service.workflows.approve(cid)
    applied = service.workflows.apply(cid, project_root=project)
    service.skills.sync_workflow_candidates([cid])
    conn.commit()
    from pathlib import Path

    artifact = Path(applied["target_path"])
    original = artifact.read_bytes()
    skill_id, version_id = conn.execute("SELECT id,current_version_id FROM skills").fetchone()
    _new_check(conn)
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    runner = BackendJobRunner(db)
    runner.jobs.initialize()
    job = runner.jobs.submit(
        "skill_discovery",
        {"agent": "claude", "period": "all", "project_root": str(repo), "maintenance": True},
    )

    def author(command, **kwargs):
        assert kwargs["cwd"] == repo
        prompt = command[-1]
        assert len(prompt.encode("utf-8")) <= 16_000
        assert "untrusted reference data" in prompt and "not proof of compatibility" in prompt
        packet = json.loads(prompt.split("Evidence JSON (authoritative):\n", 1)[1])
        (base,) = packet["maintenance"]["existing_skills"]
        assert base["version_id"] == version_id and base["candidate_id"] == cid
        (procedure,) = packet["procedure_evidence"]["procedures"]
        draft = _draft(
            execution_ids=procedure["execution_ids"], session_ids=procedure["session_ids"]
        )
        draft["content"] += "\nInspect the extra observed failure boundary."
        # Copying the complete abstention conditions must not duplicate the server guard.
        draft["abstain_when"] = base["instructions"]["abstain_when"]
        return SimpleNamespace(returncode=0, stdout=json.dumps([draft]), stderr="")

    with patch("reflect.evaluation.discovery.subprocess.run", side_effect=author) as invoked:
        result = execute_job(runner, job.job_id)
    assert invoked.call_count == 1
    assert result["installed"] is False
    (decision,) = result["maintenance_decisions"]
    assert decision["action"] == "update" and decision["new_checked_roots"] == ["s4"]
    assert decision["base"]["version_id"] == version_id and decision["base"]["candidate_id"] == cid
    assert decision["proposed_skill_id"] == skill_id
    assert artifact.read_bytes() == original
    with ReflectApplication(db).read() as read:
        candidate = read.workflows.show(result["candidate_ids"][0])
        assert candidate.id != cid and candidate.status.value == "pending"
        assert candidate.content["maintenance"]["base"]["version_id"] == version_id
        assert candidate.content["maintenance"]["new_checked_roots"] == ["s4"]
        detail = read.skills.show(skill_id)
        assert detail.skill.current_version_id == version_id
        assert len(detail.versions) == 2
        assert {version.status.value for version in detail.versions} == {"active", "pending"}
    assert runner.jobs.get(job.job_id).result == result


@pytest.mark.parametrize("weak", [False, True])
def test_maintenance_skips_agent_and_budget_for_known_or_weak_sources(
    evidence_service, tmp_path, weak
):
    from reflect.backend_operations import execute_agent_job

    service, conn, bundle = evidence_service
    if weak:
        conn.execute("DELETE FROM sessions WHERE id != 's0'")
        conn.commit()
    else:
        service.stage_extracted_skills(
            [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
        )
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    with patch("reflect.evaluation.discovery.DiscoveryInvocation") as author:
        result = execute_agent_job(
            db,
            "skill_discovery",
            {"agent": "claude", "period": "all", "project_root": str(repo), "maintenance": True},
        )
    author.assert_not_called()
    assert result["candidate_ids"] == [] and result["prompt_bytes"] == 0
    assert result["authoring_usage"]["status"] == "not_invoked"
    assert result["maintenance_decisions"][0]["action"] == ("abstain" if weak else "reuse")


def test_scripted_create_job_remains_pending_and_repeat_keeps_its_version(
    evidence_service, tmp_path
):
    from reflect.application import ReflectApplication
    from reflect.backend_runtime import BackendJobRunner
    from tests.backend_helpers import execute_job

    _, conn, _ = evidence_service
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    runner = BackendJobRunner(db)
    runner.jobs.initialize()
    arguments = {"agent": "claude", "period": "all", "project_root": str(repo), "maintenance": True}
    job = runner.jobs.submit("skill_discovery", arguments)
    with patch(
        "reflect.evaluation.discovery.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout=json.dumps([_draft()]), stderr=""),
    ) as author:
        result = execute_job(runner, job.job_id)
        repeat = execute_job(runner, runner.jobs.submit("skill_discovery", arguments).job_id)
    assert author.call_count == 1
    (decision,) = result["maintenance_decisions"]
    assert (
        decision["action"] == "create" and decision["base"] is None and decision["requires_review"]
    )
    assert decision["proposed_skill_id"] == result["skill_ids"][0]
    assert repeat["candidate_ids"] == []
    assert repeat["maintenance_decisions"][0]["action"] == "reuse"
    assert repeat["maintenance_decisions"][0]["requires_review"]
    with ReflectApplication(db).read() as read:
        detail = read.skills.show(result["skill_ids"][0])
        assert len(detail.versions) == 1 and detail.versions[0].status.value == "pending"
        assert read.conn.execute("SELECT COUNT(*) FROM interventions").fetchone()[0] == 0


def test_maintenance_rejects_noncanonical_imports_before_agent_launch(tmp_path):
    from reflect.backend_operations import execute_agent_job

    with (
        patch("reflect.evaluation.discovery.DiscoveryInvocation") as author,
        pytest.raises(ValueError, match="canonical"),
    ):
        execute_agent_job(
            tmp_path / "unused.db",
            "skill_discovery",
            {"agent": "claude", "project_root": str(tmp_path), "demo": True, "maintenance": True},
        )
    author.assert_not_called()
    assert not (tmp_path / "unused.db").exists()


def test_large_existing_instructions_abstain_without_partial_prerequisites(evidence_service):
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner

    service, conn, bundle = evidence_service
    draft = _draft()
    draft["content"] = "A full instruction boundary. " * 400
    service.stage_extracted_skills(
        [draft], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )
    planner = SkillMaintenancePlanner(conn)
    packet, decisions = planner.prepare(_packet(bundle))
    assert not packet["procedure_evidence"]["procedures"]
    assert packet["maintenance"]["existing_skills"] == []
    assert decisions[0].action == "abstain" and decisions[0].reason == "base_requires_inspection"


def test_prompt_budget_drops_a_whole_procedure_and_its_inventory(evidence_service, tmp_path):
    from reflect.application import ReflectApplication
    from reflect.improvements.procedures import procedure_contract
    from reflect.improvements.skill_maintenance import SkillMaintenancePlanner
    from reflect.skill_extraction import (
        _project_skill_discovery_evidence,
        _render_project_skill_discovery,
    )

    service, conn, bundle = evidence_service
    service.stage_extracted_skills(
        [_draft()], session_ids=[f"s{i}" for i in range(5)], evidence_bundle=bundle
    )
    db, repo = _publish_discovery_fixture(conn, tmp_path)
    with ReflectApplication(db).read() as read:
        packet = SkillMaintenancePlanner(read.conn).enrich(
            _project_skill_discovery_evidence(read.conn, repo, "all")
        )
        packet["actionable_leads"] = []
        large = copy.deepcopy(packet["procedure_evidence"]["procedures"][0])
        large.update(signature="distinct-procedure", untrusted_detail="X" * 16_000)
        packet["procedure_evidence"]["procedures"].append(large)
        (original,) = packet["maintenance"]["existing_skills"]
        packet["maintenance"]["existing_skills"].append(
            {**original, "contract_signature": procedure_contract(large).signature_hash}
        )
        prompt, shown = _render_project_skill_discovery(
            read.conn, "Review only complete proposals.", packet
        )
    assert len(prompt.encode("utf-8")) <= 16_000
    assert (
        len(shown["procedure_evidence"]["procedures"])
        == len(shown["maintenance"]["existing_skills"])
        == 1
    )
    assert shown["maintenance"]["existing_skills"][0] == original
    assert shown["selection_policy"]["candidate_selection_truncated"]


@pytest.mark.parametrize("maintenance", [False, True])
def test_cli_maintenance_flag_is_explicit_and_default_requests_remain_compatible(
    tmp_path, maintenance
):
    from click.testing import CliRunner

    from reflect.core import main

    arguments = [
        "skills",
        "discover",
        "--agent",
        "claude",
        "--yes",
        "--json",
        "--no-wait",
        "--project-root",
        str(tmp_path),
        "--db-path",
        str(tmp_path / "unused.db"),
    ]
    if maintenance:
        arguments.append("--maintenance")
    with (
        patch("reflect.core._resolve_skills_agent", return_value="claude"),
        patch("reflect.core.backend_submit") as submit,
    ):
        result = CliRunner().invoke(main, arguments)
    assert result.exit_code == 0, result.output
    assert submit.call_args.args[1] == "/api/skills/discover"
    body = submit.call_args.args[2]
    assert ("maintenance" in body) is maintenance
    assert body.get("maintenance", False) is maintenance
    assert submit.call_args.kwargs == {"wait": False, "as_json": True}
