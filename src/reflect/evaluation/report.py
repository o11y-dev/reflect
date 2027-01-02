"""One typed, aggregate-only read model for terminal and portable team reports."""

from __future__ import annotations

import math
import re
from collections import Counter
from html import escape
from statistics import median
from typing import Literal

from reflect.evaluation.models import (
    EvaluationAttempt,
    EvaluationCaseReport,
    EvaluationDistribution,
    EvaluationLifecycleCoverage,
    EvaluationPairs,
    EvaluationPlan,
    EvaluationReport,
    EvaluationSetup,
    EvaluationTreatmentSummary,
    EvaluationVariant,
    content_hash,
)
from reflect.evaluation.store import EvaluationStore
from reflect.pricing import ModelPricing, PricingTable, calculate_cost


def _distribution(values: list[float | None]) -> EvaluationDistribution:
    known = sorted(value for value in values if value is not None)
    return EvaluationDistribution(
        count=len(known),
        total=sum(known) if known else None,
        median=median(known) if known else None,
        p90=known[math.ceil(len(known) * 0.9) - 1] if known else None,
    )


def _estimate(attempt: EvaluationAttempt, plan: EvaluationPlan) -> float | None:
    rates, usage = plan.rate_card, attempt.usage
    if rates is None or not usage.complete:
        return None
    model = rates.model.lower()
    table = PricingTable(
        prices={
            model: ModelPricing(
                model_key=model,
                input_cost_per_token=rates.input_per_million / 1e6,
                cache_read_cost_per_token=rates.cached_input_per_million / 1e6,
                output_cost_per_token=rates.output_per_million / 1e6,
            )
        },
        source="evaluation_explicit_quote",
        fetched_at_unix=0,
    )
    return calculate_cost(
        {
            "input": usage.input_tokens - usage.cached_input_tokens,
            "cache_read": usage.cached_input_tokens,
            "output": usage.output_tokens,
        },
        rates.model,
        table,
        aliases={},
    ).total_cost_usd


def _variant(
    items: list[EvaluationAttempt], planned: int, plan: EvaluationPlan
) -> EvaluationVariant:
    accepted = sum(item.accepted is True for item in items)
    failed = sum(item.accepted is False for item in items)
    unknown = planned - accepted - failed
    costs = [value for item in items if (value := _estimate(item, plan)) is not None]
    tokens = [item.usage.total_tokens for item in items if item.usage.total_tokens is not None]
    total_cost = sum(costs) if len(costs) == planned else None
    return EvaluationVariant(
        planned=planned,
        recorded=len(items),
        accepted=accepted,
        failed=failed,
        unknown=unknown,
        statuses=dict(Counter(item.status for item in items)),
        agent_seconds=_distribution([item.elapsed_seconds for item in items]),
        check_seconds=_distribution([item.check_seconds for item in items]),
        total_seconds=_distribution([item.total_elapsed_seconds for item in items]),
        usage_known=len(tokens),
        known_tokens=sum(tokens) if tokens else None,
        total_tokens=sum(tokens) if len(tokens) == planned else None,
        priced=len(costs),
        known_cost_usd=sum(costs) if costs else None,
        total_cost_usd=total_cost,
        cost_per_accepted_usd=total_cost / accepted
        if total_cost is not None and accepted and not unknown
        else None,
    )


def _pairs(items: list[EvaluationAttempt], planned: int) -> EvaluationPairs:
    grouped: dict[tuple[str, int], dict[str, bool | None]] = {}
    for item in items:
        grouped.setdefault((item.scenario_id, item.repetition), {})[item.variant] = item.accepted
    counts: Counter[tuple[bool, bool]] = Counter()
    for pair in grouped.values():
        baseline, guided = pair.get("baseline"), pair.get("guided")
        if baseline is not None and guided is not None:
            counts[(baseline, guided)] += 1
    complete = sum(counts.values())
    return EvaluationPairs(
        planned=planned,
        complete=complete,
        unknown=planned - complete,
        both_accepted=counts[(True, True)],
        baseline_only=counts[(True, False)],
        guided_only=counts[(False, True)],
        neither_accepted=counts[(False, False)],
    )


def _public_label(value: str | None) -> str | None:
    # Omit an entire field when it contains a local path, including paths with spaces.
    if value and re.search(r"(^|[\s\"'=(:])(?:/[^/\s]|[A-Za-z]:[\\/]|~[/\\]|file://|\\\\)", value):
        return "Local path withheld (SHA256 " + content_hash(value) + ")"
    return value


