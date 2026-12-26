"""Prevent unsupported certainty from entering public memory/evidence contracts."""

import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import pytest

from reflect.backend_client import API_VERSION
from reflect.context import ReflectContextService
from reflect.memory import MemoryItem, MemoryService, MemorySourceMetadata
from reflect.store.migrate import load_migrations, migrate
from reflect.store.sqlite import connect_sqlite
from tests.schema_contract import LATEST_SCHEMA_VERSION


def test_missing_memory_score_is_not_replaced_with_fifty_percent(tmp_path):
    with connect_sqlite(tmp_path / "memory.db") as conn:
        migrate(conn)
        row = MemoryService(conn).remember(
            MemoryItem(
                content="Run the release gate.",
                type="note",
                scope="user",
                source_metadata=MemorySourceMetadata.manual(),
            )
        )
        assert row.get("confidence") is None
        assert row["reported_confidence"] is None
        assert row["confidence_basis"] == "unavailable"


def test_instruction_capture_does_not_claim_certainty(tmp_path):
    from reflect.views.report_tabs import build_report_tab

    (tmp_path / "AGENTS.md").write_text("Run the release gate before publishing.\n")
    with connect_sqlite(tmp_path / "memory.db") as conn:
        migrate(conn)
        service = MemoryService(conn)
        service.sync_path(tmp_path, home_root=tmp_path / "empty-home")
        row = service.list_memories(path=tmp_path)[0]
        assert row.get("confidence") is None
        assert row["reported_confidence"] is None
        public = build_report_tab(conn, "memory")["recent_memories"][0]
        assert public.get("confidence") is None
        assert public["validation_status"] == "unvalidated"


