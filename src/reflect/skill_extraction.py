from __future__ import annotations

import json
import posixpath
import re
import shlex
import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from reflect.models import TelemetryStats

_ACTIONABLE_RECOVERY_EVENTS = {"PreToolUse", "BeforeShellExecution", "BeforeMCPExecution"}
_SKILL_SESSION_LIMIT = 12
_SKILL_DEEP_CONTEXT_LIMIT = 4
_SKILL_PROMPT_SNIPPET_LIMIT = 3
_SKILL_SHELL_COMMAND_LIMIT = 5
_SKILL_RECOVERY_LIMIT = 3
_SKILL_TOOL_FLOW_LIMIT = 20
_SKILL_CONVERSATION_CONTEXT_LIMIT = 8
_SKILL_SPAN_CONTEXT_LIMIT = 10
_SKILL_PATTERN_LIMIT = 8
_SKILL_GRAPH_PATTERN_LIMIT = 10
_DISCOVERY_SESSION_SCAN_LIMIT = 500
_DISCOVERY_LEAD_LIMIT = 8
_DISCOVERY_PROMPT_BYTE_LIMIT = 16_000
_DISCOVERY_INSPECTION_WINDOW = 8
_DISCOVERY_INVOCATION_LIMIT = 8
_DISCOVERY_INVOCATION_TEXT_LIMIT = 512
_DISCOVERY_PROMPT_CONTEXT_LIMIT = 2048
_DISCOVERY_CONTROL_TOOLS = frozenset({
    'exec', 'wait', 'write_stdin', 'yield_control', 'sleep', 'get_state',
    'request_user_input', 'send_message', 'spawn_agent', 'interrupt_agent', 'list_agents',
})
_READ_TOOL = re.compile(r'^(?:[a-z][a-z0-9]*_)?(?:read|view|search|find|grep|list|get|open|inspect|describe|show|fetch|lookup)(?:_|$)')


def _strip_json_fences(text: str) -> str:
    """Remove markdown code fences wrapping JSON output, if present."""
    stripped = text.strip()
    match = re.search(r"```(?:json)?\s*\n(.*?)\n```", stripped, re.DOTALL)
    if match:
        return match.group(1).strip()
    return stripped


