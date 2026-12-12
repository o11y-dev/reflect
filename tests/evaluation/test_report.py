"""Outcome and resource reporting must keep failures and unknowns visible."""

import json
import sqlite3

import pytest

from reflect.evaluation.agents import ExternalAgent
from reflect.evaluation.models import EvaluationRateCard, EvaluationUsage
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore


def evidence(tmp_path, *, repeats=5, rates=True, cases=None):
    agent = ExternalAgent(["/private/SECRET-command"], model="test-model")
    plan = EvaluationRunner(ScenarioCatalog()).plan(
        cases or ["no-change"],
        agent,
        repeats=repeats,
        rate_card=EvaluationRateCard(
            model="test-model",
            input_per_million=1,
            cached_input_per_million=0.25,
            output_per_million=2,
            source="test quote",
        )
        if rates
        else None,
    )
    return EvaluationStore.create(tmp_path / "experiment", plan)


def record(store, assignment, *, accepted=True, tokens=10000, status="completed"):
    item = store.start_attempt(assignment)
    item.status = status
    item.exit_code = 0 if status == "completed" else -9
    item.acceptance = (
        ("passed" if accepted else "failed") if status == "completed" else "unavailable"
    )
    item.reason = "/private/SECRET-output raw prompt"
    item.elapsed_seconds = 2
    item.check_seconds = 0.25
    item.total_elapsed_seconds = 2.5
    if tokens is not None:
        item.usage = EvaluationUsage(
            input_tokens=tokens,
            cached_input_tokens=0,
            output_tokens=0,
            complete=True,
            provenance="native",
        )
    store.finish_attempt(item)


def report(store):
    from reflect.evaluation.report import build_report

    return build_report(store)


def test_cheaper_attempts_can_cost_more_per_accepted_task(tmp_path):
    store = evidence(tmp_path)
    for assignment in store.read_plan().assignment_order:
        guided = assignment.variant == "guided"
        record(
            store,
            assignment,
            accepted=not guided or assignment.repetition <= 2,
            tokens=7000 if guided else 10000,
        )
    result = report(store)
    baseline, guided = result.variants["baseline"], result.variants["guided"]
    assert baseline.accepted == 5 and guided.accepted == 2
    assert baseline.total_cost_usd == pytest.approx(0.05)
    assert guided.total_cost_usd == pytest.approx(0.035)
    assert guided.cost_per_accepted_usd / baseline.cost_per_accepted_usd == pytest.approx(1.75)
    assert result.pairs.both_accepted == 2 and result.pairs.baseline_only == 3
    assert result.pairs.complete == 5 and result.pairs.unknown == 0


def test_partial_experiment_stays_partial(tmp_path):
    store = evidence(tmp_path, repeats=2)
    assignments = store.read_plan().assignment_order
    record(store, assignments[0], tokens=0)
    store.start_attempt(assignments[1])
    result = report(store)
    assert result.recorded_attempts == 2 and result.planned_attempts == 4
    assert result.pairs.complete == 0 and result.pairs.unknown == 2
    assert sum(v.unknown for v in result.variants.values()) == 3
    assert all(v.total_cost_usd is None for v in result.variants.values())
    assert all(v.cost_per_accepted_usd is None for v in result.variants.values())
    assert result.case_mean_acceptance == {"baseline": None, "guided": None}


@pytest.mark.parametrize(
    "tokens,rates,accepted,expected",
    [
        (0, True, True, 0),
        (None, True, True, None),
        (10, False, True, None),
        (10, True, False, None),
    ],
)
def test_unknown_cost_and_no_acceptance_withhold_cost_per_success(
    tmp_path, tokens, rates, accepted, expected
):
    store = evidence(tmp_path, repeats=1, rates=rates)
    for assignment in store.read_plan().assignment_order:
        record(store, assignment, tokens=tokens, accepted=accepted)
    result = report(store)
    for variant in result.variants.values():
        assert variant.cost_per_accepted_usd == expected
        assert variant.usage_known == (0 if tokens is None else 1)
        if tokens == 0:
            assert variant.total_tokens == 0 and variant.total_cost_usd == 0


def test_failures_remain_in_resource_totals_and_pair_counts(tmp_path):
    store = evidence(tmp_path, repeats=1)
    for assignment in store.read_plan().assignment_order:
        record(store, assignment, status="timed_out", tokens=1000)
    result = report(store)
    assert result.pairs.neither_accepted == 1
    assert all(v.failed == 1 and v.total_cost_usd == 0.001 for v in result.variants.values())
    assert all(
        v.agent_seconds.count == 1 and v.agent_seconds.total == 2 for v in result.variants.values()
    )


def test_cached_input_is_not_double_counted(tmp_path):
    store = evidence(tmp_path, repeats=1)
    for assignment in store.read_plan().assignment_order:
        record(store, assignment)
    with sqlite3.connect(store.path) as conn:
        for row in conn.execute("SELECT id,record_json FROM attempts").fetchall():
            value = json.loads(row[1])
            value["usage"].update(input_tokens=10000, cached_input_tokens=4000, output_tokens=1000)
            conn.execute(
                "UPDATE attempts SET record_json=? WHERE id=?", (json.dumps(value), row[0])
            )
    result = report(store)
    assert result.variants["baseline"].total_tokens == 11000
    assert result.variants["baseline"].total_cost_usd == pytest.approx(0.009)
    assert result.rate_card_hash and result.rate_card["input_per_million"] == 1