def test_memory_only_context_does_not_manufacture_an_answer_score(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Run the release gate before publishing.\n")
    with connect_sqlite(tmp_path / "memory.db") as conn:
        migrate(conn)
        MemoryService(conn).sync_path(tmp_path, home_root=tmp_path / "empty-home")
        answer = ReflectContextService(conn).ask("release gate", path=tmp_path)
        assert answer.memories
        assert answer.evidence == []
        assert answer.rule_score == 0


@pytest.mark.parametrize("value", [0, 0.75, None])
def test_provider_score_survives_normalization_without_calibration_claim(value):
    from reflect.memory.registry import LiteLLMMemoryProvider

    raw = {"key": "memory", "value": "Release gate", "metadata": {}}
    if value is not None:
        raw["metadata"]["confidence"] = value
    row = LiteLLMMemoryProvider("http://unused", "unused")._normalize_memory(raw)
    public = ReflectContextService._context_memory(row, "litellm").model_dump()
    assert "reported_confidence" in public
    assert public["reported_confidence"] == value
    assert public["confidence_basis"] == (
        "reported_uncalibrated" if value is not None else "unavailable"
    )
    assert "confidence" not in public


def test_candidate_support_weight_does_not_become_memory_certainty(tmp_path):
    from tests.memory.test_memory_candidates import pattern, workspace

    with connect_sqlite(tmp_path / "memory.db") as conn:
        migrate(conn)
        workspace(conn, tmp_path / "repo", "a")
        pattern(conn, "a", "module", 2)
        service = MemoryService(conn)
        candidate = service.candidates(path=tmp_path / "repo")[0]
        assert candidate["evidence"]["session_support"] == 2
        assert candidate.get("confidence") is None
        assert candidate["score_basis"] == "uncalibrated_rule_weight"
        remembered = service.promote_candidate(candidate["id"])
        assert remembered.get("confidence") is None
        assert remembered["reported_confidence"] is None
        assert remembered["source_metadata"]["candidate_rule_score"] == candidate["rule_score"]


def test_upgrade_preserves_legacy_scores_and_explicit_source_zero(tmp_path):
    with connect_sqlite(tmp_path / "upgrade.db") as conn:
        with patch(
            "reflect.store.migrate.load_migrations",
            return_value=[m for m in load_migrations() if m.version <= 70],
        ):
            migrate(conn)
        rows = [
            ("zero", "hook", 0.5, {"gen_ai.memory.confidence": 0}),
            ("missing", "manual", 0.5, {}),
            ("instruction", "filesystem_instruction_scan", 1.0, {"path": "AGENTS.md"}),
        ]
        for key, source, score, attrs in rows:
            conn.execute(
                "INSERT INTO memories(id,scope,type,source,confidence,raw_attrs_json,created_at,updated_at) "
                "VALUES(?,'user','note',?,?,?,'now','now')",
                (key, source, score, json.dumps(attrs)),
            )
        conn.execute(
            "INSERT INTO graph_nodes(id,kind,label,attrs_json,created_at,updated_at) VALUES('outcome','Outcome','Checks',?,'now','now')",
            (
                json.dumps(
                    {
                        "confidence": 0.8,
                        "evidence_class": "inferred",
                        "preview": "Confidence is quoted text",
                    }
                ),
            ),
        )
        before = conn.execute(
            "SELECT id,source,raw_attrs_json FROM memories ORDER BY id"
        ).fetchall()
        assert migrate(conn) == list(range(71, LATEST_SCHEMA_VERSION + 1))
        assert (
            conn.execute("SELECT id,source,raw_attrs_json FROM memories ORDER BY id").fetchall()
            == before
        )
        assert conn.execute(
            "SELECT id,legacy_confidence,reported_confidence FROM memories ORDER BY id"
        ).fetchall() == [("instruction", 1.0, None), ("missing", 0.5, None), ("zero", 0.5, 0.0)]
        attrs = json.loads(
            conn.execute("SELECT attrs_json FROM graph_nodes WHERE id='outcome'").fetchone()[0]
        )
        assert attrs == {
            "rule_score": 0.8,
            "evidence_class": "inferred",
            "preview": "Confidence is quoted text",
        }
        assert migrate(conn) == []


def test_rule_weights_are_exposed_as_rule_scores():
    from reflect.improvements.models import EvidenceRef

    public = EvidenceRef(
        entity_type="session", entity_id="s", summary_redacted="Captured reference", rule_score=0.25
    ).model_dump()
    assert "confidence" not in public
    assert public["rule_score"] == 0.25


def test_old_clients_cannot_read_new_confidence_contracts(tmp_path):
    from tests.test_dashboard_sql_api import _job_client

    client, _ = _job_client(tmp_path / "api.db", refresh=False)
    try:
        for version in range(1, API_VERSION):
            assert (
                client.get(
                    "/api/backend", headers={"X-Reflect-API-Version": str(version)}
                ).status_code
                == 409
            )
        current = client.get("/api/backend", headers={"X-Reflect-API-Version": str(API_VERSION)})
        assert current.status_code == 200
        assert current.json()["api_version"] == API_VERSION
    finally:
        client.close()


def test_pricing_reports_match_and_missing_buckets_without_synthetic_confidence():
    from reflect.pricing import ModelPricing, PricingTable, calculate_cost

    cost = calculate_cost(
        {"input": 10, "output": 1}, "m", PricingTable({"m": ModelPricing("m", 0.1)}, "cache", 0)
    )
    result = asdict(cost)
    assert cost.total_cost_usd == 1
    assert result["resolution"]["source"] == "partial"
    assert result["resolution"]["matched_model_key"] == "m"
    assert "confidence" not in result["resolution"]


def test_agent_support_inventory_has_no_static_confidence_grade():
    from reflect.agent_capabilities import get_agent_capability
    from reflect.core import _agent_support_summary

    public = _agent_support_summary(get_agent_capability("codex"))
    assert public["support_status"]
    assert public["telemetry_path"]
    assert "confidence" not in public


def test_memory_ui_reports_source_checks_without_confidence_percentages():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the authored memory renderer")
    source = Path("src/reflect/frontend/js_impact.js").read_text()
    source = source[
        source.index("function renderSqlTabPayloads(") : source.index("\nrenderSqlTabPayloads();")
    ]
    scenario = r"""
const assert=require('node:assert/strict'),vm=require('node:vm');
const elements={};
const context={D:{sqlite:{tabs:{memory:{recent_memories:[
  {id:'scanned',preview:'Instructions',confidence:0.99,validation_status:'unvalidated',exposure_count:0},
  {id:'current',preview:'Current file',confidence:1,validation_status:'validated',exposure_count:2}
]}}}},escHtml:String,fmt:String,
document:{getElementById:id=>elements[id]??=( {innerHTML:''})}};
vm.createContext(context);vm.runInContext(INPUT,context);context.renderSqlTabPayloads();
const html=elements['sql-memory-panel'].innerHTML;
assert.doesNotMatch(html,/99%|100%|>Confidence</);
assert.match(html,/Source check/);assert.match(html,/Unchecked/);assert.match(html,/Current/);
""".replace("INPUT", json.dumps(source))
    result = subprocess.run([node, "-e", scenario], text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -0.1, 1.1, True])