def _setup(receipts, plan) -> EvaluationSetup:
    receipts = [item for item in receipts if item.invoked]
    tokens = [item.usage.total_tokens for item in receipts if item.usage.total_tokens is not None]
    costs = [
        _estimate(item, plan)
        for item in receipts
        if plan.rate_card and item.requested_model == plan.rate_card.model
    ]
    known_costs = [item for item in costs if item is not None]
    return EvaluationSetup(
        planned=len(receipts),
        usage_known=len(tokens),
        known_tokens=sum(tokens) if tokens else None,
        total_tokens=sum(tokens) if receipts and len(tokens) == len(receipts) else None,
        priced=len(known_costs),
        known_cost_usd=sum(known_costs) if known_costs else None,
        total_cost_usd=sum(known_costs) if receipts and len(known_costs) == len(receipts) else None,
        statuses=dict(Counter(item.status for item in receipts)),
        seconds=_distribution([item.elapsed_seconds for item in receipts]),
    )


def build_report(store: EvaluationStore) -> EvaluationReport:
    plan, items = store.read_plan(), store.read_attempts()
    preflight = store.read_preflights()
    keys = ("baseline",) if plan.design == "source" else ("baseline", "guided")
    cases = []
    for case in plan.scenarios:
        selected = [item for item in items if item.scenario_id == case.id]
        cases.append(
            EvaluationCaseReport(
                **{
                    **case.model_dump(),
                    "title": _public_label(case.title),
                    "value_question": _public_label(case.value_question),
                },
                variants={
                    key: _variant(
                        [item for item in selected if item.variant == key], plan.repeats, plan
                    )
                    for key in keys
                },
                pairs=_pairs(selected, 0 if plan.design == "source" else plan.repeats),
            )
        )
    planned_per_variant = len(cases) * plan.repeats
    planned_pairs = 0 if plan.design == "source" else planned_per_variant
    return EvaluationReport(
        native_authentication=plan.agent.configuration.get('authentication', 'current') if plan.agent.kind == 'codex' else None,
        api_base_url_hash=content_hash(plan.agent.configuration['api_base_url']) if plan.agent.configuration.get('api_base_url') else None,
        preflight=[record.model_dump(mode='json') for record in preflight],
        preflight_setup_seconds=sum(record.elapsed_seconds for record in preflight if record.phase == 'initial') if preflight else None,
        reflect_version=plan.runner_version,
        method=plan.method,
        lifecycle={
            key: EvaluationLifecycleCoverage(
                planned=planned_per_variant,
                recorded=len(selected := [item for item in items if item.variant == key]),
                delivery=dict(Counter(item.delivery for item in selected)),
                completion_recorded=sum(item.completion_recorded for item in selected),
            )
            for key in keys
        },
        setup=_setup(plan.acquisition, plan),
        setup_phases={
            kind: _setup([item for item in plan.acquisition if item.kind == kind], plan)
            for kind in ("source", "discovery")
        },
        treatment=EvaluationTreatmentSummary(
            **plan.treatment.model_dump(
                include={
                    "skill_id",
                    "version_id",
                    "candidate_id",
                    "revision_hash",
                    "content_hash",
                    "discovery_receipt_id",
                }
            ),
            snapshot_hash=plan.treatment.snapshot_hash,
            source_session_ids=sorted(
                {value for receipt in plan.acquisition for value in receipt.session_ids}
            ),
        )
        if plan.treatment
        else None,
        scope=(
            "Baseline assignments configure no additional Reflect guidance. Guided assignments configure the frozen reviewed skill and real Reflect MCP. Observed delivery and completion are reported separately from independent acceptance; other provider context is unverified."
            if plan.method == "skill_mcp"
            else "Baseline receives no additional scenario guidance from this runner; other provider context is unverified."
        ),
        mode=plan.mode,
        design=plan.design,
        plan_hash=plan.plan_hash,
        requested_model=_public_label(plan.agent.requested_model),
        agent_kind=plan.agent.kind,
        repeats=plan.repeats,
        seed=plan.seed,
        timeout_seconds=plan.timeout_seconds,
        planned_attempts=planned_per_variant * len(keys),
        recorded_attempts=len(items),
        rate_card_hash=content_hash(plan.rate_card.model_dump()) if plan.rate_card else None,
        rate_card=plan.rate_card.model_dump(
            include={"input_per_million", "cached_input_per_million", "output_per_million"}
        )
        if plan.rate_card
        else None,
        variants={
            key: _variant(
                [item for item in items if item.variant == key], planned_per_variant, plan
            )
            for key in keys
        },
        pairs=_pairs(items, planned_pairs),
        cases=cases,
        case_mean_acceptance={
            key: None
            if any(case.variants[key].unknown for case in cases)
            else sum(case.variants[key].accepted / case.variants[key].planned for case in cases)
            / len(cases)
            for key in keys
        },
    )


def _number(value: float | int | None, prefix: str = "") -> str:
    if value is None:
        return "unavailable"
    return f"{prefix}{value:,.6g}"


