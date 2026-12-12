"""Saved experiments bind exact content and reserve every attempted invocation."""

import hashlib
import json
import sqlite3
import sys

import pytest

from reflect.evaluation.agents import ExternalAgent, ReferenceAgent
from reflect.evaluation.models import EvaluationPlan
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore


def plan():
    return EvaluationRunner(ScenarioCatalog()).plan(["no-change"], ReferenceAgent())


def test_saved_plan_executes_once_without_reconstruction(tmp_path):
    runner, agent = EvaluationRunner(ScenarioCatalog()), ReferenceAgent()
    frozen = runner.plan(["no-change"], agent)
    store = EvaluationStore.create(tmp_path / "saved", frozen)
    runner.run_saved(store, agent)
    assert len(store.read_attempts()) == 2
    assert all(item.accepted is True for item in store.read_attempts())
    assert store.invocation_count() == 2
    with pytest.raises(ValueError, match="already|started"):
        runner.run_saved(store, agent)


def test_budget_rejects_unaffordable_plan_and_counts_failed_attempts(tmp_path):
    raw = plan().model_dump()
    raw["max_invocations"] = 1
    with pytest.raises(ValueError, match="budget|invocation"):
        EvaluationPlan.model_validate(raw)
    agent = ExternalAgent([sys.executable, "-c", "raise SystemExit(3)"])
    runner = EvaluationRunner(ScenarioCatalog())
    frozen = runner.plan(["no-change"], agent)
    store = runner.run(frozen, tmp_path / "failed", agent)
    assert store.invocation_count() == 2
    with pytest.raises(ValueError):
        store.start_attempt(frozen.assignment_order[0])
    assert store.invocation_count() == 2


def test_treatment_binds_literal_content_and_approval_snapshot():
    from reflect.evaluation.models import EvaluationTreatment

    text = "  exact procedure\n"
    raw = {
        "skill_id": "s",
        "version_id": "v",
        "candidate_id": "c",
        "revision_hash": "revision",
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "instructions": text,
        "project_root": "/isolated/project",
        "provenance": {"source_sessions": ["one", "two", "three"]},
        "review": {"actor": "operator", "status": "approved"},
    }
    treatment = EvaluationTreatment(**raw)
    assert treatment.instructions == text
    before = treatment.snapshot_hash
    changed = {**raw, "provenance": {"source_sessions": ["different"]}}
    assert EvaluationTreatment(**changed).snapshot_hash != before
    with pytest.raises(ValueError, match="hash|content"):
        EvaluationTreatment(**{**raw, "instructions": "changed"})
    frozen = EvaluationPlan.model_validate(
        {
            **plan().model_dump(),
            "mode": "agent",
            "agent": ExternalAgent(["codex"], model="selected").spec.model_dump(),
            "method": "skill_mcp",
            "treatment": raw,
        }
    )
    assert (
        next(a for a in frozen.assignment_order if a.variant == "guided").delivered_guidance_hash
        == raw["content_hash"]
    )


def test_forward_migration_preserves_original_evidence_and_outcomes(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    raw = plan().model_dump()
    raw["schema_version"] = 1
    # Historical schema 1 had no treatment, receipt, method or budget fields.
    for key in ("method", "treatment", "acquisition", "max_invocations", "repository"):
        raw.pop(key, None)
    from reflect.evaluation.models import content_hash

    original_hash = content_hash(raw)
    with sqlite3.connect(root / "evidence.sqlite3") as conn:
        conn.executescript(
            "CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL); CREATE TABLE attempts(id TEXT PRIMARY KEY,ordinal INTEGER NOT NULL UNIQUE,record_json TEXT NOT NULL);"
        )
        conn.executemany(
            "INSERT INTO metadata VALUES (?,?)",
            [("schema_version", "1"), ("plan", json.dumps(raw)), ("plan_hash", original_hash)],
        )
    store = EvaluationStore(root)
    store.migrate()
    assert store.read_plan().schema_version == 2
    assert store.read_plan().mode == "demo" and store.read_plan().treatment is None
    with sqlite3.connect(store.path) as conn:
        metadata = dict(conn.execute("SELECT key,value FROM metadata"))
    assert metadata["original_plan_hash"] == original_hash
    assert json.loads(metadata["original_plan"]) == raw
    assert (root / "evidence.schema1.sqlite3").is_file()
    assert store.read_attempts() == []