def test_invalid_reported_memory_score_is_rejected(tmp_path, score):
    from reflect.memory import MemoryValidationError

    with connect_sqlite(tmp_path / "invalid.db") as conn:
        migrate(conn)
        with pytest.raises(MemoryValidationError):
            MemoryService(conn).remember(
                MemoryItem(
                    content="User supplied note",
                    type="note",
                    scope="user",
                    reported_confidence=score,
                    source_metadata=MemorySourceMetadata.manual(),
                )
            )
        assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("source", "score", "expected"),
    [
        ("opentelemetry_hook", 0, 0.0),
        ("opentelemetry_hook", None, None),
        ("codex_session_context", 1, None),
        ("filesystem_instruction_scan", 1, None),
        ("graph_candidate", 0.7, None),
    ],
)
def test_native_memory_normalization_preserves_only_source_reported_scores(
    tmp_path, source, score, expected
):
    from reflect.store.normalize import _insert_memory_record

    attrs = {"gen_ai.memory.id": "memory", "gen_ai.memory.source": source}
    if score is not None:
        attrs["gen_ai.memory.confidence"] = score
    raw = {"event_type": "memory", "observed_at": "now", "attrs_json": json.dumps(attrs)}
    with connect_sqlite(tmp_path / "native.db") as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s','now','now','now')"
        )
        conn.execute(
            "INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES('p','s',1,'memory','now','now','now')"
        )
        _insert_memory_record(
            conn, raw_event=raw, attrs=attrs, session_id="s", step_id="p", timestamp="now"
        )
        row = MemoryService(conn).inspect("memory")
        assert row["reported_confidence"] == expected
        assert row["raw_attrs"]["gen_ai.memory.source"] == source
        assert (
            conn.execute("SELECT raw_attrs_json FROM memories").fetchone()[0] == raw["attrs_json"]
        )


@pytest.mark.parametrize("value", [0, 0.75, None])
def test_agentmemory_search_qualifies_native_scores(value):
    from reflect.memory.registry import AgentMemoryProvider

    provider = AgentMemoryProvider("http://unused")
    raw = {"id": "native", "content": "Release gate"}
    if value is not None:
        raw["confidence"] = value
    with patch.object(provider, "_json_request", return_value={"results": [raw]}):
        result = provider.search("release")[0].item
    assert result["reported_confidence"] == value
    assert result["confidence_basis"] == (
        "reported_uncalibrated" if value is not None else "unavailable"
    )
    assert "confidence" not in result
    assert raw == {
        "id": "native",
        "content": "Release gate",
        **({"confidence": value} if value is not None else {}),
    }


@pytest.mark.parametrize("value", [0, 0.75, None])
def test_omega_scores_are_reported_without_using_strength_or_relevance(tmp_path, value):
    from tests.memory.test_omega_provider import _provider

    provider, stores = _provider(tmp_path)
    original = provider._store_factory

    def factory(**kwargs):
        store = original(**kwargs)
        if value is not None:
            store.rows[0].metadata["reflect_memory"].update(
                confidence=value, confidence_basis="reported_uncalibrated"
            )
        return store

    provider._store_factory = factory
    row = provider.search("release")[0].item
    assert row["reported_confidence"] == value
    assert row["confidence_basis"] == (
        "reported_uncalibrated" if value is not None else "unavailable"
    )
    assert "confidence" not in row
    assert stores[0].rows[0].strength == 0.8


def test_later_explicit_zero_updates_source_score_without_defaulting(tmp_path):
    from reflect.store.normalize import _insert_memory_record

    with connect_sqlite(tmp_path / "updates.db") as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s','now','now','now')"
        )
        conn.execute(
            "INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES('p','s',1,'memory','now','now','now')"
        )
        for value in (None, 0, None):
            attrs = {"gen_ai.memory.id": "memory", "gen_ai.memory.source": "opentelemetry_hook"}
            if value is not None:
                attrs["gen_ai.memory.confidence"] = value
            _insert_memory_record(
                conn,
                raw_event={
                    "event_type": "memory",
                    "observed_at": "now",
                    "attrs_json": json.dumps(attrs),
                },
                attrs=attrs,
                session_id="s",
                step_id="p",
                timestamp="now",
            )
        assert MemoryService(conn).inspect("memory")["reported_confidence"] == 0.0