def _load_extracted_skills(text: str) -> list[dict]:
    """Parse extracted skill JSON, tolerating trailing non-JSON text."""
    cleaned = _strip_json_fences(text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as original_exc:
        decoder = json.JSONDecoder()
        for index, char in enumerate(cleaned):
            if char not in "[{":
                continue
            try:
                parsed, _end = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                return parsed
        raise original_exc
    if not isinstance(parsed, list):
        raise json.JSONDecodeError("Expected JSON array", cleaned, 0)
    return parsed


def _decode_skill_authoring_output(
    stdout: str, *, output_format: str, expected_model_label: str | None = None
) -> tuple[list[dict], dict[str, str | int]]:
    if output_format == 'cursor_jsonl':
        from reflect.cursor_output import decode_cursor_output

        decoded = decode_cursor_output(stdout)
        if not decoded.completed or not decoded.message.strip():
            raise ValueError('Cursor authoring output requires a complete native session and final assistant message')
        if expected_model_label is not None and decoded.reported_model_label != expected_model_label:
            raise ValueError('Cursor reported a different or unavailable model label')
        usage = {'status': 'unverified' if decoded.reported_usage is not None else 'not_reported',
                 'provenance': 'cursor_jsonl'}
        return _load_extracted_skills(decoded.message), usage
    if expected_model_label is not None:
        raise ValueError('Native model-label confirmation is only supported for Cursor streams')
    if output_format != 'codex_jsonl':
        return _load_extracted_skills(stdout), {'status': 'unsupported'}

    from reflect.agent_output import decode_codex_output, native_usage_counters

    decoded = decode_codex_output(stdout)
    if decoded.truncated:
        raise ValueError('Codex authoring output contains a truncated native event')
    if decoded.failed:
        raise ValueError('Codex authoring turn failed')
    if not decoded.native:
        return _load_extracted_skills(stdout), {'status': 'not_reported'}
    if not decoded.completed or not decoded.message.strip():
        raise ValueError('Codex authoring output is missing a completed turn or final agent message')
    assistant_message = decoded.message
    values, _ = native_usage_counters(decoded)
    counters = {key:value for key,value in values.items() if value is not None}
    usage = {'status': 'reported' if counters else 'not_reported', 'provenance': 'codex_jsonl', **counters}
    return _load_extracted_skills(assistant_message), usage


def _validate_skill_draft_evidence(
    conn: sqlite3.Connection,
    skill: dict,
    *,
    session_ids: list[str],
    evidence_bundle: dict | None,
) -> tuple[dict, dict | None]:
    """Validate citations against the bounded packet before any staging writes.

    Only explicit canonical procedure examples supply checked support. Session
    citations describe context and cannot promote session quality or agent claims
    into observed checks. Manual calls without a packet remain unverified.
    """
    raw = skill.get("evidence") or {}
    if not isinstance(raw, dict):
        raise ValueError("Skill evidence must be an object")
    summary = {
        "status": "unverified_draft",
        "session_ids": [],
        "execution_ids": [],
        "checked_execution_count": 0,
        "denominator_execution_count": 0,
        "denominator": "candidate-cited executions; observed checks are separate from outcomes",
        "why_it_improves": str(raw.get("why_it_improves") or ""),
    }
    if evidence_bundle is None:
        return summary, None

    def ids(key: str) -> list[str]:
        values = raw.get(key) or []
        if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
            raise ValueError(f"evidence.{key} must be a list of nonempty IDs")
        if len(values) > 300:
            raise ValueError(f"evidence.{key} exceeds the bounded extraction limit")
        return sorted(set(values))

    cited_sessions, cited_executions = ids("session_ids"), ids("execution_ids")
    pattern_ids = ids("pattern_ids")
    patterns = [pattern for values in (evidence_bundle.get("summary") or {}).values()
                if isinstance(values, list) for pattern in values if isinstance(pattern, dict)]
    graph = evidence_bundle.get("graph_evidence") or {}
    patterns.extend(graph.get("recurring_patterns", []))
    patterns.extend(graph.get("links", []))
    if not set(pattern_ids).issubset({str(item.get("id")) for item in patterns}):
        raise ValueError("Skill cites invented pattern IDs")
    if not cited_sessions or not set(cited_sessions).issubset(session_ids):
        raise ValueError("Skill must cite candidate-specific sessions within the extraction scope")
    summary["session_ids"] = cited_sessions
    lead_id = raw.get("lead_id")
    if lead_id:
        lead = next((item for item in evidence_bundle.get("actionable_leads", []) if item["id"] == lead_id), None)
        if (not lead or cited_sessions != [lead["session_id"]] or cited_executions or raw.get("procedure_signature")
                or ids("invocation_ids") != sorted(item["id"] for item in lead["invocations"])
                or not set(pattern_ids).issubset(lead.get("pattern_ids", []))
                or any(key in raw for key in ("repo_id", "workspace_id", "task_archetype_id"))):
            raise ValueError("Skill must cite its exact actionable lead and associated session and graph evidence")
        current_leads = _discovery_session_leads(conn, lead["session_id"], lead["repo_id"], lead["workspace_id"])
        if not any(all(item.get(key) == lead.get(key) for key in ("id", "kind", "verification", "resource_kind", "invocations"))
                   for item in current_leads):
            raise ValueError("Actionable evidence changed while drafting; rerun discovery before staging")
        summary.update({"discovery_lead_id": lead_id, "repo_id": lead["repo_id"],
                        "workspace_id": lead["workspace_id"], "pattern_ids": pattern_ids,
                        "match_explanation": {
                            "post_edit_check": "A captured edit was followed by a check invocation in the same session.",
                            "repeated_failed_input": "The same input failed on consecutive calls in the same session.",
                            "changed_input_recovery": "A changed input returned a successful tool result after a failed call.",
                            "resource_inspection": "Two different read-only operations inspected the same captured resource.",
                        }[lead["kind"]],
                        **({"invocation_check_result": lead["verification"]} if lead["kind"] == "post_edit_check" else {}),
                        "invocations": [
                            {key: item[key] for key in ("id", "step_id", "session_id", "tool", "status")}
                            for item in lead["invocations"]]})
        return summary, None

    if ids("invocation_ids"):
        raise ValueError("Skill must select an actionable lead before citing invocation IDs")

    procedure_bundle = evidence_bundle if "procedures" in evidence_bundle else evidence_bundle.get("procedure_evidence")
    explicit_fallback = (evidence_bundle.get("selection_policy") or {}).get("scope_mode") == "explicit"
    if procedure_bundle is None or (explicit_fallback and not raw.get("procedure_signature")):
        packet_sessions = {str(item.get("id")) for item in evidence_bundle.get("sessions", []) if isinstance(item, dict)}
        if (not set(cited_sessions).issubset(packet_sessions) or cited_executions or raw.get("procedure_signature")
                or any(key in raw for key in ("repo_id", "workspace_id", "task_archetype_id"))):
            raise ValueError("Session-only packet cannot support execution or procedure claims")
        return summary, None

    valid_sessions = {str(row[0]) for row in conn.execute(
        f"SELECT id FROM sessions WHERE id IN ({','.join('?' for _ in cited_sessions)})",
        cited_sessions,
    )}
    if valid_sessions != set(cited_sessions):
        raise ValueError("Skill cites nonexistent sessions")

    signature = str(raw.get("procedure_signature") or "")
    matches = [group for group in procedure_bundle.get("procedures", [])
               if group.get("signature") == signature and all(
                   key not in raw or raw[key] == group.get(key)
                   for key in ("repo_id", "workspace_id", "task_archetype_id"))]
    if len(matches) != 1:
        raise ValueError("Skill procedure reference is missing, invented, or ambiguous within the evidence scope")
    procedure = matches[0]
    if not procedure.get("candidate_ready"):
        raise ValueError("Procedure does not have enough independent observed checks for automatic drafting")
    if "pattern_ids" in procedure and not set(pattern_ids).issubset(procedure["pattern_ids"]):
        raise ValueError("Skill cites graph evidence outside its selected procedure")
    examples = {str(item["execution_unit_id"]): item
                for key in ("supporting_examples", "counterexamples") for item in procedure.get(key, [])}
    if not cited_executions or not set(cited_executions).issubset(procedure.get("execution_ids", [])) or not set(cited_executions).issubset(examples):
        raise ValueError("Skill must cite execution IDs from the procedure's bounded explicit examples")
    selected_examples = [examples[uid] for uid in cited_executions]
    if {item["session_id"] for item in selected_examples} != set(cited_sessions):
        raise ValueError("Cited sessions must match the cited execution examples exactly")
    from reflect.execution_assessment import attrs_dict
    from reflect.improvements.measurement_validity import EXECUTION_EVIDENCE_CURRENT_SQL
    from reflect.improvements.procedures import (
        SIGNAL_LIMIT,
        ProcedureEvidenceRepository,
        assessment_fingerprint,
        independent_session,
    )
    from reflect.improvements.workflow_roles import WorkflowEvidenceRepository

    rows = conn.execute(
        f"""SELECT eu.id,eu.session_id,eu.repo_id,eu.workspace_id,eu.boundary_json,
                   eu.eligible,eua.task_archetype_id,eua.mixed,eua.rule_score,
                   ({EXECUTION_EVIDENCE_CURRENT_SQL}) AS evidence_current
            FROM execution_units eu
            LEFT JOIN execution_unit_archetypes eua ON eua.execution_unit_id=eu.id
            WHERE eu.id IN ({','.join('?' for _ in cited_executions)})""",
        cited_executions,
    ).fetchall()
    if len(rows) != len(cited_executions) or any(
        str(row[1]) != str(examples[str(row[0])]["session_id"])
        or row[2] != procedure.get("repo_id") or row[3] != procedure.get("workspace_id")
        for row in rows
    ):
        raise ValueError("Cited executions are missing or outside the procedure scope")
    changed = any(
        not row[9] or not row[5] or row[6] != procedure.get("task_archetype_id") or row[7] or float(row[8] or 0) < .65
        or examples[str(row[0])].get("assessment_fingerprint") != assessment_fingerprint(
            attrs_dict(attrs_dict(row[4]).get("assessment")))
        for row in rows
    )
    signals = WorkflowEvidenceRepository(conn).signals_for_execution_units(
        cited_executions, limit_per_execution=SIGNAL_LIMIT + 1,
    )
    current_signatures = ProcedureEvidenceRepository(conn).signatures(cited_executions, signals)
    if changed or any(current_signatures.get(uid) != signature for uid in cited_executions):
        raise ValueError("Procedure evidence changed while drafting; rerun discovery before staging")
    checked = [item for item in selected_examples if item.get("verification") == "passed" and not item.get("signals_truncated")]
    checked_roots = {independent_session(conn, item["session_id"]) for item in checked} - {None}
    if len(checked_roots) < 3:
        raise ValueError("A reusable procedure draft needs cited observed checks from at least three independent sessions")
    summary.update({
        "status": "observed_checks",
        "procedure_signature": signature,
        "execution_ids": cited_executions,
        "checked_execution_count": len(checked),
        "denominator_execution_count": len(cited_executions),
        "examples": selected_examples,
        "match_explanation": str(procedure.get("match_explanation") or ""),
        "pattern_ids": pattern_ids,
    })
    return summary, procedure


def _compress_tool_sequence(tools: list[str]) -> list[str]:
    """Collapse consecutive identical tool calls into Tool×N notation."""
    if not tools:
        return []
    result: list[str] = []
    cur, count = tools[0], 1
    for tool in tools[1:]:
        if tool == cur:
            count += 1
        else:
            result.append(f"{cur}×{count}" if count > 1 else cur)
            cur, count = tool, 1
    result.append(f"{cur}×{count}" if count > 1 else cur)
    return result


def _extract_recovery_chains(spans: list[dict]) -> list[str]:
    """Return failed-tool→next-actionable-tool pairs as error-recovery signals."""
    chains: list[str] = []
    ordered = sorted(
        spans,
        key=lambda span: (0, span["t"]) if span.get("t") is not None else (1, 0),
    )
    for index, span in enumerate(ordered):
        if span.get("ok", True):
            continue
        failed = span.get("tool")
        if not failed:
            continue
        for next_span in ordered[index + 1:]:
            if next_span.get("event") not in _ACTIONABLE_RECOVERY_EVENTS:
                continue
            recovered = next_span.get("tool")
            if recovered:
                chains.append(f"{failed}✗→{recovered}")
            break
    return chains


def _normalize_preview(value: object, *, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit] if text else ""


def _primary_model(models: Counter | None) -> str:
    if not models:
        return "unknown"
    top = models.most_common(1)
    return top[0][0] if top else "unknown"


def _total_tokens(tokens: dict[str, int] | None) -> int:
    payload = tokens or {}
    return int(payload.get("input", 0) or 0) + int(payload.get("output", 0) or 0)


def _session_agent(stats: TelemetryStats, session_id: str) -> str:
    source_info = stats.session_source.get(session_id)
    if source_info and source_info[0]:
        return source_info[0]
    for agent_name, agent_stats in sorted(stats.agents.items()):
        if session_id in agent_stats.sessions_seen:
            return agent_name
    return ""


def _session_tool_flow(stats: TelemetryStats, session_id: str) -> list[str]:
    tool_seq = stats.session_tool_seq.get(session_id, [])
    if not tool_seq:
        return []
    sorted_seq = sorted(tool_seq, key=lambda item: item[0])
    return _compress_tool_sequence([tool for _, tool, _ in sorted_seq])[:_SKILL_TOOL_FLOW_LIMIT]


def _session_prompt_snippets(conversation: list[dict]) -> list[str]:
    snippets: list[str] = []
    for event in conversation:
        if event.get("type") != "prompt" or not event.get("preview"):
            continue
        snippet = _normalize_preview(event.get("preview"), limit=80)
        if snippet:
            snippets.append(snippet)
        if len(snippets) >= _SKILL_PROMPT_SNIPPET_LIMIT:
            break
    return snippets


def _conversation_context(conversation: list[dict]) -> list[dict]:
    selected: list[dict] = []
    for index, event in enumerate(conversation, start=1):
        event_type = str(event.get("type") or "")
        if event_type not in {"prompt", "tool_call", "response", "mcp_call"}:
            continue
        preview = _normalize_preview(event.get("preview"), limit=120)
        tool_name = str(event.get("tool_name") or "")
        if not preview and not tool_name:
            continue
        item: dict[str, object] = {
            "id": f"conversation-{index:02d}",
            "type": event_type,
        }
        if preview:
            item["preview"] = preview
        if tool_name:
            item["tool_name"] = tool_name
        model = str(event.get("model") or "")
        if model:
            item["model"] = model
        selected.append(item)
        if len(selected) >= _SKILL_CONVERSATION_CONTEXT_LIMIT:
            break
    return selected


def _span_context(spans: list[dict]) -> list[dict]:
    if not spans:
        return []
    ordered = sorted(
        spans,
        key=lambda span: (0, span["t"]) if span.get("t") is not None else (1, 0),
    )
    selected: list[dict] = []
    for index, span in enumerate(ordered, start=1):
        event = str(span.get("event") or "")
        tool = str(span.get("tool") or "")
        if not event or (not tool and event not in {"Stop", "SessionEnd", "SubagentStop"}):
            continue
        item: dict[str, object] = {
            "id": f"span-{index:02d}",
            "event": event,
            "ok": bool(span.get("ok", True)),
        }
        if tool:
            item["tool"] = tool
        duration = float(span.get("dur", 0.0) or 0.0)
        if duration > 0:
            item["duration_ms"] = round(duration, 1)
        timestamp = span.get("t")
        if timestamp is not None:
            item["timestamp_ns"] = int(timestamp)
        selected.append(item)
        if len(selected) >= _SKILL_SPAN_CONTEXT_LIMIT:
            break
    return selected


def _tool_failure_count(spans: list[dict]) -> int:
    return sum(1 for span in spans if not span.get("ok", True))


def _tool_use_count(spans: list[dict]) -> int:
    return sum(1 for span in spans if span.get("tool"))


def _loop_count(spans: list[dict]) -> int:
    tool_seq = [str(span.get("tool") or "") for span in spans if span.get("tool")]
    loops = 0
    for index in range(len(tool_seq) - 1):
        if tool_seq[index] == tool_seq[index + 1]:
            loops += 1
    return loops


def _session_improvement_targets(stats: TelemetryStats, session_id: str) -> list[dict]:
    spans = stats.session_span_details.get(session_id, [])
    tokens = stats.session_tokens.get(session_id, {})
    failures = _tool_failure_count(spans)
    tool_uses = _tool_use_count(spans)
    loops = _loop_count(spans)
    total_tokens = _total_tokens(tokens)
    recovered = int(stats.session_recovered_failures.get(session_id, 0) or 0)
    quality = float(stats.session_quality_scores.get(session_id, 0.0) or 0.0)
    completed = bool(stats.session_goal_completed.get(session_id, False))
    targets: list[dict] = []

    if failures:
        targets.append({
            "kind": "reliability",
            "why": (
                f"Repeated tool failures ({failures}) suggest a reusable workflow could "
                "front-load validation and reduce broken attempts."
            ),
        })
    if loops >= 2:
        targets.append({
            "kind": "exploration-churn",
            "why": (
                f"Back-to-back tool loops ({loops}) suggest a skill could narrow search scope "
                "and cut repeated exploration."
            ),
        })
    if recovered:
        targets.append({
            "kind": "recovery-playbook",
            "why": (
                f"Observed recovery chains ({recovered}) suggest a repeatable debug playbook could "
                "turn failures into faster recoveries."
            ),
        })
    if tool_uses and total_tokens and total_tokens / max(tool_uses, 1) >= 10_000:
        targets.append({
            "kind": "prompt-contract",
            "why": (
                "High token cost per action suggests a skill could enforce tighter goal/context/"
                "output contracts before tool use."
            ),
        })
    if not completed and quality < 70:
        targets.append({
            "kind": "completion-guardrails",
            "why": (
                "The session lacks a completion signal and scored weakly, suggesting a skill could "
                "make done-criteria and checkpoints explicit."
            ),
        })
    if completed and quality >= 80 and not failures and tool_uses:
        targets.append({
            "kind": "codify-effective-workflow",
            "why": (
                "This high-quality completed session looks like a strong workflow candidate worth "
                "codifying into a reusable skill."
            ),
        })
    return targets[:4]


def _session_signal_score(stats: TelemetryStats, session_id: str) -> float:
    spans = stats.session_span_details.get(session_id, [])
    failures = _tool_failure_count(spans)
    loops = _loop_count(spans)
    recovered = int(stats.session_recovered_failures.get(session_id, 0) or 0)
    quality = float(stats.session_quality_scores.get(session_id, 0.0) or 0.0)
    total_tokens = _total_tokens(stats.session_tokens.get(session_id, {}))
    completed = bool(stats.session_goal_completed.get(session_id, False))
    opportunities = len(_session_improvement_targets(stats, session_id))
    high_token_penalty = 8 if total_tokens >= 50_000 else 0
    quality_pressure = 10 if quality <= 50 else 6 if quality >= 85 else 0
    completion_pressure = 8 if not completed else 0
    event_weight = min(int(stats.session_events.get(session_id, 0) or 0), 200) / 20
    return (
        opportunities * 10
        + failures * 6
        + loops * 4
        + recovered * 5
        + high_token_penalty
        + quality_pressure
        + completion_pressure
        + event_weight
    )


def _aggregate_recurring_values(
    session_values: dict[str, list[str]],
    *,
    prefix: str,
    min_count: int = 2,
) -> list[dict]:
    by_value: dict[str, set[str]] = {}
    for session_id, values in session_values.items():
        seen: set[str] = set()
        for value in values:
            if not value or value in seen:
                continue
            by_value.setdefault(value, set()).add(session_id)
            seen.add(value)
    recurring = [
        {
            "id": f"{prefix}-{index:02d}",
            "value": value,
            "count": len(session_ids),
            "session_ids": sorted(session_ids),
        }
        for index, (value, session_ids) in enumerate(
            sorted(
                (
                    (value, session_ids)
                    for value, session_ids in by_value.items()
                    if len(session_ids) >= min_count
                ),
                key=lambda item: (-len(item[1]), item[0]),
            )[:_SKILL_PATTERN_LIMIT],
            start=1,
        )
    ]
    return recurring


def _build_skill_evidence_bundle(stats: TelemetryStats) -> dict:
    # Precompute per-session derived metrics once to avoid redundant span scans.
    per_session: dict[str, dict] = {}
    for session_id in stats.sessions_seen:
        spans = stats.session_span_details.get(session_id, [])
        failures = _tool_failure_count(spans)
        loops = _loop_count(spans)
        targets = _session_improvement_targets(stats, session_id)
        per_session[session_id] = {
            "spans": spans,
            "failures": failures,
            "loops": loops,
            "targets": targets,
        }

    def _score(session_id: str) -> float:
        session_metrics = per_session[session_id]
        recovered = int(stats.session_recovered_failures.get(session_id, 0) or 0)
        quality = float(stats.session_quality_scores.get(session_id, 0.0) or 0.0)
        total_tokens = _total_tokens(stats.session_tokens.get(session_id, {}))
        completed = bool(stats.session_goal_completed.get(session_id, False))
        opportunities = len(session_metrics["targets"])
        high_token_penalty = 8 if total_tokens >= 50_000 else 0
        quality_pressure = 10 if quality <= 50 else 6 if quality >= 85 else 0
        completion_pressure = 8 if not completed else 0
        event_weight = min(int(stats.session_events.get(session_id, 0) or 0), 200) / 20
        return (
            opportunities * 10
            + session_metrics["failures"] * 6
            + session_metrics["loops"] * 4
            + recovered * 5
            + high_token_penalty
            + quality_pressure
            + completion_pressure
            + event_weight
        )

    ranked_session_ids = sorted(
        stats.sessions_seen,
        key=lambda session_id: (
            -_score(session_id),
            -int(stats.session_events.get(session_id, 0) or 0),
            session_id,
        ),
    )[:_SKILL_SESSION_LIMIT]
    deep_context_ids = set(
        sorted(
            ranked_session_ids,
            key=lambda session_id: (
                -_score(session_id),
                float(stats.session_quality_scores.get(session_id, 0.0) or 0.0),
                session_id,
            ),
        )[:_SKILL_DEEP_CONTEXT_LIMIT]
    )

    sessions: list[dict] = []
    tool_flow_values: dict[str, list[str]] = {}
    shell_command_values: dict[str, list[str]] = {}
    recovery_values: dict[str, list[str]] = {}
    target_values: dict[str, list[str]] = {}

    for rank, session_id in enumerate(ranked_session_ids, start=1):
        session_metrics = per_session[session_id]
        spans = session_metrics["spans"]
        targets = session_metrics["targets"]
        conversation = stats.session_conversation.get(session_id, [])
        tokens = stats.session_tokens.get(session_id, {})
        tool_flow = _session_tool_flow(stats, session_id)
        shell_cmds = [
            command
            for command, _count in (stats.session_shell_commands.get(session_id) or Counter()).most_common(
                _SKILL_SHELL_COMMAND_LIMIT
            )
        ]
        prompts = _session_prompt_snippets(conversation)
        recoveries = _extract_recovery_chains(spans)[:_SKILL_RECOVERY_LIMIT]
        tool_flow_values[session_id] = [" → ".join(tool_flow)] if tool_flow else []
        shell_command_values[session_id] = shell_cmds
        recovery_values[session_id] = recoveries
        target_values[session_id] = [target["kind"] for target in targets]

        session_entry: dict[str, object] = {
            "id": session_id,
            "short_id": session_id[:8],
            "rank": rank,
            "signal_score": round(_score(session_id), 1),
            "refs": {
                "session": f"session://{session_id}",
                "telemetry": f"telemetry://{session_id}",
            },
            "agent": _session_agent(stats, session_id),
            "model": _primary_model(stats.session_models.get(session_id)),
            "event_count": int(stats.session_events.get(session_id, 0) or 0),
            "quality_score": round(float(stats.session_quality_scores.get(session_id, 0.0) or 0.0), 1),
            "goal_completed": bool(stats.session_goal_completed.get(session_id, False)),
            "recovered_failures": int(stats.session_recovered_failures.get(session_id, 0) or 0),
            "token_usage": {
                "input": int(tokens.get("input", 0) or 0),
                "output": int(tokens.get("output", 0) or 0),
                "total": _total_tokens(tokens),
            },
            "score_signals": {
                "tool_uses": _tool_use_count(spans),
                "tool_failures": session_metrics["failures"],
                "tool_loops": session_metrics["loops"],
            },
            "tool_flow": tool_flow,
            "shell_cmds": shell_cmds,
            "prompts": prompts,
            "error_recovery": recoveries,
            "improvement_targets": targets,
        }
        if session_id in deep_context_ids:
            session_entry["deep_context"] = {
                "conversation": _conversation_context(conversation),
                "spans": _span_context(spans),
            }
        sessions.append(session_entry)

    avg_quality = (
        sum(float(stats.session_quality_scores.get(session_id, 0.0) or 0.0) for session_id in ranked_session_ids)
        / len(ranked_session_ids)
        if ranked_session_ids
        else 0.0
    )

    return {
        "schema_version": 1,
        "selection_policy": {
            "session_limit": _SKILL_SESSION_LIMIT,
            "deep_context_limit": _SKILL_DEEP_CONTEXT_LIMIT,
            "prompt_snippet_limit": _SKILL_PROMPT_SNIPPET_LIMIT,
            "shell_command_limit": _SKILL_SHELL_COMMAND_LIMIT,
            "recovery_limit": _SKILL_RECOVERY_LIMIT,
        },
        "summary": {
            "total_sessions_seen": len(stats.sessions_seen),
            "included_sessions": len(ranked_session_ids),
            "deep_context_sessions": len(deep_context_ids),
            "average_quality_score": round(avg_quality, 1),
            "recurring_tool_flows": _aggregate_recurring_values(tool_flow_values, prefix="flow"),
            "recurring_shell_commands": _aggregate_recurring_values(shell_command_values, prefix="cmd"),
            "recurring_recovery_chains": _aggregate_recurring_values(recovery_values, prefix="recovery"),
            "recurring_improvement_targets": _aggregate_recurring_values(target_values, prefix="target"),
        },
        "sessions": sessions,
    }


def _graph_tables_exist(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        """
        SELECT COUNT(*)
        FROM sqlite_master
        WHERE type = 'table' AND name IN ('graph_nodes', 'graph_edges')
        """
    ).fetchone()
    return bool(row and int(row[0]) == 2)


def _build_graph_evidence(
    conn: sqlite3.Connection,
    *,
    session_ids: set[str] | None = None,
    minimum_support: int = 2,
) -> dict:
    """Build bounded SQL graph evidence for skills extraction prompts."""
    if not _graph_tables_exist(conn):
        return {
            "source": "sql-graph",
            "scoped_session_count": 0,
            "recurring_patterns": [],
            "skill_clusters": [],
            "subagent_clusters": [],
        }

    scoped = sorted({sid for sid in (session_ids or set()) if sid})
    scope_clause = ""
    scope_params = []
    if session_ids is not None:
        scope_clause = "AND ge.session_id IN (SELECT value FROM json_each(?))"
        scope_params = [json.dumps(scoped)]

    pattern_rows = conn.execute(
        f"""
        WITH edge_scope AS (
          SELECT
            ge.kind AS edge_kind,
            sn.kind AS source_kind,
            CASE
              WHEN sn.kind IN ('Session', 'ToolCall', 'Path', 'Folder') THEN sn.kind
              ELSE sn.label
            END AS source_pattern,
            tn.kind AS target_kind,
            CASE
              WHEN tn.kind IN ('Session', 'ToolCall', 'Path', 'Folder') THEN tn.kind
              ELSE tn.label
            END AS target_pattern,
            ge.session_id AS session_id
          FROM graph_edges ge
          JOIN graph_nodes sn ON sn.id = ge.source_node_id
          JOIN graph_nodes tn ON tn.id = ge.target_node_id
          WHERE ge.session_id IS NOT NULL
            AND ge.kind IN (
              'used_skill',
              'drove_tool_call',
              'used_tool',
              'spawned_subagent',
              'launched_by_tool_call',
              'suggests_outcome',
              'touched_folder',
              'touched_path'
            )
            {scope_clause}
        )
        SELECT
          edge_kind,
          source_kind,
          source_pattern,
          target_kind,
          target_pattern,
          COUNT(*) AS occurrences,
          COUNT(DISTINCT session_id) AS session_support,
          GROUP_CONCAT(DISTINCT session_id) AS session_ids_csv
        FROM edge_scope
        GROUP BY edge_kind, source_kind, source_pattern, target_kind, target_pattern
        HAVING COUNT(DISTINCT session_id) >= ?
        ORDER BY session_support DESC, occurrences DESC, source_pattern ASC, target_pattern ASC
        LIMIT ?
        """,
        [*scope_params, minimum_support, _SKILL_GRAPH_PATTERN_LIMIT],
    ).fetchall()

    skill_rows = conn.execute(
        f"""
        SELECT
          gn.label AS skill_name,
          COUNT(DISTINCT ge.session_id) AS session_support,
          COUNT(*) AS uses
        FROM graph_edges ge
        JOIN graph_nodes gn ON gn.id = ge.target_node_id
        WHERE ge.kind = 'used_skill'
          AND gn.kind = 'Skill'
          AND ge.session_id IS NOT NULL
          {scope_clause}
        GROUP BY gn.label
        HAVING COUNT(DISTINCT ge.session_id) >= 2
        ORDER BY session_support DESC, uses DESC, skill_name ASC
        LIMIT ?
        """,
        [*scope_params, _SKILL_PATTERN_LIMIT],
    ).fetchall()

    subagent_rows = conn.execute(
        f"""
        SELECT
          gn.label AS subagent_name,
          COUNT(DISTINCT ge.session_id) AS session_support,
          COUNT(*) AS events
        FROM graph_edges ge
        JOIN graph_nodes gn ON gn.id = ge.target_node_id
        WHERE ge.kind IN ('spawned_subagent', 'stopped_subagent')
          AND gn.kind = 'Subagent'
          AND ge.session_id IS NOT NULL
          {scope_clause}
        GROUP BY gn.label
        HAVING COUNT(DISTINCT ge.session_id) >= 2
        ORDER BY session_support DESC, events DESC, subagent_name ASC
        LIMIT ?
        """,
        [*scope_params, _SKILL_PATTERN_LIMIT],
    ).fetchall()

    recurring_patterns: list[dict] = []
    for index, row in enumerate(pattern_rows, start=1):
        sessions = sorted(
            {item for item in str(row[7] or "").split(",") if item}
        )
        recurring_patterns.append(
            {
                "id": f"graph-{index:02d}",
                "edge_kind": str(row[0] or ""),
                "source": {"kind": str(row[1] or ""), "label": str(row[2] or "")},
                "target": {"kind": str(row[3] or ""), "label": str(row[4] or "")},
                "count": int(row[5] or 0),
                "session_support": int(row[6] or 0),
                "session_ids": sessions,
            }
        )

    return {
        "source": "sql-graph",
        "scoped_session_count": len(scoped),
        "recurring_patterns": recurring_patterns,
        "skill_clusters": [
            {
                "name": str(row[0] or ""),
                "session_support": int(row[1] or 0),
                "uses": int(row[2] or 0),
            }
            for row in skill_rows
        ],
        "subagent_clusters": [
            {
                "name": str(row[0] or ""),
                "session_support": int(row[1] or 0),
                "events": int(row[2] or 0),
            }
            for row in subagent_rows
        ],
    }


def _skills_sql_tables_exist(conn: sqlite3.Connection) -> bool:
    required = {"sessions", "steps", "tool_invocations", "llm_calls"}
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('sessions','steps','tool_invocations','llm_calls')"
    ).fetchall()
    present = {str(row[0]) for row in rows}
    return required <= present