def _rows(report: EvaluationReport) -> list[list[str]]:
    rows = []
    for label, variants in [
        ("All selected cases", report.variants),
        *[(case.title, case.variants) for case in report.cases],
    ]:
        for key, value in variants.items():
            rows.append(
                [
                    label,
                    key,
                    f"{value.accepted}/{value.planned}",
                    str(value.failed),
                    str(value.unknown),
                    f"{_number(value.agent_seconds.median)} ({value.agent_seconds.count}/{value.planned})",
                    f"{value.usage_known}/{value.planned}",
                    _number(value.total_tokens),
                    f"{value.priced}/{value.planned}",
                    _number(value.total_cost_usd, "$"),
                    _number(value.cost_per_accepted_usd, "$"),
                ]
            )
    return rows


_HEADERS = [
    "Case",
    "Variant",
    "Accepted / planned",
    "Failed",
    "Unknown",
    "Agent median seconds (coverage)",
    "Usage coverage",
    "Total tokens",
    "Price coverage",
    "Total estimate",
    "Estimate / accepted",
]


def _notes(report: EvaluationReport) -> list[str]:
    notes = [
        "DEMO / SIMULATION: identical reference repairs in both variants; no paid agent calls or evidence of guidance benefit."
        if report.mode == "demo"
        else "SOURCE ACQUISITION: discovery inputs only; no paired value comparison."
        if report.design == "source"
        else "LIVE AGENT EVALUATION: measured results on the selected cases.",
        report.scope,
        report.interpretation,
        report.price_basis,
        "Failure costs are included. Missing usage/prices remain unavailable. Durations are observed wall time, not active engineering time.",
        f"Recorded attempts: {report.recorded_attempts}/{report.planned_attempts}. Complete pairs: {report.pairs.complete}/{report.pairs.planned}; unknown pairs: {report.pairs.unknown}.",
        f"Paired acceptance: both {report.pairs.both_accepted}; baseline only {report.pairs.baseline_only}; guided only {report.pairs.guided_only}; neither {report.pairs.neither_accepted}.",
        "Case-weighted acceptance: "
        + "; ".join(
            f"{key} {_number(value)}" for key, value in report.case_mean_acceptance.items()
        ),
        f"Runner Reflect {report.reflect_version}; artifact schema {report.schema_version}; runner {report.agent_kind}; requested model {report.requested_model or 'unavailable'} (provider identity unverified); seed {report.seed}; repeats {report.repeats}; timeout {report.timeout_seconds:g}s.",
        f"Plan SHA256: {report.plan_hash}. Rate card SHA256: {report.rate_card_hash or 'unavailable'}.",
    ]
    if report.native_authentication:
        notes.append(f"Configured native authentication: {report.native_authentication}; API endpoint SHA256 {report.api_base_url_hash or 'unrecorded'}. Configuration is not a server authentication or provider-identity check.")
    for record in report.preflight:
        notes.append(f"Comparison availability {record['phase']}: {record['status']}; declared purpose {record['purpose']}; inspection {_number(record['elapsed_seconds'])}s. Availability does not establish applicability, actual selection or delivery.")
        for item in record['checks']:
            check = item['availability']
            notes.append(f"{item['scenario_id']} / {item['intervention_kind']}: {check['status']} ({check['reason']}).")
    notes.append(f"Preflight setup inspection: {_number(report.preflight_setup_seconds)}s, additional to task totals. Guided rechecks are included in task totals. These phase timings exclude receipt/report persistence; whole-cycle evaluation must retain that overhead too.")
    for key, value in report.variants.items():
        for label, distribution in (
            ("agent", value.agent_seconds),
            ("acceptance check", value.check_seconds),
            ("total", value.total_seconds),
        ):
            notes.append(
                f"{key} {label} seconds: median {_number(distribution.median)}, p90 {_number(distribution.p90)}, observed sum {_number(distribution.total)}; coverage {distribution.count}/{value.planned}."
            )
        notes.append(
            f"{key} recorded states: {dict(value.statuses)}. Known partial token sum {_number(value.known_tokens)}; known partial estimate {_number(value.known_cost_usd, '$')} (coverage {value.priced}/{value.planned})."
        )
    for key, coverage in report.lifecycle.items():
        notes.append(
            f"{key} Reflect MCP guidance delivery states: {coverage.delivery}; observed trial coverage {coverage.recorded}/{coverage.planned}; MCP completion recorded {coverage.completion_recorded}/{coverage.planned}. Delivery and completion claims do not establish adherence or correctness."
        )
    if report.treatment:
        notes.append(
            f"Reviewed skill {report.treatment.skill_id}; version {report.treatment.version_id}; content SHA256 {report.treatment.content_hash}; discovery receipt {report.treatment.discovery_receipt_id or 'unavailable'}."
        )
    notes.append(
        f"Source/discovery setup (separate from ongoing task costs): {report.setup.planned} invocations; usage coverage {report.setup.usage_known}/{report.setup.planned}; total tokens {_number(report.setup.total_tokens)}; estimate {_number(report.setup.total_cost_usd, '$')}; known partial estimate {_number(report.setup.known_cost_usd, '$')}. MCP overhead is included in each native task's duration and usage, never added twice."
    )
    if report.rate_card:
        notes.append(
            "Quoted USD / million tokens: "
            + "; ".join(f"{key}={value:g}" for key, value in report.rate_card.items())
        )
    return notes