@pytest.mark.parametrize("value", [0, 0.5, 1])
def test_legacy_reflect_provider_defaults_are_not_claimed_as_reported(value, tmp_path):
    from types import SimpleNamespace

    from reflect.memory.registry import LiteLLMMemoryProvider
    from tests.memory.test_omega_provider import _provider

    litellm = LiteLLMMemoryProvider("http://unused", "unused")
    raw = {
        "key": "old",
        "value": "Old note",
        "metadata": {"reflect_memory_id": "old", "confidence": value},
    }
    row = litellm._normalize_memory(raw)
    assert row["reported_confidence"] is None
    assert row["confidence_basis"] == "unavailable"
    assert row["raw_attrs"]["metadata"]["confidence"] == value
    omega, _ = _provider(tmp_path)
    row = omega._normalize(
        SimpleNamespace(
            id="old",
            content="Old note",
            metadata={"source": "reflect", "reflect_memory": {"id": "old", "confidence": value}},
        )
    )
    assert row["reported_confidence"] is None
    assert row["confidence_basis"] == "unavailable"
    assert row["raw_attrs"]["omega_metadata"]["reflect_memory"]["confidence"] == value


def test_explicit_zero_round_trips_through_provider_writes(tmp_path):
    from types import SimpleNamespace

    from reflect.memory.registry import LiteLLMMemoryProvider
    from tests.memory.test_omega_provider import _provider

    item = MemoryItem(
        id="new",
        content="User note",
        type="note",
        scope="user",
        reported_confidence=0,
        source_metadata=MemorySourceMetadata.manual(),
    )
    litellm = LiteLLMMemoryProvider("http://unused", "unused")
    row = litellm._normalize_memory(
        {"key": "new", "value": "User note", "metadata": litellm._metadata_for_item(item)}
    )
    assert row["reported_confidence"] == 0
    omega, stores = _provider(tmp_path)
    omega.remember(item)
    row = omega._normalize(
        SimpleNamespace(id="new", content="User note", metadata=stores[0].stored[0]["metadata"])
    )
    assert row["reported_confidence"] == 0


def test_upgrade_recovers_later_explicit_zero_from_retained_native_evidence(tmp_path):
    with connect_sqlite(tmp_path / "later.db") as conn:
        with patch(
            "reflect.store.migrate.load_migrations",
            return_value=[m for m in load_migrations() if m.version <= 70],
        ):
            migrate(conn)
        conn.execute(
            "INSERT INTO sessions(id,started_at,created_at,updated_at) VALUES('s','now','now','now')"
        )
        conn.execute(
            "INSERT INTO memories(id,scope,type,source,raw_attrs_json,created_at,updated_at) "
            "VALUES('m','project','note','opentelemetry_hook','{}','now','now')"
        )
        attrs = json.dumps({"gen_ai.memory.id": "m", "gen_ai.memory.confidence": 0})
        conn.execute(
            "INSERT INTO steps(id,session_id,seq,type,started_at,raw_attrs_json,created_at,updated_at) "
            "VALUES('later','s',1,'memory','later',?,'now','now')",
            (attrs,),
        )
        assert migrate(conn) == list(range(71, LATEST_SCHEMA_VERSION + 1))
        assert MemoryService(conn).inspect("m")["reported_confidence"] == 0
        assert (
            conn.execute("SELECT raw_attrs_json FROM steps WHERE id='later'").fetchone()[0] == attrs
        )