def test_incompatible_evidence_cannot_be_reported_as_paired(tmp_path):
    store = evidence(tmp_path, repeats=1)
    record(store, store.read_plan().assignment_order[0])
    with sqlite3.connect(store.path) as conn:
        value = json.loads(conn.execute("SELECT record_json FROM attempts").fetchone()[0])
        value["input_hash"] = "different input"
        conn.execute("UPDATE attempts SET record_json=?", (json.dumps(value),))
    with pytest.raises(ValueError, match="incompatible"):
        report(store)


def test_team_renderers_exclude_paths_prompts_and_output(tmp_path):
    from reflect.evaluation.report import render_report

    store = evidence(tmp_path, repeats=1)
    for assignment in store.read_plan().assignment_order:
        record(store, assignment)
    result = report(store)
    for fmt in ("html", "markdown", "json"):
        output = render_report(result, fmt)
        assert "SECRET" not in output and str(tmp_path) not in output
        assert "raw prompt" not in output
        assert "additional scenario guidance" in output
        assert "requested" in output.lower() and "estimate" in output.lower()
    html = render_report(result, "html")
    assert 'name="viewport"' in html and "https://" not in html and "<script" not in html
    assert json.loads(render_report(result, "json"))["recorded_attempts"] == 2


@pytest.mark.parametrize("value", [True, float("inf"), -1])
def test_rate_card_requires_real_finite_nonnegative_rates(value):
    with pytest.raises(ValueError):
        EvaluationRateCard(
            model="model",
            input_per_million=value,
            cached_input_per_million=0,
            output_per_million=0,
            source="quote",
        )


def test_setup_usage_is_separate_from_ongoing_cost_and_missing_stays_unknown(tmp_path):
    from hashlib import sha256

    from reflect.evaluation.models import AcquisitionReceipt, EvaluationTreatment

    agent = ExternalAgent(["unused"], model="test-model")
    treatment = EvaluationTreatment(
        skill_id="skill",
        version_id="version",
        candidate_id="candidate",
        revision_hash="revision",
        content_hash=sha256(b"private instructions").hexdigest(),
        instructions="private instructions",
        project_root="/private/project",
        review={"status": "approved"},
    )
    acquisition = [
        AcquisitionReceipt(
            id="source",
            kind="source",
            status="failed",
            requested_model="test-model",
            configuration_hash="config",
            evidence_hash="evidence",
            prompt_hash="prompt",
            usage=EvaluationUsage(
                input_tokens=20, cached_input_tokens=5, output_tokens=10, complete=True
            ),
        ),
        AcquisitionReceipt(
            id="discovery",
            kind="discovery",
            status="failed",
            requested_model="test-model",
            configuration_hash="config",
            evidence_hash="evidence",
            prompt_hash="prompt",
        ),
    ]
    plan = EvaluationRunner(ScenarioCatalog()).plan(
        ["no-change"],
        agent,
        treatment=treatment,
        acquisition=acquisition,
        rate_card=EvaluationRateCard(
            model="test-model",
            input_per_million=1,
            cached_input_per_million=0.25,
            output_per_million=2,
            source="quote",
        ),
    )
    store = EvaluationStore.create(tmp_path / "setup", plan)
    for assignment in plan.assignment_order:
        record(store, assignment, tokens=100)
    result = report(store).model_dump()
    assert result["schema_version"] == 2
    assert result["setup"]["planned"] == 2 and result["setup"]["usage_known"] == 1
    assert result["setup"]["known_tokens"] == 30 and result["setup"]["total_cost_usd"] is None
    assert result["setup"]["known_cost_usd"] == pytest.approx(0.00003625)
    assert result["variants"]["guided"]["total_tokens"] == 100
    assert result["treatment"]["version_id"] == "version"
    assert "/private" not in json.dumps(result) and "private instructions" not in json.dumps(result)


def test_portable_report_retains_delivery_and_completion_independent_of_acceptance(tmp_path):
    from reflect.evaluation.report import render_report

    store = evidence(tmp_path, repeats=1, rates=False)
    plan = store.read_plan()
    other = EvaluationStore.create(tmp_path / "other", plan)
    for assignment in plan.assignment_order:
        for target, delivery in [(store, "missing"), (other, "delivered")]:
            item = target.start_attempt(assignment)
            item.status, item.exit_code, item.acceptance = "completed", 0, "passed"
            item.delivery = delivery if assignment.variant == "guided" else "not_applicable"
            item.completion_recorded = delivery == "delivered" and assignment.variant == "guided"
            target.finish_attempt(item)
    missing, delivered = report(store), report(other)
    assert missing.pairs == delivered.pairs
    assert delivered.model_dump()["lifecycle"]["guided"]["delivery"] == {"delivered": 1}
    assert delivered.model_dump()["lifecycle"]["guided"]["completion_recorded"] == 1
    for format in ("json", "html", "markdown"):
        assert render_report(missing, format) != render_report(delivered, format)
        assert "delivery" in render_report(delivered, format).lower()