def render_report(report: EvaluationReport, format: Literal["json", "markdown", "html"]) -> str:
    if format == "json":
        return report.model_dump_json(indent=2)
    notes, rows = _notes(report), _rows(report)
    if format == "markdown":

        def cell(value):
            return value.replace("|", "\\|").replace("\n", " ").replace("\r", " ")

        table = [
            " | ".join(cell(value) for value in row)
            for row in [_HEADERS, ["---"] * len(_HEADERS), *rows]
        ]
        cases = [
            f"- {case.id} — {case.title}: {case.value_question}. Paired: both {case.pairs.both_accepted}; baseline only {case.pairs.baseline_only}; guided only {case.pairs.guided_only}; neither {case.pairs.neither_accepted}; unknown {case.pairs.unknown}/{case.pairs.planned}. (scenario SHA256 {case.scenario_hash}; input {case.input_hash}; guidance {case.guidance_hash})"
            for case in report.cases
        ]
        return (
            "# Reflect engineering evaluation\n\n"
            + "\n\n".join(notes)
            + "\n\n"
            + "\n".join(table)
            + "\n\n"
            + "\n".join(cases)
            + "\n"
        )
    if format != "html":
        raise ValueError("Choose json, markdown or html")
    paragraphs = "".join(f"<p>{escape(note)}</p>" for note in notes[:2])
    methodology = "".join(f"<p>{escape(note)}</p>" for note in notes[2:])
    head = "".join(f'<th scope="col">{escape(value)}</th>' for value in _HEADERS)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>" for row in rows
    )
    cases = "".join(
        f"<article><h3>{escape(case.title)}</h3><p>{case.id} · {escape(case.value_question)}</p><p>Paired: both {case.pairs.both_accepted}; baseline only {case.pairs.baseline_only}; guided only {case.pairs.guided_only}; neither {case.pairs.neither_accepted}; unknown {case.pairs.unknown}/{case.pairs.planned}.</p><details><summary>Case version hashes</summary><p>Scenario {case.scenario_hash}</p><p>Input {case.input_hash}</p><p>Guidance {case.guidance_hash}</p></details></article>"
        for case in report.cases
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reflect engineering evaluation</title><style>
:root{{color-scheme:dark}}*{{box-sizing:border-box}}body{{margin:0;background:#050505;color:#f5f2ea;font:16px/1.6 system-ui,sans-serif}}
main{{max-width:1440px;margin:auto;padding:clamp(20px,4vw,64px)}}h1{{font-size:clamp(30px,4vw,48px);line-height:1.15;margin:8px 0 28px}}h2{{margin-top:36px}}p{{max-width:95ch;color:#d7d1c6;overflow-wrap:anywhere}}
.eyebrow{{color:#f28a1a;font-size:13px;letter-spacing:.12em;text-transform:uppercase}}.notice{{border-left:3px solid #f28a1a;padding:4px 20px;background:#11110f}}
.table{{overflow:auto;border:1px solid #30302b;border-radius:8px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:14px 16px;text-align:left;border-bottom:1px solid #30302b;white-space:nowrap}}th{{background:#191917}}td:first-child{{white-space:normal;min-width:180px}}tr:nth-child(even){{background:#10100e}}article{{border-top:1px solid #30302b;padding:12px 0}}summary{{cursor:pointer;color:#f28a1a}}details p{{font:12px/1.8 ui-monospace,monospace}}a{{color:#f28a1a}}
</style></head><body><main><div class="eyebrow">Reflect · Engineering evaluation</div><h1>Does guidance help your work?</h1>
<div class="notice">{paragraphs}</div><p><strong>{report.recorded_attempts}/{report.planned_attempts} attempts recorded · {report.pairs.complete}/{report.pairs.planned} complete pairs</strong></p><h2>Acceptance and resources</h2><p>Accepted / planned includes every assigned attempt. Unknown includes unstarted and unfinished attempts. Coverage is known / planned. Complete totals require full coverage; estimates include failures.</p>
<div class="table" role="region" aria-label="Evaluation results" tabindex="0"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>
<details><summary>Method, paired outcomes and resource details</summary>{methodology}</details><h2>Selected value questions</h2>{cases}<p>Compare the paired outcomes first, then resource coverage. Use the local evidence artifact for private audit and repeat with representative team tasks before changing a workflow.</p></main></body></html>"""