@pytest.mark.parametrize("edited", [False, True])
def test_upgrade_keeps_saved_procedures_and_review_revision_links(tmp_path, edited):
    from contextlib import closing
    from copy import deepcopy

    from reflect.improvements.models import ProcedureDefinition, TaskIntent
    from reflect.improvements.repository import ImprovementRepository
    from reflect.improvements.workflow_identity import workflow_revision_hash
    from reflect.improvements.workflows import WorkflowService
    from reflect.store.sqlite import mark_snapshot
    from reflect.store.user_state import UserStateStore
    from reflect.store.user_state_migration import UserStateMigration
    from tests.test_dashboard_sql_api import _seed_improvement_ledger, _seed_sql_report_db

    db = tmp_path / "reflect.db"
    _seed_sql_report_db(db)
    observation_id = _seed_improvement_ledger(db)
    ref = {
        "entity_type": "session",
        "entity_id": "sess-sql",
        "summary_redacted": "Confidence is quoted text",
        "confidence": 0.8,
        "attrs": {"confidence": "original captured value"},
    }
    intent = {
        "state": "identified",
        "family": "debugging",
        "reason": "Captured task request",
        "source_refs": [ref],
    }
    definition = {
        "task_intent": intent,
        "applicability": {"scope": "project"},
        "inputs": ["change"],
        "steps": [
            {
                "action": action,
                "target_parameter": "change",
                "evidence_required": "Captured call",
                "decision": "Stop if unavailable",
                "source_kind": "observed",
                "source_refs": [ref],
            }
            for action in ("Inspect the change", "Check the change")
        ],
        "stop_conditions": ["No target"],
        "expected_output": "Checked change",
    }
    with connect_sqlite(db) as conn:
        candidate_id, title, raw = conn.execute(
            "SELECT id,title,content_json FROM workflow_candidates"
        ).fetchone()
        content = json.loads(raw)
        content.update(procedure_definition=definition, independent_session_count=3)
        old_revision = workflow_revision_hash(title, content)
        conn.execute(
            "UPDATE workflow_candidates SET content_json=?,revision_hash=?,status='approved',reviewer='user' WHERE id=?",
            (json.dumps(content), old_revision, candidate_id),
        )
        conn.execute(
            "UPDATE observations SET baseline_query_json=? WHERE id=?",
            (json.dumps({"task_intent": intent}), observation_id),
        )
        conn.execute(
            "INSERT INTO workflow_versions(id,candidate_id,version,content_json,content_hash,status,created_at) "
            "VALUES('saved-version',?,1,?,'installed-instruction-hash','approved','now')",
            (candidate_id, json.dumps(content)),
        )
        mark_snapshot(conn, ready=True)
    state = UserStateStore(tmp_path / "user-state.db")
    migration = UserStateMigration(db, state)
    # Simulate the existing action store produced by the pre-71 binary.
    with patch("reflect.store.migrate._migrate_evidence_reference_scores"):
        migration.run()
    with closing(connect_sqlite(state.path)) as conn:
        conn.execute("UPDATE user_state_metadata SET value=70 WHERE key='context_schema_version'")
        if edited:
            saved = deepcopy(content)
            saved["steps"] = ["User-edited instructions"]
            conn.execute(
                "UPDATE workflow_candidates SET content_json=?,revision_hash=? WHERE id=?",
                (json.dumps(saved), workflow_revision_hash(title, saved), candidate_id),
            )
        conn.commit()
    with connect_sqlite(db) as conn:
        conn.execute("DROP TRIGGER evidence_revision_memories_update")
        conn.execute("ALTER TABLE memories DROP COLUMN reported_confidence")
        conn.execute("ALTER TABLE memories RENAME COLUMN legacy_confidence TO confidence")
        conn.execute("ALTER TABLE memory_candidates RENAME COLUMN rule_score TO confidence")
        conn.execute("DELETE FROM schema_migrations WHERE version=71")
        conn.commit()
        assert migrate(conn) == [71]
        candidate = ImprovementRepository(conn).get_candidate(candidate_id)
        assert WorkflowService.suggestion_assessment(candidate)["eligible"]
        parsed = ProcedureDefinition.model_validate(candidate.content["procedure_definition"])
        assert parsed.task_intent.source_refs[0].rule_score == 0.8
        assert parsed.task_intent.source_refs[0].attrs == ref["attrs"]
        observed = json.loads(
            conn.execute(
                "SELECT baseline_query_json FROM observations WHERE id=?", (observation_id,)
            ).fetchone()[0]
        )
        assert TaskIntent.model_validate(observed["task_intent"]).source_refs[0].rule_score == 0.8
        assert candidate.revision_hash == workflow_revision_hash(title, candidate.content)
        assert migrate(conn) == []
        evidence_revision = candidate.revision_hash
    assert migration.run() is False
    with closing(connect_sqlite(state.path)) as conn:
        saved_content, status, revision = conn.execute(
            "SELECT content_json,status,revision_hash FROM workflow_candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
        saved_content = json.loads(saved_content)
        assert status == "approved"
        assert revision == workflow_revision_hash(title, saved_content)
        assert (
            conn.execute(
                "SELECT evidence_revision_hash FROM workflow_review_ownership WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()[0]
            == evidence_revision
        )
        saved_raw, saved_hash = conn.execute(
            "SELECT content_json,content_hash FROM workflow_versions WHERE id='saved-version'"
        ).fetchone()
        assert saved_hash == "installed-instruction-hash"
        ProcedureDefinition.model_validate(json.loads(saved_raw)["procedure_definition"])
        if edited:
            assert saved_content["steps"] == ["User-edited instructions"]
        before = conn.execute("SELECT * FROM workflow_candidates").fetchall()
    assert migration.run() is False
    with closing(connect_sqlite(state.path)) as conn:
        assert conn.execute("SELECT * FROM workflow_candidates").fetchall() == before