def _sql_scope_session_ids(conn: sqlite3.Connection, session_ids: set[str] | None) -> list[str]:
    if session_ids == set():
        return []
    if session_ids:
        scoped = sorted({sid for sid in session_ids if sid})
        rows = conn.execute(
            """
            SELECT s.id
            FROM sessions s
            WHERE s.id IN (SELECT value FROM json_each(?))
            ORDER BY COALESCE(s.started_at, s.created_at, ''), s.id
            """,
            (json.dumps(scoped),),
        ).fetchall()
        return [str(row[0]) for row in rows]

    rows = conn.execute(
        """
        SELECT id
        FROM sessions
        ORDER BY COALESCE(started_at, created_at, '') DESC, id DESC
        LIMIT ?
        """,
        (_SKILL_SESSION_LIMIT * 4,),
    ).fetchall()
    return [str(row[0]) for row in rows]


def _discovery_tool_name(tool: str) -> tuple[str, str]:
    parts = re.split(r'__|[./]', tool)
    name = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', parts[-1]).lower()
    return '__'.join(parts[:-1]), name


def _discovery_command(tool: dict, name: str) -> tuple[tuple[str, ...], list[str], str] | None:
    """Identify a single shell operation with comparable executable and actions."""
    from reflect.command_patterns import command_projection, shell_command, shell_command_parts
    from reflect.execution_assessment import attrs_dict

    attrs, preview = tool['raw_attrs_json'], tool['input_preview_redacted']
    pattern, is_shell = command_projection(name, attrs, preview)
    if not is_shell or not pattern or pattern.startswith('shell script'):
        return None
    tokens = pattern.split()
    if any(re.fullmatch(r'[;&|]+|\d*[<>]{1,2}(?:&(?:\d+|-))?', token) for token in tokens):
        return None
    if any(token in {'<script>', '<code>', '<executable>'} for token in tokens):
        return None
    raw = shell_command(name, attrs, preview)
    try:
        if shell_command_parts(raw, reject_groups=True) != [raw]:
            return None
        words = shlex.split(raw)
    except ValueError:
        return None
    shape = tuple(token for token in tokens if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', token))
    attributes = attrs_dict(attrs)
    args = attrs_dict(attributes.get('gen_ai.client.tool.input')) or attrs_dict(preview)
    directory = args.get('workdir') or args.get('cwd') or attributes.get('gen_ai.client.cwd') or ''
    workdir = posixpath.normpath(posixpath.join(tool['workspace_root'], str(directory)))
    return (shape, words, workdir) if shape and words else None


def _discovery_resource(tool: dict, namespace: str, name: str, command: tuple | None) -> tuple | None:
    """Require an explicit file or typed resource selector for a read-only operation."""
    from reflect.execution_assessment import attrs_dict
    from reflect.improvements.workflow_roles import WorkflowSignal, review_operation, workflow_role

    if not command and (not _READ_TOOL.match(name) or 'replace' in name.split('_') or workflow_role(
        WorkflowSignal(kind='tool', name=name), acted=False,
    ) in {'act', 'authorize'}):
        return None
    attrs = attrs_dict(tool['raw_attrs_json'])
    args = attrs_dict(attrs.get('gen_ai.client.tool.input')) or attrs_dict(tool['input_preview_redacted'])
    namespace = namespace or str(attrs.get('tool_namespace') or '')
    selectors = {re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', key).lower(): str(value)
                 for key, value in args.items() if isinstance(value, (str, int)) and not isinstance(value, bool)
                 and 0 < len(str(value)) <= 160}
    scope_fields = {'account', 'account_id', 'cluster', 'cluster_name', 'namespace', 'org', 'org_id', 'organization',
                    'organization_id', 'owner', 'project', 'project_id', 'repo', 'repo_id', 'repository', 'workspace_id'}
    scope = tuple(sorted((key, value) for key, value in selectors.items() if key in scope_fields))
    if command:
        shape, words, _ = command
        if PurePosixPath(words[0]).name != shape[0] or shape[0] not in {'rg', 'grep', 'cat', 'bat', 'head', 'tail', 'sed'}:
            return None
        if shape[0] in {'rg', 'grep'} and (len(words) < 3 or any(word.startswith('--pre') for word in words)):
            return None
        if shape[0] == 'sed' and (len(words) != 4 or words[1] != '-n' or not re.fullmatch(r'\d+(,\d+)?p', words[2])):
            return None
        path = words[-1] if len(words) > 1 else ''
    else:
        review = review_operation(tool['tool_name'], args)
        if review:
            return ('change', review[0])
        path = attrs.get('gen_ai.client.file_path') or args.get('file_path') or args.get('path') or args.get('file')
    if isinstance(path, str) and path and not path.startswith('-') and not any(ch in path for ch in '*?[]\n$'):
        # Shell directory operands are broad searches. Require a file-like target.
        if command and not PurePosixPath(path).suffix:
            return None
        if not command and namespace and namespace != 'functions':
            return ('file', namespace, scope, posixpath.normpath(path))
        cwd = args.get('workdir') or args.get('cwd') or attrs.get('gen_ai.client.cwd') or tool['workspace_root']
        if path.startswith('/') or isinstance(cwd, str) and cwd.startswith('/'):
            return ('file', posixpath.normpath(posixpath.join(str(cwd or ''), path)))
    if command or not namespace:
        return None
    for key, value in sorted(selectors.items()):
        if key in scope_fields or key in {'request_id', 'correlation_id', 'invocation_id', 'mcp_session_id'}:
            continue
        identifier = re.fullmatch(r'([a-z][a-z0-9_]*?)_(?:id_or_key|id|key|uid|number)', key)
        if identifier:
            return (identifier[1], namespace, scope, value)
    return None


def _discovery_session_leads(
    conn: sqlite3.Connection, session_id: str, repo_id: str | None, workspace_id: str | None,
) -> list[dict]:
    """Find concrete transitions with captured inputs and attributable results."""
    from reflect.execution_assessment import (
        attrs_dict,
        check_command,
        command_from_tool,
        edit_paths,
        explicit_exit,
    )
    from reflect.improvements.base import stable_fingerprint

    rows = conn.execute(
        """SELECT ti.id, ti.tool_name, ti.status, ti.input_hash,
                  ti.input_preview_redacted, ti.output_preview_redacted, ti.raw_attrs_json,
                  ti.error_message_redacted, ti.step_id, ti.source_call_id, ti.parent_call_id,
                  COALESCE(w.root_path,'') AS workspace_root
           FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
           JOIN sessions s ON s.id=ti.session_id
           LEFT JOIN workspaces w ON w.id=s.workspace_id
           WHERE ti.session_id=? AND s.repo_id IS ? AND s.workspace_id IS ?
           ORDER BY st.seq DESC, ti.source_call_id DESC, ti.wrapper_index DESC LIMIT 120""",
        (session_id, repo_id, workspace_id),
    ).fetchall()
    leads = []
    tool_fields = ('id', 'tool_name', 'status', 'input_hash', 'input_preview_redacted',
                   'output_preview_redacted', 'raw_attrs_json', 'error_message_redacted', 'step_id', 'source_call_id',
                   'parent_call_id', 'workspace_root')

    def ordered(before: dict, after: dict) -> bool:
        if before['parent_call_id'] and before['parent_call_id'] == after['parent_call_id']:
            # Only literal sequential awaits establish order inside one wrapper.
            pair = [attrs_dict(tool['raw_attrs_json']) for tool in (before, after)]
            return all('reflect.tool.wrapper_index' in attrs and not attrs.get('reflect.tool.parallel_batch') for attrs in pair)
        return True

    def append(before: dict, after: dict, kind: str, verification: str = 'unverified', resource: tuple | None = None) -> None:
        invocations = [{
            'id': item['id'], 'step_id': item['step_id'], 'source_call_id': item['source_call_id'],
            'session_id': session_id, 'tool': _normalize_preview(item['tool_name'], limit=80), 'status': item['status'],
            'input': _normalize_preview(item['input_preview_redacted'], limit=150),
            'result': _normalize_preview(item['error_message_redacted'] or item['output_preview_redacted'], limit=120),
        } for item in (before, after)]
        if all(item['input'] for item in invocations):
            identity = (resource,) if resource else tuple(item['input_hash'] or item['input_preview_redacted'] for item in (before, after))
            lead_id = stable_fingerprint('discovery', repo_id, workspace_id, kind, before['tool_name'], after['tool_name'], *identity)
            leads.append({'id': lead_id, 'kind': kind, 'session_id': session_id,
                          'repo_id': repo_id, 'workspace_id': workspace_id, 'verification': verification,
                          **({'resource_kind': resource[0]} if resource else {}), 'invocations': invocations})

    previous = None
    recent_reads = {}
    for position, row in enumerate(reversed(rows)):
        tool = dict(zip(tool_fields, row, strict=True))
        namespace, name = _discovery_tool_name(tool['tool_name'])
        if name in _DISCOVERY_CONTROL_TOOLS:
            previous = None
            continue
        command = _discovery_command(tool, name)
        resource = _discovery_resource(tool, namespace, name, command)
        if previous:
            before, before_command, before_resource = previous
            if ordered(before, tool):
                same_tool = before['tool_name'] == tool['tool_name']
                before_hash, after_hash = before['input_hash'], tool['input_hash']
                if before['status'] == 'ok' and edit_paths(before) and command and check_command(command_from_tool(tool)):
                    code = explicit_exit(tool)
                    append(before, tool, 'post_edit_check', 'unknown' if code is None else 'passed' if code == 0 else 'failed')
                elif same_tool and before['status'] == 'error' and before_hash and after_hash:
                    shell_pair = (before_command and command and before_command[0] == command[0]
                                  and before_command[2] == command[2])
                    if before_hash == after_hash and tool['status'] == 'error' and (shell_pair or _READ_TOOL.match(name)):
                        append(before, tool, 'repeated_failed_input')
                    elif before_hash != after_hash and tool['status'] == 'ok':
                        if shell_pair:
                            common_operands = (set(before_command[1][1:]) & set(command[1][1:])) - set(command[0])
                            related = explicit_exit(tool) == 0 and any(not word.startswith('-') for word in common_operands)
                        else:
                            related = resource is not None and before_resource == resource
                        if related:
                            append(before, tool, 'changed_input_recovery')
        if resource and tool['status'] == 'ok':
            operation = command[0] if command else tool['tool_name']
            prior = recent_reads.get(resource)
            if prior:
                last_position, last_operation, last_tool = prior
                if position - last_position <= _DISCOVERY_INSPECTION_WINDOW and operation != last_operation and ordered(last_tool, tool):
                    append(last_tool, tool, 'resource_inspection', resource=resource)
            recent_reads[resource] = (position, operation, tool)
        previous = (tool, command, resource)
    return leads


def _compact_discovery_procedure(conn: sqlite3.Connection, procedure: dict) -> dict | None:
    from reflect.improvements.procedures import independent_session

    supporting = []
    roots = set()
    for example in procedure['supporting_examples']:
        root = independent_session(conn, example['session_id'])
        if root and root not in roots:
            supporting.append(example)
            roots.add(root)
        if len(supporting) >= 3:
            break
    if len(roots) < 3:
        return None
    counterexamples = procedure['counterexamples'][:1]
    if counterexamples:
        remaining = procedure['counterexamples'][1:]
        different = [item for item in remaining if item['verification'] != counterexamples[0]['verification']]
        counterexamples += (different or remaining)[:1]
    examples = supporting + counterexamples
    # Retain the cohort counters and exact example fingerprints while omitting
    # duplicate session lists and the per-operation evidence ledger.
    keys = ('signature', 'repo_id', 'workspace_id', 'task_archetype_id', 'operations',
            'milestone_roles', 'verification_counts', 'outcome_counts', 'execution_count',
            'session_count', 'checked_ratio', 'candidate_ready', 'match_explanation')
    return {**{key: procedure[key] for key in keys},
            'supporting_examples': supporting, 'counterexamples': counterexamples,
            'execution_ids': sorted(item['execution_unit_id'] for item in examples),
            'session_ids': sorted({item['session_id'] for item in examples}),
            'examples_truncated': len(examples) < procedure['execution_count']}


def _project_skill_discovery_evidence(conn: sqlite3.Connection, project_root: Path, period: str) -> dict:
    from reflect.improvements.procedures import ProcedureEvidenceRepository
    from reflect.improvements.scope import ImprovementScopeResolver, session_scope_predicate

    scope = ImprovementScopeResolver(conn).path(project_root)
    predicate, params = session_scope_predicate(scope)
    days = {'day': 1, 'week': 7, 'month': 30}.get(period)
    if days:
        predicate += ' AND julianday(s.started_at) >= julianday(?)'
        params.append((datetime.now(UTC) - timedelta(days=days)).isoformat())
    rows = conn.execute(
        f"""SELECT s.id, s.repo_id, s.workspace_id FROM sessions s WHERE {predicate}
            ORDER BY s.started_at DESC, s.id DESC LIMIT ?""",
        [*params, _DISCOVERY_SESSION_SCAN_LIMIT + 1],
    ).fetchall()
    selected = rows[:_DISCOVERY_SESSION_SCAN_LIMIT]
    session_ids = {row[0] for row in selected}
    procedures = ProcedureEvidenceRepository(conn).bundle(session_ids=session_ids)
    ready = [item for item in procedures['procedures'] if item['candidate_ready']]
    procedure_sessions = {sid for item in ready for sid in item['session_ids']}
    procedures['procedures'] = [compact for item in ready
                                if (compact := _compact_discovery_procedure(conn, item))]
    leads = {}
    if session_ids:
        signal_sessions = {row[0] for row in conn.execute(
            """SELECT DISTINCT session_id FROM tool_invocations
               WHERE (status='error' OR (status='ok' AND (lower(tool_name)='write'
                   OR lower(tool_name) LIKE '%edit%' OR lower(tool_name) LIKE '%apply_patch%'
                   OR lower(tool_name) LIKE '%write_file%' OR lower(tool_name) LIKE '%writefile%'
                   OR lower(tool_name) LIKE '%read%' OR lower(tool_name) LIKE '%search%'
                   OR lower(tool_name) LIKE '%get%' OR lower(tool_name) LIKE '%list%'
                   OR lower(tool_name) LIKE '%inspect%' OR lower(tool_name) LIKE '%describe%'
                   OR lower(tool_name) LIKE '%view%' OR lower(tool_name) LIKE '%find%'
                   OR lower(tool_name) LIKE '%fetch%' OR lower(tool_name) LIKE '%show%'
                   OR lower(tool_name) LIKE '%lookup%' OR lower(tool_name) LIKE '%open%'
                   OR lower(tool_name) LIKE '%grep%' OR lower(tool_name) LIKE '%command%'
                   OR lower(tool_name) LIKE '%shell%' OR lower(tool_name) LIKE '%terminal%'
                   OR lower(tool_name) IN ('bash','sh','zsh'))))
                 AND session_id IN (SELECT value FROM json_each(?))""", (json.dumps(sorted(session_ids)),),
        )}
        for session_id, repo_id, workspace_id in selected:
            if session_id in signal_sessions:
                for lead in _discovery_session_leads(conn, session_id, repo_id, workspace_id):
                    if session_id not in procedure_sessions or lead['kind'] != 'post_edit_check':
                        leads.setdefault(lead['id'], lead)
    return {
        'schema_version': 1,
        'selection_policy': {'scope_mode': 'project', 'evidence_source': 'sql', 'period': period,
                             'scoped_session_count': len(selected), 'scope_matched': scope.matched,
                             'session_scan_truncated': len(rows) > len(selected)},
        'procedure_evidence': procedures,
        'actionable_leads': list(leads.values()),
    }


def _discovery_lead_graph_links(conn: sqlite3.Connection, lead: dict) -> list[dict]:
    from reflect.store.graph_ontology import graph_id

    rows = []
    for invocation in lead['invocations']:
        call = invocation['id']
        node = graph_id('node', 'ToolCall', f'tool_call:{call}')
        rows.extend(conn.execute('''SELECT e.id, e.kind, src.kind, src.label, dst.kind, dst.label
            FROM graph_edges e JOIN graph_nodes src ON src.id=e.source_node_id
            JOIN graph_nodes dst ON dst.id=e.target_node_id
            WHERE e.session_id=? AND (e.source_node_id=? OR e.target_node_id=? OR e.id IN (
                SELECT edge_id FROM graph_edge_sources WHERE source_kind='tool_call' AND source_id=?))
            ORDER BY CASE e.kind WHEN 'touched_path' THEN 0 WHEN 'checked_by' THEN 1
                WHEN 'used_tool' THEN 2 ELSE 3 END, e.id LIMIT 2''', (lead['session_id'], node, node, call)))
    return list({row[0]: {
        'id': row[0], 'edge_kind': row[1], 'source': {'kind': row[2], 'label': _normalize_preview(row[3], limit=100)},
        'target': {'kind': row[4], 'label': _normalize_preview(row[5], limit=100)},
        'session_ids': [lead['session_id']],
    } for row in rows}.values())


def _render_project_skill_discovery(conn: sqlite3.Connection, template: str, packet: dict) -> tuple[str, dict]:
    """Fit whole evidence candidates to the byte budget, with their exact citations."""
    procedures = packet['procedure_evidence']['procedures'][:_DISCOVERY_LEAD_LIMIT]
    # Sample each lead kind before graph ranking so busy retry sessions cannot
    # crowd verifiable edit/check context out of the graph candidate pool.
    by_kind: dict[str, list[dict]] = {}
    for item in packet['actionable_leads']:
        cohort = by_kind.setdefault(item['kind'], [])
        if len(cohort) < 2 * _DISCOVERY_LEAD_LIMIT:
            cohort.append(item)
    pool = [item for cohort in by_kind.values() for item in cohort]
    direct_links = {item['id']: _discovery_lead_graph_links(conn, item) for item in pool}

    def lead_rank(item: dict) -> tuple:
        graph_edges = {link['edge_kind'] for link in direct_links[item['id']]}
        post_edit = item['kind'] == 'post_edit_check'
        return (not (post_edit and 'checked_by' in graph_edges),
                not (post_edit and 'touched_path' in graph_edges),
                not post_edit, item['kind'] != 'resource_inspection',
                item['verification'] != 'passed', not graph_edges)

    leads = sorted(pool, key=lead_rank)[:_DISCOVERY_LEAD_LIMIT]
    policy = {**packet['selection_policy'], 'prompt_byte_limit': _DISCOVERY_PROMPT_BYTE_LIMIT}

    def graph_refs(patterns: list[dict], ids: list[str]) -> list[str]:
        return [item['id'] for item in patterns if set(ids).intersection(item['session_ids'])][:4]

    while procedures or leads:
        sessions = {sid for item in procedures for sid in item['session_ids']} | {item['session_id'] for item in leads}
        graph = _build_graph_evidence(conn, session_ids=sessions, minimum_support=1)
        patterns = [item for item in graph['recurring_patterns'] if item.get('session_ids')]

        shown_procedures = [{**item, 'pattern_ids': graph_refs(patterns, item['session_ids'])} for item in procedures]
        shown_leads = [{**item, 'pattern_ids': [link['id'] for link in direct_links[item['id']]]
                        or graph_refs(patterns, [item['session_id']])} for item in leads]
        graph_ids = {key for item in shown_procedures + shown_leads for key in item['pattern_ids']}
        links = {link['id']: link for item in leads for link in direct_links[item['id']]}
        shown = {
            **packet,
            'selection_policy': {**policy, 'candidate_selection_truncated': (
                len(procedures) < len(packet['procedure_evidence']['procedures']) or len(leads) < len(packet['actionable_leads']))},
            'procedure_evidence': {**packet['procedure_evidence'], 'procedures': shown_procedures},
            'actionable_leads': shown_leads,
            'sessions': [{'id': sid} for sid in sorted(sessions)],
            'graph_evidence': {'source': 'sql-graph', 'links': list(links.values()), 'recurring_patterns': [
                item for item in patterns if item['id'] in graph_ids]},
        }
        if 'maintenance' in packet:
            from reflect.improvements.procedures import procedure_contract
            contracts = {procedure_contract(item).signature_hash for item in procedures}
            shown['maintenance'] = {**packet['maintenance'],
                'existing_skills': [item for item in packet['maintenance']['existing_skills']
                                    if item['contract_signature'] in contracts],
                'errors': {key: value for key, value in packet['maintenance']['errors'].items() if key in contracts}}
        prompt = _compact_discovery_prompt(template, shown)
        if len(prompt.encode('utf-8')) <= _DISCOVERY_PROMPT_BYTE_LIMIT:
            return prompt, shown
        largest = max(procedures + leads, key=lambda item: len(json.dumps(item)))
        (procedures if 'signature' in largest else leads).remove(largest)
    return '', {}


def _compact_discovery_prompt(template: str, packet: dict) -> str:
    return template.rstrip() + '\n\nEvidence JSON (authoritative):\n' + json.dumps(
        packet, ensure_ascii=False, sort_keys=True, separators=(',', ': '),
    ) + '\n'


def _explicit_discovery_session_view(session: dict, *, complete_window: bool) -> dict:
    shown = dict(session)
    invocations = shown.get('invocations')
    if invocations and complete_window:
        # Prefer literal observations to summaries derived from the complete source window.
        redundant = ['tool_flow', 'error_recovery']
        commands = {item['command'] for item in invocations if item.get('command')
                    and item.get('command_truncated') is False}
        if set(shown.get('shell_cmds') or []) <= commands:
            redundant.append('shell_cmds')
        if any(key in shown for key in redundant):
            for key in redundant:
                shown.pop(key, None)
            shown['derived_summaries_omitted'] = True
    return shown


def _render_explicit_skill_discovery(conn: sqlite3.Connection, template: str, packet: dict) -> tuple[str, dict]:
    policy = {**packet['selection_policy'], 'scope_mode': 'explicit', 'prompt_byte_limit': _DISCOVERY_PROMPT_BYTE_LIMIT}
    keys = ('id', 'agent', 'tool_flow', 'shell_cmds', 'prompts', 'error_recovery',
            'prompt_context', 'prompt_context_truncated', 'invocations', 'invocations_truncated',
            'derived_summaries_omitted')
    sessions = [{key: item[key] for key in keys if key in item} for item in packet['sessions']]
    complete_windows = {item['id'] for item in sessions if item.get('invocations_truncated') is False}
    for session in sessions:
        if session.get('prompt_context'):
            session.pop('prompts', None)
    procedures = packet.get('procedure_evidence') or {}
    compact = [group for item in procedures.get('procedures', []) if item['candidate_ready']
               and (group := _compact_discovery_procedure(conn, item))][:_DISCOVERY_LEAD_LIMIT]
    graph = packet.get('graph_evidence') or {}
    while sessions or compact:
        scoped = {item['id'] for item in sessions}
        supporting_sessions = {sid for item in compact for sid in item['session_ids']}
        shown = {'schema_version': 1, 'selection_policy': {**policy,
                 'session_selection_truncated': len(sessions) < len(packet['sessions'])}, 'sessions': [
            _explicit_discovery_session_view(item, complete_window=item['id'] in complete_windows) for item in sessions] + [
            {'id': sid} for sid in sorted(supporting_sessions - scoped)]}
        if procedures:
            shown['procedure_evidence'] = {**procedures, 'procedures': compact}
        if graph:
            shown['graph_evidence'] = {'source': graph['source'], 'recurring_patterns': [
                pattern for pattern in graph['recurring_patterns']
                if set(pattern.get('session_ids') or []) <= scoped]}
        prompt = _compact_discovery_prompt(template, shown)
        if len(prompt.encode('utf-8')) <= _DISCOVERY_PROMPT_BYTE_LIMIT:
            return prompt, shown
        trimmable = [(session, index) for session in sessions
                     for index in range(1, len(session.get('invocations') or []) - 2)]
        if trimmable:
            session, index = max(trimmable, key=lambda item: len(json.dumps(
                item[0]['invocations'][item[1]], ensure_ascii=False, separators=(',', ': '),
            ).encode('utf-8')))
            # Keep the opening and latest two observations; remove the largest
            # middle excerpt across sessions without mutating the captured packet.
            context = session['invocations']
            session['invocations'] = [*context[:index], *context[index + 1:]]
            session['invocations_truncated'] = True
            continue
        if compact:
            compact.pop()
        else:
            sessions.pop()
    return '', {}


def _sql_recovery_chains(tool_rows: list[tuple[str, str]]) -> list[str]:
    chains: list[str] = []
    for index, (tool_name, status) in enumerate(tool_rows):
        if status != "error":
            continue
        if not tool_name:
            continue
        for next_tool, next_status in tool_rows[index + 1:]:
            if not next_tool:
                continue
            if next_status == "ok":
                chains.append(f"{tool_name}✗→{next_tool}")
                break
    return chains


def _sql_improvement_targets(
    *,
    tool_uses: int,
    failures: int,
    loops: int,
    recovered: int,
    total_tokens: int,
    quality: float,
    completed: bool,
) -> list[dict]:
    targets: list[dict] = []
    if failures:
        targets.append(
            {
                "kind": "reliability",
                "why": (
                    f"Repeated tool failures ({failures}) suggest a reusable workflow could "
                    "front-load validation and reduce broken attempts."
                ),
            }
        )
    if loops >= 2:
        targets.append(
            {
                "kind": "exploration-churn",
                "why": (
                    f"Back-to-back tool loops ({loops}) suggest a skill could narrow search scope "
                    "and cut repeated exploration."
                ),
            }
        )
    if recovered:
        targets.append(
            {
                "kind": "recovery-playbook",
                "why": (
                    f"Observed recovery chains ({recovered}) suggest a repeatable debug playbook could "
                    "turn failures into faster recoveries."
                ),
            }
        )
    if tool_uses and total_tokens and total_tokens / max(tool_uses, 1) >= 10_000:
        targets.append(
            {
                "kind": "prompt-contract",
                "why": (
                    "High token cost per action suggests a skill could enforce tighter goal/context/"
                    "output contracts before tool use."
                ),
            }
        )
    if not completed and quality < 70:
        targets.append(
            {
                "kind": "completion-guardrails",
                "why": (
                    "The session lacks a completion signal and scored weakly, suggesting a skill could "
                    "make done-criteria and checkpoints explicit."
                ),
            }
        )
    if completed and quality >= 80 and not failures and tool_uses:
        targets.append(
            {
                "kind": "codify-effective-workflow",
                "why": (
                    "This high-quality completed session looks like a strong workflow candidate worth "
                    "codifying into a reusable skill."
                ),
            }
        )
    return targets[:4]


def _sql_signal_score(
    *,
    opportunities: int,
    failures: int,
    loops: int,
    recovered: int,
    total_tokens: int,
    quality: float,
    completed: bool,
    event_count: int,
) -> float:
    high_token_penalty = 8 if total_tokens >= 50_000 else 0
    quality_pressure = 10 if quality <= 50 else 6 if quality >= 85 else 0
    completion_pressure = 8 if not completed else 0
    event_weight = min(event_count, 200) / 20
    return (
        opportunities * 10
        + failures * 6
        + loops * 4
        + recovered * 5
        + high_token_penalty
        + quality_pressure
        + completion_pressure
        + event_weight
    )


def _discovery_excerpt(value: object, limit: int, source_truncated: bool = False) -> dict:
    text = str(value) if value is not None else ''
    return {'text': text[:limit], 'truncated': source_truncated or len(text) > limit}


def _sql_session_discovery_context(conn: sqlite3.Connection, session_id: str) -> dict:
    """Retain bounded literal evidence without promoting a tool status to a result."""
    from reflect.execution_assessment import attrs_dict, command_from_tool, explicit_exit
    from reflect.tool_outcomes import observed_tool_result

    rows = conn.execute(
        """SELECT ti.id,ti.step_id,ti.tool_name,ti.status,ti.input_preview_redacted,
                  ti.output_preview_redacted,ti.raw_attrs_json
           FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
           WHERE ti.session_id=? ORDER BY st.seq DESC,ti.source_call_id DESC,ti.wrapper_index DESC
           LIMIT ?""", (session_id, _DISCOVERY_INVOCATION_LIMIT + 1),
    ).fetchall()
    fields = ('id', 'step_id', 'tool_name', 'status', 'input_preview_redacted',
              'output_preview_redacted', 'raw_attrs_json')
    invocations = []
    for row in reversed(rows[:_DISCOVERY_INVOCATION_LIMIT]):
        tool = dict(zip(fields, row, strict=True))
        attrs = attrs_dict(tool['raw_attrs_json'])
        partial = attrs.get('reflect.payload.truncated') is True
        input_partial = partial or any(attrs.get(key) is True for key in ('gen_ai.client.tool.input.truncated', 'tool.input.truncated'))
        result_partial = partial or any(attrs.get(key) is True for key in ('gen_ai.client.tool.output.truncated', 'tool.output.truncated'))
        captured_input = _discovery_excerpt(tool['input_preview_redacted'], _DISCOVERY_INVOCATION_TEXT_LIMIT, input_partial)
        captured_result = _discovery_excerpt(tool['output_preview_redacted'], _DISCOVERY_INVOCATION_TEXT_LIMIT, result_partial)
        command = _discovery_excerpt(command_from_tool(tool), _DISCOVERY_INVOCATION_TEXT_LIMIT, input_partial)
        observed = observed_tool_result(attrs)
        invocations.append({
            'id': tool['id'], 'step_id': tool['step_id'], 'tool': tool['tool_name'], 'status': tool['status'],
            'input': captured_input['text'], 'input_truncated': captured_input['truncated'],
            'result': captured_result['text'], 'result_truncated': captured_result['truncated'],
            'command': command['text'], 'command_truncated': command['truncated'],
            'result_observed': observed, 'exit_code': explicit_exit(tool) if observed else None,
        })
    prompts = conn.execute(
        """SELECT lc.prompt_preview_redacted,lc.raw_attrs_json FROM llm_calls lc JOIN steps st ON st.id=lc.step_id
           WHERE lc.session_id=? AND lc.prompt_preview_redacted IS NOT NULL AND lc.prompt_preview_redacted<>''
           ORDER BY st.seq,lc.created_at,lc.id LIMIT ?""", (session_id, _SKILL_PROMPT_SNIPPET_LIMIT + 1),
    ).fetchall()
    prompt_context = []
    for text, raw_attrs in prompts[:_SKILL_PROMPT_SNIPPET_LIMIT]:
        attrs = attrs_dict(raw_attrs)
        partial = any(attrs.get(key) is True for key in ('reflect.payload.truncated', 'gen_ai.client.prompt.truncated'))
        prompt_context.append(_discovery_excerpt(text, _DISCOVERY_PROMPT_CONTEXT_LIMIT, partial))
    return {
        'invocations': invocations, 'invocations_truncated': len(rows) > _DISCOVERY_INVOCATION_LIMIT,
        'prompt_context': prompt_context,
        'prompt_context_truncated': len(prompts) > _SKILL_PROMPT_SNIPPET_LIMIT,
    }


def _build_skill_evidence_bundle_from_sql(
    conn: sqlite3.Connection,
    *,
    session_ids: set[str] | None = None,
) -> dict | None:
    """Build skills evidence from canonical SQL tables with graph augmentation."""
    if not _skills_sql_tables_exist(conn):
        return None

    scoped_session_ids = _sql_scope_session_ids(conn, session_ids)
    if not scoped_session_ids:
        return None

    session_rows = conn.execute(
        f"""
        SELECT
          s.id,
          COALESCE(a.name, '') AS agent_name,
          COALESCE(s.status, 'unknown') AS status,
          COALESCE(s.quality_score, 0) AS quality_score,
          COALESCE(s.recovered_failure_count, 0) AS recovered_failures,
          COALESCE(s.input_tokens, 0) AS input_tokens,
          COALESCE(s.output_tokens, 0) AS output_tokens,
          COALESCE(s.started_at, s.created_at, '') AS started_at
        FROM sessions s
        LEFT JOIN agents a ON a.id = s.agent_id
        WHERE s.id IN ({", ".join("?" for _ in scoped_session_ids)})
        ORDER BY started_at DESC, s.id DESC
        """,
        scoped_session_ids,
    ).fetchall()
    if not session_rows:
        return None

    per_session: list[dict] = []
    for row in session_rows:
        sid = str(row[0])
        tool_call_rows = conn.execute(
            """
            SELECT tc.tool_name, COALESCE(tc.status, 'unknown')
            FROM tool_invocations tc
            JOIN steps st ON st.id = tc.step_id
            WHERE tc.session_id = ?
            ORDER BY st.seq ASC, tc.source_call_id ASC, tc.wrapper_index ASC
            LIMIT 120
            """,
            (sid,),
        ).fetchall()
        ordered_tools = [str(item[0] or "") for item in tool_call_rows if item[0]]
        tool_flow = _compress_tool_sequence(ordered_tools)[:_SKILL_TOOL_FLOW_LIMIT]
        tool_uses = len(ordered_tools)
        failures = sum(1 for _tool, status in tool_call_rows if str(status) == "error")
        loops = sum(1 for idx in range(len(ordered_tools) - 1) if ordered_tools[idx] == ordered_tools[idx + 1])
        recoveries = _sql_recovery_chains(
            [(str(item[0] or ""), str(item[1] or "unknown")) for item in tool_call_rows]
        )[:_SKILL_RECOVERY_LIMIT]

        shell_rows = conn.execute(
            """
            SELECT
              COALESCE(json_extract(raw_attrs_json, '$."gen_ai.client.command"'), summary, '')
            FROM steps
            WHERE session_id = ? AND type = 'shell_command'
            ORDER BY seq ASC
            LIMIT 20
            """,
            (sid,),
        ).fetchall()
        shell_cmds: list[str] = []
        seen_shell: set[str] = set()
        for shell_row in shell_rows:
            rendered = _normalize_preview(shell_row[0], limit=120)
            if rendered and rendered not in seen_shell:
                seen_shell.add(rendered)
                shell_cmds.append(rendered)
            if len(shell_cmds) >= _SKILL_SHELL_COMMAND_LIMIT:
                break

        prompt_rows = conn.execute(
            """
            SELECT prompt_preview_redacted
            FROM llm_calls
            WHERE session_id = ? AND prompt_preview_redacted IS NOT NULL
            ORDER BY created_at ASC, id ASC
            LIMIT 10
            """,
            (sid,),
        ).fetchall()
        prompts: list[str] = []
        for prompt_row in prompt_rows:
            snippet = _normalize_preview(prompt_row[0], limit=80)
            if snippet:
                prompts.append(snippet)
            if len(prompts) >= _SKILL_PROMPT_SNIPPET_LIMIT:
                break

        model_row = conn.execute(
            """
            SELECT COALESCE(response_model, request_model, '')
            FROM llm_calls
            WHERE session_id = ? AND (response_model IS NOT NULL OR request_model IS NOT NULL)
            GROUP BY COALESCE(response_model, request_model, '')
            ORDER BY COUNT(*) DESC, COALESCE(response_model, request_model, '') ASC
            LIMIT 1
            """,
            (sid,),
        ).fetchone()
        model = str(model_row[0]) if model_row and model_row[0] else "unknown"

        event_row = conn.execute(
            "SELECT COUNT(*) FROM steps WHERE session_id = ?",
            (sid,),
        ).fetchone()
        event_count = int(event_row[0] or 0)

        input_tokens = int(row[5] or 0)
        output_tokens = int(row[6] or 0)
        total_tokens = input_tokens + output_tokens
        quality = float(row[3] or 0.0)
        recovered = int(row[4] or 0)
        completed = str(row[2] or "").lower() in {"ok", "completed", "success", "succeeded"}
        targets = _sql_improvement_targets(
            tool_uses=tool_uses,
            failures=failures,
            loops=loops,
            recovered=recovered,
            total_tokens=total_tokens,
            quality=quality,
            completed=completed,
        )
        signal_score = _sql_signal_score(
            opportunities=len(targets),
            failures=failures,
            loops=loops,
            recovered=recovered,
            total_tokens=total_tokens,
            quality=quality,
            completed=completed,
            event_count=event_count,
        )
        per_session.append(
            {
                "id": sid,
                "short_id": sid[:8],
                "agent": str(row[1] or ""),
                "model": model,
                "event_count": event_count,
                "quality_score": round(quality, 1),
                "goal_completed": completed,
                "recovered_failures": recovered,
                "token_usage": {"input": input_tokens, "output": output_tokens, "total": total_tokens},
                "score_signals": {
                    "tool_uses": tool_uses,
                    "tool_failures": failures,
                    "tool_loops": loops,
                },
                "tool_flow": tool_flow,
                "shell_cmds": shell_cmds,
                "prompts": prompts,
                "error_recovery": recoveries,
                "improvement_targets": targets,
                "signal_score": round(signal_score, 1),
            }
        )

    ranked = sorted(
        per_session,
        key=lambda item: (-float(item["signal_score"]), -int(item["event_count"]), str(item["id"])),
    )[:_SKILL_SESSION_LIMIT]

    tool_flow_values: dict[str, list[str]] = {}
    shell_command_values: dict[str, list[str]] = {}
    recovery_values: dict[str, list[str]] = {}
    target_values: dict[str, list[str]] = {}
    sessions_payload: list[dict] = []
    for rank, session in enumerate(ranked, start=1):
        sid = str(session["id"])
        tool_flow_values[sid] = [" → ".join(session["tool_flow"])] if session["tool_flow"] else []
        shell_command_values[sid] = list(session["shell_cmds"])
        recovery_values[sid] = list(session["error_recovery"])
        target_values[sid] = [target["kind"] for target in session["improvement_targets"]]
        sessions_payload.append(
            {
                "id": sid,
                "short_id": session["short_id"],
                "rank": rank,
                "signal_score": session["signal_score"],
                "refs": {"session": f"session://{sid}", "telemetry": f"telemetry://{sid}"},
                "agent": session["agent"],
                "model": session["model"],
                "event_count": session["event_count"],
                "quality_score": session["quality_score"],
                "goal_completed": session["goal_completed"],
                "recovered_failures": session["recovered_failures"],
                "token_usage": session["token_usage"],
                "score_signals": session["score_signals"],
                "tool_flow": session["tool_flow"],
                "shell_cmds": session["shell_cmds"],
                "prompts": session["prompts"],
                "error_recovery": session["error_recovery"],
                "improvement_targets": session["improvement_targets"],
                **_sql_session_discovery_context(conn, sid),
            }
        )

    avg_quality = (
        sum(float(session["quality_score"]) for session in ranked) / len(ranked)
        if ranked
        else 0.0
    )
    from reflect.improvements.procedures import ProcedureEvidenceRepository

    bundle = {
        "schema_version": 1,
        "procedure_evidence": ProcedureEvidenceRepository(conn).bundle(session_ids=set(scoped_session_ids)),
        "selection_policy": {
            "session_limit": _SKILL_SESSION_LIMIT,
            "deep_context_limit": 0,
            "prompt_snippet_limit": _SKILL_PROMPT_SNIPPET_LIMIT,
            "shell_command_limit": _SKILL_SHELL_COMMAND_LIMIT,
            "recovery_limit": _SKILL_RECOVERY_LIMIT,
            "evidence_source": "sql",
            "invocation_context_limit": _DISCOVERY_INVOCATION_LIMIT,
            "invocation_text_limit": _DISCOVERY_INVOCATION_TEXT_LIMIT,
            "prompt_context_text_limit": _DISCOVERY_PROMPT_CONTEXT_LIMIT,
        },
        "summary": {
            "total_sessions_seen": len(session_rows),
            "included_sessions": len(ranked),
            "deep_context_sessions": 0,
            "average_quality_score": round(avg_quality, 1),
            "recurring_tool_flows": _aggregate_recurring_values(tool_flow_values, prefix="flow"),
            "recurring_shell_commands": _aggregate_recurring_values(shell_command_values, prefix="cmd"),
            "recurring_recovery_chains": _aggregate_recurring_values(recovery_values, prefix="recovery"),
            "recurring_improvement_targets": _aggregate_recurring_values(target_values, prefix="target"),
        },
        "sessions": sessions_payload,
        "graph_evidence": _build_graph_evidence(conn, session_ids={str(item["id"]) for item in ranked}),
    }
    return bundle


def _serialize_sessions_for_skills(stats: TelemetryStats | None = None, bundle: dict | None = None) -> str:
    """Serialize ranked sessions into a compact, human-readable extraction summary."""
    if bundle is None:
        if stats is None:
            raise ValueError("stats is required when bundle is not provided")
        bundle = _build_skill_evidence_bundle(stats)
    lines = [
        "Selection policy:",
        (
            "  sessions="
            f"{bundle['summary']['included_sessions']} deep_context={bundle['summary']['deep_context_sessions']} "
            f"avg_quality={bundle['summary']['average_quality_score']}"
        ),
    ]

    recurring_sections = [
        ("recurring_tool_flows", "Recurring tool flows:"),
        ("recurring_shell_commands", "Recurring shell commands:"),
        ("recurring_recovery_chains", "Recurring recovery chains:"),
        ("recurring_improvement_targets", "Recurring improvement targets:"),
    ]
    for key, title in recurring_sections:
        entries = bundle["summary"][key]
        if not entries:
            continue
        lines.append(title)
        for entry in entries:
            lines.append(
                f"  {entry['id']} count={entry['count']} sessions={','.join(entry['session_ids'])} value={entry['value']}"
            )

    graph_evidence = bundle.get("graph_evidence") if isinstance(bundle, dict) else None
    if isinstance(graph_evidence, dict):
        recurring_graph = graph_evidence.get("recurring_patterns") or []
        if recurring_graph:
            lines.append("Graph recurring patterns:")
            for pattern in recurring_graph[:_SKILL_GRAPH_PATTERN_LIMIT]:
                source = pattern.get("source") or {}
                target = pattern.get("target") or {}
                lines.append(
                    "  "
                    f"{pattern.get('id', 'graph')} support={pattern.get('session_support', 0)} "
                    f"sessions={','.join(pattern.get('session_ids') or [])} "
                    f"{source.get('label', '?')} -[{pattern.get('edge_kind', '?')}]-> {target.get('label', '?')}"
                )

    for session in bundle["sessions"]:
        lines.append(f"Session {session['short_id']}:")
        lines.append(
            "  "
            f"model={session['model']} events={session['event_count']} tokens={session['token_usage']['total']} "
            f"quality={session['quality_score']} completed={'yes' if session['goal_completed'] else 'no'} "
            f"signal={session['signal_score']}"
        )
        lines.append(f"  refs={session['refs']['session']}")

        if session["tool_flow"]:
            lines.append(f"  tool_flow={' → '.join(session['tool_flow'])}")
        if session["shell_cmds"]:
            lines.append(f"  shell_cmds={' | '.join(session['shell_cmds'])}")
        if session["prompts"]:
            lines.append(f"  prompts=[{' / '.join(session['prompts'])}]")
        if session["error_recovery"]:
            lines.append(f"  error_recovery={' | '.join(session['error_recovery'])}")
        if session["improvement_targets"]:
            rendered_targets = " | ".join(
                f"{target['kind']}: {target['why']}" for target in session["improvement_targets"]
            )
            lines.append(f"  improvement_targets={rendered_targets}")
        deep_context = session.get("deep_context") or {}
        if deep_context:
            lines.append(
                "  "
                f"deep_context=conversation[{len(deep_context.get('conversation', []))}] "
                f"spans[{len(deep_context.get('spans', []))}]"
            )

    return "\n".join(lines)


def _build_skills_extraction_prompt_from_bundle(prompt_text: str, bundle: dict) -> str:
    """Build the full prompt passed to the extraction agent."""
    summary = _serialize_sessions_for_skills(bundle=bundle)
    bundle_json = json.dumps(bundle, indent=2, sort_keys=True)
    return (
        prompt_text.rstrip()
        + "\n\nEvidence summary:\n"
        + summary
        + "\n\nEvidence JSON (authoritative):\n"
        + bundle_json
        + "\n"
    )


def _build_skills_extraction_prompt(prompt_text: str, stats: TelemetryStats, *, bundle: dict | None = None) -> str:
    """Build the full prompt passed to the extraction agent."""
    rendered_bundle = bundle if bundle is not None else _build_skill_evidence_bundle(stats)
    return _build_skills_extraction_prompt_from_bundle(prompt_text, rendered_bundle)
