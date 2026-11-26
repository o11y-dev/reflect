from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from reflect.codex_usage import CodexUsageRecord, select_codex_usage
from reflect.command_patterns import command_pattern, shell_command
from reflect.models import AgentStats, TelemetryStats
from reflect.parsing import _default_sessions_dir, _default_spans_dir, _extract_model_name
from reflect.store.provenance import telemetry_agent_name, unassigned_codex_classification
from reflect.telemetry_facts import (
    SubagentTracker,
    first_attr,
    recorded_tool_name,
    subagent_fact,
)
from reflect.tool_outcomes import tool_failure

if TYPE_CHECKING:
    pass


def _load_json_dict(value: object) -> dict[str, object]:
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _extract_mcp_server_and_tool(attrs: dict) -> tuple[str, str]:
    server = str(
        first_attr(
            attrs,
            "gen_ai.client.mcp_server",
            "mcp.server",
            "gen_ai.client.tool.input.server",
            "tool.input.server",
        )
        or ""
    ).strip()
    tool = str(
        first_attr(
            attrs,
            "gen_ai.client.mcp_tool",
            "mcp.tool",
            "gen_ai.client.tool.input.toolName",
            "gen_ai.client.tool.input.tool",
            "tool.input.toolName",
            "tool.input.tool",
        )
        or ""
    ).strip()
    payload = _load_json_dict(str(first_attr(attrs, "gen_ai.client.tool.input", "tool.input") or ""))
    if not server:
        for key in ("server", "serverName", "mcpServer"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                server = value.strip()
                break
    if not tool:
        for key in ("toolName", "tool", "mcpTool"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                tool = value.strip()
                break
    return server, tool


def _extract_file_path(attrs: dict) -> str:
    for key in (
        "gen_ai.client.file_path",
        "gen_ai.client.tool.input.file_path",
        "gen_ai.client.tool.input.path",
        "tool.input.file_path",
        "tool.input.path",
        "file.path",
        "path",
    ):
        value = attrs.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


_PricingTokens = dict[str, dict[tuple[str, str, bool], Counter[str]]]


def _span_usage_tokens(attrs: dict) -> dict[str, int]:
    def int_attr(key: str) -> int:
        try:
            return int(attrs.get(key) or 0)
        except (ValueError, TypeError):
            return 0

    return {
        "input": int_attr("gen_ai.usage.input_tokens"),
        "output": int_attr("gen_ai.usage.output_tokens"),
        "cache_creation": int_attr("gen_ai.usage.cache_creation.input_tokens")
        or int_attr("gen_ai.usage.cache_creation_input_tokens"),
        "cache_read": int_attr("gen_ai.usage.cache_read.input_tokens")
        or int_attr("gen_ai.usage.cache_read_input_tokens"),
    }


def _record_usage(
    tokens: dict[str, int],
    attrs: dict,
    session_id: str,
    token_totals: dict | None,
    session_tokens: dict | None,
    session_pricing_tokens: _PricingTokens | None,
) -> None:
    if not any(tokens.values()):
        return
    if token_totals is not None:
        for key, count in tokens.items():
            token_totals[key] += count
    if not session_id or session_tokens is None:
        return
    entry = session_tokens.setdefault(session_id, {"source": "local_telemetry", "note": ""})
    for key, count in tokens.items():
        entry[key] = entry.get(key, 0) + count
    if session_pricing_tokens is None:
        return
    model = _extract_model_name(attrs)
    tier = attrs.get("gen_ai.response.service_tier") or attrs.get("gen_ai.request.service_tier") or ""
    unknown_cache_write_ttl = tokens["cache_creation"] > 0 and (
        attrs.get("gen_ai.usage.cache_creation.5m_input_tokens") != tokens["cache_creation"]
        or attrs.get("gen_ai.usage.cache_creation.1h_input_tokens")
    )
    session_pricing_tokens.setdefault(session_id, {}).setdefault(
        (model, tier, bool(unknown_cache_write_ttl)), Counter(),
    ).update(tokens)


class _CodexUsageLedger:
    """Reconcile overlapping sources before adding usage to legacy report totals."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, list[tuple[dict, float | None]]]] = defaultdict(
            lambda: defaultdict(list),
        )
        self.native_span_ids: set[tuple[str, str]] = set()

    def add(self, session_id: str, span: dict, attrs: dict, origin: str) -> None:
        if str(attrs.get("reflect.native.record_id") or "").startswith("codex:"):
            origin = "native"
        if origin == "native" and (span_id := span.get("spanId")):
            key = (session_id, span_id)
            if key in self.native_span_ids:
                return
            self.native_span_ids.add(key)
        end_ns = int(span.get("end_time_ns") or span.get("start_time_ns") or 0)
        when = None
        # Missing native timestamps may be encoded as the epoch in serialized spans.
        if end_ns >= 946684800 * 1_000_000_000 and attrs.get("reflect.time.provenance") not in {
            "unavailable", "synthetic", "inferred",
        }:
            when = end_ns / 1_000_000_000
        self.sessions[session_id][origin].append((attrs, when))

    def accepted(self) -> Iterator[tuple[str, dict]]:
        for session_id, sources in self.sessions.items():
            origins = {"native": "native_session", "logs": "native_otlp_log", "traces": "hook_otlp_trace"}
            records = {
                origins[origin]: [CodexUsageRecord(id(attrs), attrs, when) for attrs, when in observations]
                for origin, observations in sources.items()
            }
            for record, reason, fields in select_codex_usage(records):
                if reason is None:
                    yield session_id, {**record.attrs, **fields}


def _process_span(
    span: dict,
    events_by_type: Counter,
    models: Counter,
    tools: Counter,
    mcp_servers: Counter,
    subagent_types: Counter,
    sessions_seen: set,
    timestamps_ns: list,
    tool_durations_ms: dict,
    activity_by_day: Counter,
    activity_by_hour: Counter,
    model_by_day: dict,
    session_events: dict,
    session_models: dict,
    session_first_ts: dict,
    shell_commands: Counter,
    session_shell_commands: dict,
    agents: dict,
    session_tool_seq: dict,
    session_span_details: dict,
    token_totals: dict | None = None,
    session_tokens: dict | None = None,
    mcp_server_before: Counter | None = None,
    mcp_server_after: Counter | None = None,
    subagent_stops_by_type: Counter | None = None,
    session_conversation: dict[str, list[dict]] | None = None,
    subagent_tracker: SubagentTracker | None = None,
    seen_shell_calls: set[tuple[str, str]] | None = None,
    session_pricing_tokens: _PricingTokens | None = None,
    codex_usage: _CodexUsageLedger | None = None,
    usage_origin: str = "traces",
) -> None:
    """Process a single flat span dict and update counters."""
    if subagent_stops_by_type is None:
        subagent_stops_by_type = Counter()
    from reflect.parsing import (
        _extract_event,
        _extract_session_id,
        _shorten_mcp_server,
    )

    attrs = span.get("attributes") or {}
    if unassigned_codex_classification(attrs):
        return

    event = _extract_event(span)
    failure = tool_failure(event, attrs)
    if event == "PostToolUse" and failure is not None:
        event = "PostToolUseFailure"
    if event:
        events_by_type[event] += 1

    model = _extract_model_name(attrs)
    if model:
        models[model] += 1

    raw_tool_name = recorded_tool_name(attrs)
    mcp_server, mcp_tool = _extract_mcp_server_and_tool(attrs)
    tool_name = raw_tool_name
    if event in ("BeforeMCPExecution", "AfterMCPExecution") and mcp_tool:
        tool_name = mcp_tool
    if tool_name:
        tools[tool_name] += 1

    if mcp_server:
        short_server = _shorten_mcp_server(mcp_server)
        mcp_servers[short_server] += 1
        if event == "BeforeMCPExecution" and mcp_server_before is not None:
            mcp_server_before[short_server] += 1
        elif event == "AfterMCPExecution" and mcp_server_after is not None:
            mcp_server_after[short_server] += 1

    session_id = _extract_session_id(attrs)
    delegation = subagent_fact(attrs, event or "", tool_name=tool_name)
    if delegation is None and subagent_tracker:
        delegation = subagent_tracker.result_fact(str(session_id or ""), attrs, event or "")
    subagent_type = delegation.label if delegation else ""
    is_subagent_start = event == "SubagentStart"
    delegation_delta = {"SubagentStart": Counter(), "SubagentStop": Counter()}
    if delegation:
        tracker = subagent_tracker or SubagentTracker()
        delegation_delta = tracker.observe(str(_extract_session_id(attrs) or ""), delegation,
                                           str(span.get("spanId") or span.get("span_id") or id(span)))
        subagent_types.update(delegation_delta["SubagentStart"])
        subagent_stops_by_type.update(delegation_delta["SubagentStop"])
        subagent_types += Counter()
        subagent_stops_by_type += Counter()
        if not is_subagent_start:
            events_by_type["SubagentStart"] += sum(delegation_delta["SubagentStart"].values())

    if session_id:
        sessions_seen.add(session_id)
        session_events[session_id] = session_events.get(session_id, 0) + 1
        if model:
            if session_id not in session_models:
                session_models[session_id] = Counter()
            session_models[session_id][model] += 1

    ts_ns = span.get("start_time_ns")
    if ts_ns is not None:
        ts_int = int(ts_ns)
        timestamps_ns.append(ts_int)
        # Activity by day and hour
        dt = datetime.fromtimestamp(ts_int / 1e9, tz=UTC)
        day_key = dt.strftime("%Y-%m-%d")
        activity_by_day[day_key] += 1
        activity_by_hour[dt.hour] += 1
        if model:
            if day_key not in model_by_day:
                model_by_day[day_key] = Counter()
            model_by_day[day_key][model] += 1
        # Track first timestamp per session
        if session_id and (session_id not in session_first_ts or ts_int < session_first_ts[session_id]):
            session_first_ts[session_id] = ts_int

    # Collect tool/command durations for percentile calculation
    start_ns = span.get("start_time_ns")
    end_ns = span.get("end_time_ns")
    if tool_name and start_ns and end_ns:
        duration_ms = (int(end_ns) - int(start_ns)) / 1e6
        if duration_ms >= 0:
            tool_durations_ms.setdefault(tool_name, []).append(duration_ms)

    # Results may supply arguments missing from a decision/invocation envelope.
    # Count the first command-bearing observation of each logical call once.
    cmd = shell_command(tool_name, attrs)
    call_id = first_attr(attrs, "gen_ai.client.tool_use_id", "gen_ai.tool.call.id",
                         "tool.call_id", "tool_call_id", "tool.id", "tool_call.id")
    call_key = (str(session_id or ""), str(call_id)) if call_id else None
    command_event = event in {"BeforeShellExecution", "PreToolUse"} or (
        call_key is not None and event in {"PostToolUse", "PostToolUseFailure", "AfterShellExecution"}
    )
    if cmd and command_event and not (seen_shell_calls is not None and call_key in seen_shell_calls):
        if seen_shell_calls is not None and call_key is not None:
            seen_shell_calls.add(call_key)
        pattern = command_pattern(cmd)
        shell_commands[pattern] += 1
        if session_id:
            if session_id not in session_shell_commands:
                session_shell_commands[session_id] = Counter()
            session_shell_commands[session_id][pattern] += 1

    # Graph analysis: record per-session tool sequences
    start_ns = span.get("start_time_ns")
    end_ns = span.get("end_time_ns")
    if session_id and tool_name and event == "PreToolUse" and start_ns:
        is_ok = True
        session_tool_seq.setdefault(session_id, []).append(
            (int(start_ns), tool_name, is_ok)
        )
    # Record tool/shell/MCP invocations and results for per-session timelines and
    # failure tracking.  PostToolUse/PostToolUseFailure events carry result status;
    # BeforeShellExecution spans derive their label from gen_ai.client.command
    # (no tool_name present for shell events).
    _DETAIL_EVENTS = {
        "PreToolUse", "PostToolUse", "PostToolUseFailure",
        "BeforeShellExecution", "BeforeMCPExecution", "AfterShellExecution", "AfterMCPExecution",
    }
    if session_id and start_ns and event in _DETAIL_EVENTS:
        dur = 0.0
        if end_ns:
            dur = (int(end_ns) - int(start_ns)) / 1e6
        session_span_details.setdefault(session_id, []).append({
            "t": int(start_ns),
            "tool": tool_name or attrs.get("gen_ai.client.mcp_tool", attrs.get("gen_ai.client.command", "?")),
            "dur": round(dur, 1),
            "ok": failure is None,
            "event": event,
        })
    if session_id and event in ("Stop", "SubagentStop", "SessionEnd") and start_ns:
        dur = 0.0
        if end_ns:
            dur = (int(end_ns) - int(start_ns)) / 1e6
        session_span_details.setdefault(session_id, []).append({
            "t": int(start_ns),
            "tool": tool_name or "",
            "dur": round(dur, 1),
            "ok": True,
            "event": event,
        })

    tokens = _span_usage_tokens(attrs)
    input_tok, output_tok = tokens["input"], tokens["output"]
    cache_create_tok, cache_read_tok = tokens["cache_creation"], tokens["cache_read"]
    agent_name = telemetry_agent_name(attrs)
    defer_usage = codex_usage is not None and agent_name == "codex" and bool(session_id)
    if defer_usage:
        if any(tokens.values()):
            codex_usage.add(session_id, span, attrs, usage_origin)
    else:
        _record_usage(
            tokens, attrs, session_id, token_totals, session_tokens, session_pricing_tokens,
        )

    # Conversation events for session browser
    if session_conversation is not None and session_id and event:
        conv_event: dict | None = None
        _ts_ms = int(int(start_ns)) // 1_000_000 if start_ns else 0
        if event == "SessionStart":
            conv_event = {"type": "session_start", "ts": _ts_ms}
        elif event == "UserPromptSubmit":
            preview = str(attrs.get("gen_ai.client.prompt", ""))[:200]
            conv_event = {"type": "prompt", "ts": _ts_ms, "preview": preview}
        elif event == "Stop":
            preview = str(attrs.get("gen_ai.client.output", ""))[:200]
            conv_event = {
                "type": "response", "ts": _ts_ms,
                "preview": preview,
                "model": model or "",
                "input_tokens": input_tok, "output_tokens": output_tok,
                "cache_read_tokens": cache_read_tok,
            }
        elif event == "PreToolUse":
            preview = str(attrs.get("gen_ai.client.tool.input", ""))[:200]
            conv_event = {
                "type": "tool_call",
                "ts": _ts_ms,
                "tool_name": tool_name or "",
                "preview": preview,
                "file_path": _extract_file_path(attrs),
            }
        elif event in ("PostToolUse", "PostToolUseFailure", "AfterShellExecution"):
            dur = 0.0
            if start_ns and end_ns:
                dur = (int(end_ns) - int(start_ns)) / 1e6
            conv_event = {
                "type": "tool_result", "ts": _ts_ms,
                "tool_name": tool_name or "", "success": failure is None,
                "duration_ms": round(dur, 1),
            }
        elif event == "SubagentStart":
            conv_event = {"type": "subagent_start", "ts": _ts_ms, "subagent_type": str(subagent_type or "unknown")}
        elif event == "SubagentStop":
            conv_event = {"type": "subagent_stop", "ts": _ts_ms, "subagent_type": str(subagent_type or "unknown")}
        elif event == "SessionEnd":
            conv_event = {"type": "session_end", "ts": _ts_ms}
        elif event in ("BeforeMCPExecution", "AfterMCPExecution"):
            conv_event = {
                "type": "mcp_call" if event == "BeforeMCPExecution" else "mcp_result",
                "ts": _ts_ms, "tool_name": mcp_tool,
                "server": _shorten_mcp_server(mcp_server) if mcp_server else "",
            }
            if event == "AfterMCPExecution":
                conv_event["success"] = failure is None
        if conv_event is not None:
            session_conversation.setdefault(session_id, []).append(conv_event)

    # Per-agent (IDE) stats
    if agent_name not in agents:
        agents[agent_name] = AgentStats(name=agent_name)
    ag = agents[agent_name]
    ag.total_events += 1
    if event:
        ag.events_by_type[event] += 1
    if model:
        ag.models_by_count[model] += 1
    if tool_name:
        ag.tools_by_count[tool_name] += 1
    if mcp_server:
        ag.mcp_servers[_shorten_mcp_server(mcp_server)] += 1
    ag.subagent_types.update(delegation_delta["SubagentStart"])
    ag.subagent_types += Counter()
    if delegation and not is_subagent_start:
        ag.events_by_type["SubagentStart"] += sum(delegation_delta["SubagentStart"].values())
    if session_id:
        ag.sessions_seen.add(session_id)
    if tool_name and start_ns and end_ns:
        duration_ms = (int(end_ns) - int(start_ns)) / 1e6
        if duration_ms >= 0:
            ag.tool_durations_ms.setdefault(tool_name, []).append(duration_ms)
    if not defer_usage:
        ag.total_input_tokens += input_tok
        ag.total_output_tokens += output_tok
        ag.total_cache_creation_tokens += cache_create_tok
        ag.total_cache_read_tokens += cache_read_tok


def analyze_telemetry(
    sessions_dir: Path,
    spans_dir: Path,
    otlp_traces_file: Path | None = None,
    since: datetime | None = None,
) -> TelemetryStats:
    from reflect.config import load_model_aliases
    from reflect.insights import compute_session_quality
    from reflect.parsing import (
        _canonical_otlp_traces_path,
        _enrich_missing_session_models_from_logs,
        _extract_session_id,
        _infer_otlp_logs_file,
        _iter_codex_log_spans,
        _load_json_lines,
        _load_otlp_logs,
        _load_otlp_traces,
        _load_rich_session_spans,
        _load_session_model_hints,
        _materialize_local_otlp_traces,
    )
    from reflect.pricing import calculate_cost, load_pricing_table

    session_files = sorted(sessions_dir.glob("*.json")) if sessions_dir.exists() else []
    span_files = sorted(spans_dir.glob("*.jsonl")) if spans_dir.exists() else []
    materialized_local_otlp: Path | None = None
    if (
        sessions_dir == _default_sessions_dir()
        and spans_dir == _default_spans_dir()
        and (
            otlp_traces_file is None
            or otlp_traces_file == _canonical_otlp_traces_path()
            or not otlp_traces_file.exists()
        )
    ):
        materialized_local_otlp = _materialize_local_otlp_traces(sessions_dir, spans_dir)
        if materialized_local_otlp is not None:
            otlp_traces_file = materialized_local_otlp
    # Always discover rich session files for session_source mapping
    # (needed for "Load full transcript" in the web UI)
    _load_rich_for_source_map = (sessions_dir == _default_sessions_dir())

    # Only process rich session SPANS when no other data sources exist
    use_rich_sessions = (
        _load_rich_for_source_map
        and not span_files
        and not (otlp_traces_file and otlp_traces_file.exists())
    )

    events_by_type: Counter[str] = Counter()
    events_by_file: dict[str, int] = {}
    models: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    subagent_types: Counter[str] = Counter()
    mcp_servers: Counter[str] = Counter()
    sessions_seen: set[str] = set()
    session_events: dict[str, int] = {}
    session_models: dict[str, Counter] = {}
    session_first_ts: dict[str, int] = {}
    timestamps_ns: list[int] = []
    tool_durations_ms: dict[str, list[float]] = {}
    activity_by_day: Counter[str] = Counter()
    activity_by_hour: Counter[int] = Counter()
    model_by_day: dict[str, Counter] = {}
    shell_commands: Counter[str] = Counter()
    session_shell_commands: dict[str, Counter] = {}
    agents: dict[str, AgentStats] = {}
    session_tool_seq: dict[str, list] = {}
    session_span_details: dict[str, list] = {}
    token_totals: dict[str, int] = {"input": 0, "output": 0, "cache_creation": 0, "cache_read": 0}
    session_tokens: dict[str, dict] = {}
    session_pricing_tokens: _PricingTokens = {}
    codex_usage = _CodexUsageLedger()
    mcp_server_before: Counter[str] = Counter()
    mcp_server_after: Counter[str] = Counter()
    subagent_stops_by_type: Counter[str] = Counter()
    session_conversation: dict[str, list[dict]] = {}
    session_source: dict[str, tuple[str, str]] = {}
    sessions_with_telemetry: set[str] = set()
    total_events = 0
    since_ns: int = int(since.timestamp() * 1_000_000_000) if since else 0

    proc_args = (
        events_by_type, models, tools, mcp_servers,
        subagent_types, sessions_seen, timestamps_ns,
        tool_durations_ms, activity_by_day, activity_by_hour, model_by_day,
        session_events, session_models, session_first_ts,
        shell_commands, session_shell_commands, agents, session_tool_seq, session_span_details,
        token_totals, session_tokens,
        mcp_server_before, mcp_server_after, subagent_stops_by_type,
    )
    proc_kwargs = {"session_conversation": session_conversation, "seen_shell_calls": set(),
                   "subagent_tracker": SubagentTracker(), "session_pricing_tokens": session_pricing_tokens,
                   "codex_usage": codex_usage}

    # Source 1: Legacy JSONL span files
    if materialized_local_otlp is None:
        for span_file in span_files:
            file_events = 0
            for span in _load_json_lines(span_file):
                ts = span.get("start_time_ns", 0)
                if since_ns and ts and int(ts) < since_ns:
                    continue
                sid = _extract_session_id(span.get("attributes") or {})
                if sid:
                    sessions_with_telemetry.add(sid)
                _process_span(span, *proc_args, **proc_kwargs)
                file_events += 1

            events_by_file[span_file.name] = file_events
            total_events += file_events

    # Source 2: OTLP JSON from collector file exporter
    if otlp_traces_file and otlp_traces_file.exists():
        # A synthesized OTLP file only counts as real telemetry when it came from
        # existing span files or from a non-default explicit input, not when it was
        # materialized solely from native local session stores.
        otlp_from_external_source = (
            materialized_local_otlp is None
            or bool(span_files)
            or sessions_dir != _default_sessions_dir()
        )
        file_events = 0
        for span in _load_otlp_traces(otlp_traces_file, since_ns=since_ns):
            if otlp_from_external_source:
                sid = _extract_session_id(span.get("attributes") or {})
                if sid:
                    sessions_with_telemetry.add(sid)
            _process_span(span, *proc_args, **proc_kwargs)
            file_events += 1

        events_by_file[otlp_traces_file.name] = file_events
        total_events += file_events

        if otlp_from_external_source:
            otlp_logs_file = _infer_otlp_logs_file(otlp_traces_file)
            if otlp_logs_file and otlp_logs_file.exists():
                loaded_log_records = list(_load_otlp_logs(otlp_logs_file))
                codex_events = 0
                for span in _iter_codex_log_spans(loaded_log_records, since_ns=since_ns):
                    sid = _extract_session_id(span.get("attributes") or {})
                    if sid:
                        sessions_with_telemetry.add(sid)
                    _process_span(span, *proc_args, **proc_kwargs, usage_origin="logs")
                    codex_events += 1
                if codex_events:
                    events_by_file[f"{otlp_logs_file.name}:codex"] = codex_events
                    total_events += codex_events

                for record in loaded_log_records:
                    ts_ns = int(record.get("time_ns", 0) or record.get("observed_time_ns", 0) or 0)
                    if since_ns and ts_ns and ts_ns < since_ns:
                        continue
                    sid = _extract_session_id(record.get("attributes") or {})
                    if sid:
                        sessions_with_telemetry.add(sid)

    # Source 3: Rich local agent session stores (session-first fallback)
    if use_rich_sessions and materialized_local_otlp is None:
        rich_spans, rich_counts, rich_source_map = _load_rich_session_spans()
        filtered_count = 0
        for span in rich_spans:
            ts = span.get("start_time_ns", 0)
            if since_ns and ts and int(ts) < since_ns:
                continue
            _process_span(span, *proc_args, **proc_kwargs)
            filtered_count += 1
        events_by_file.update(rich_counts)
        total_events += filtered_count
        session_source.update(rich_source_map)

    # Source 3b: Load rich session spans for agents not covered by OTLP/local spans
    # (e.g. Copilot sessions that only exist in native files, not in local_spans)
    # Also populates session_source for "Load full transcript" in the web UI.
    # For sessions already in sessions_seen, still merge token data to fill gaps left by OTLP.
    if _load_rich_for_source_map and not use_rich_sessions:
        rich_spans, rich_counts, rich_source_map = _load_rich_session_spans()
        session_source.update(rich_source_map)
        # Snapshot which sessions already have OTLP token data — don't double-count those.
        otlp_token_sessions = set(session_tokens.keys())
        filtered_count = 0
        for span in rich_spans:
            attrs = span.get("attributes") or {}
            sid = _extract_session_id(attrs)
            ts = span.get("start_time_ns", 0)
            event = attrs.get("gen_ai.client.hook.event") or ""
            agent_name = attrs.get("gen_ai.client.name") or attrs.get("ide.name") or attrs.get("service.name") or ""
            tool_name = attrs.get("gen_ai.client.tool_name") or attrs.get("gen_ai.client.mcp_tool") or ""
            mcp_server = attrs.get("gen_ai.client.mcp_server") or ""
            if since_ns and ts and int(ts) < since_ns:
                continue
            if sid and sid in sessions_seen:
                if agent_name == "codex":
                    if any(_span_usage_tokens(attrs).values()):
                        codex_usage.add(sid, span, attrs, "native")
                    continue
                # Copilot/Gemini native session stores often carry richer tool lifecycle
                # data than the OTLP session shell events currently exported. Merge those
                # activity spans even for sessions already discovered via OTLP so graphs
                # and per-agent tool stats are not left empty.
                merge_native_activity = (
                    agent_name in {"copilot", "gemini"}
                    and (
                        bool(tool_name)
                        or bool(mcp_server)
                        or event in {
                            "PreToolUse",
                            "PostToolUse",
                            "PostToolUseFailure",
                            "BeforeMCPExecution",
                            "AfterMCPExecution",
                        }
                    )
                )
                if merge_native_activity:
                    _process_span(span, *proc_args, **proc_kwargs)
                    filtered_count += 1
                    continue
                # Session already covered by OTLP/local spans — merge token data only
                # if OTLP didn't already provide token data for this session.
                if sid not in otlp_token_sessions:
                    _record_usage(
                        _span_usage_tokens(attrs), attrs, sid, token_totals, session_tokens, session_pricing_tokens,
                    )
                continue
            _process_span(span, *proc_args, **proc_kwargs)
            filtered_count += 1
        if filtered_count:
            events_by_file.update(rich_counts)
            total_events += filtered_count

    for sid, attrs in codex_usage.accepted():
        tokens = _span_usage_tokens(attrs)
        _record_usage(tokens, attrs, sid, token_totals, session_tokens, session_pricing_tokens)
        agent = agents.setdefault("codex", AgentStats(name="codex"))
        agent.sessions_seen.add(sid)
        agent.total_input_tokens += tokens["input"]
        agent.total_output_tokens += tokens["output"]
        agent.total_cache_creation_tokens += tokens["cache_creation"]
        agent.total_cache_read_tokens += tokens["cache_read"]

    _enrich_missing_session_models_from_logs(
        _infer_otlp_logs_file(otlp_traces_file),
        sessions_seen,
        session_models,
    )
    session_model_hints = _load_session_model_hints(session_files)
    for session_id, model in session_model_hints.items():
        if session_id in sessions_seen and not session_models.get(session_id):
            session_models[session_id] = Counter({model: 1})

    # Date range from timestamps
    first_ts = last_ts = ""
    days_active = 0
    if timestamps_ns:
        min_ts = min(timestamps_ns)
        max_ts = max(timestamps_ns)
        min_dt = datetime.fromtimestamp(min_ts / 1e9, tz=UTC)
        max_dt = datetime.fromtimestamp(max_ts / 1e9, tz=UTC)
        first_ts = min_dt.strftime("%Y-%m-%d %H:%M UTC")
        last_ts = max_dt.strftime("%Y-%m-%d %H:%M UTC")
        unique_days = {datetime.fromtimestamp(t / 1e9, tz=UTC).date() for t in timestamps_ns}
        days_active = len(unique_days)

    # Aggregate recovery stats
    session_recovered_failures: dict[str, int] = {}
    for sid, spans in session_span_details.items():
        recovered = 0
        last_failed = False
        for s in spans:
            if s["event"] == "PostToolUseFailure":
                last_failed = True
            elif last_failed and s["ok"] and s["event"] == "PostToolUse":
                recovered += 1
                last_failed = False
            elif s["ok"]:
                last_failed = False
        if recovered:
            session_recovered_failures[sid] = recovered

    # Cold-start quality scores (no profile yet — will be recomputed below)
    session_quality_scores: dict[str, float] = {}
    session_goal_completed: dict[str, bool] = {}
    for sid in sessions_seen:
        spans = session_span_details.get(sid, [])
        tokens = session_tokens.get(sid, {})
        score = compute_session_quality(sid, spans, tokens)
        session_quality_scores[sid] = score
        session_goal_completed[sid] = any(
            s.get("event") in ("Stop", "SubagentStop", "SessionEnd") for s in spans
        )

    result = TelemetryStats(
        session_files=len(session_files),
        span_files=len(span_files),
        total_events=total_events,
        events_by_type=events_by_type,
        events_by_file=events_by_file,
        models_by_count=models,
        tools_by_count=tools,
        subagent_types=subagent_types,
        mcp_servers=mcp_servers,
        sessions_seen=sessions_seen,
        session_events=session_events,
        session_models=session_models,
        session_first_ts=session_first_ts,
        tool_durations_ms=tool_durations_ms,
        activity_by_day=activity_by_day,
        activity_by_hour=activity_by_hour,
        model_by_day=model_by_day,
        shell_commands=shell_commands,
        session_shell_commands=session_shell_commands,
        agents=agents,
        session_tool_seq=session_tool_seq,
        session_span_details=session_span_details,
        first_event_ts=first_ts,
        last_event_ts=last_ts,
        days_active=days_active,
        total_input_tokens=token_totals["input"],
        total_output_tokens=token_totals["output"],
        total_cache_creation_tokens=token_totals["cache_creation"],
        total_cache_read_tokens=token_totals["cache_read"],
        session_tokens=session_tokens,
        mcp_server_before=mcp_server_before,
        mcp_server_after=mcp_server_after,
        subagent_stops_by_type=subagent_stops_by_type,
        session_quality_scores=session_quality_scores,
        session_goal_completed=session_goal_completed,
        session_recovered_failures=session_recovered_failures,
        session_conversation={
            sid: sorted(evts, key=lambda e: e.get("ts", 0))
            for sid, evts in session_conversation.items()
        },
        session_source=session_source,
        sessions_with_telemetry=sessions_with_telemetry,
    )

    # Cost derivation (best-effort): derive per-session/model/agent USD estimates
    # from token usage + resolved session model routing.
    if result.sessions_seen:
        aliases = load_model_aliases()
        pricing_table = load_pricing_table()
        result.pricing_source = pricing_table.source
        result.pricing_unit = pricing_table.pricing_unit
        copilot = result.agents.get("copilot")
        for sid in result.sessions_seen:
            token_row = result.session_tokens.get(sid, {})
            model_counter = result.session_models.get(sid, Counter())
            primary_model = model_counter.most_common(1)[0][0] if model_counter else ""
            groups = session_pricing_tokens.get(sid) or {(primary_model, "", False): token_row}
            costs = []
            for (observed_model, tier, unknown_cache_write_ttl), usage in groups.items():
                model = observed_model or primary_model
                breakdown = calculate_cost(
                    usage, model, pricing_table, aliases=aliases, service_tier=tier,
                    unknown_rate_buckets=frozenset({"cache_creation"}) if unknown_cache_write_ttl else frozenset(),
                )
                costs.append(breakdown)
                if model:
                    result.model_costs[model] += breakdown.total_cost_usd
                    result.model_costs_usd[model] += breakdown.total_cost_usd
            resolutions = {cost.resolution for cost in costs}
            model_keys = {resolution.matched_model_key for resolution in resolutions}
            sources = {resolution.source for resolution in resolutions}
            cost_values = {
                f"{kind}_cost_usd": sum(getattr(cost, f"{kind}_cost_usd") for cost in costs)
                for kind in ("input", "output", "cache_creation", "cache_read", "total")
            }
            pricing_source = next(iter(sources)) if len(sources) == 1 else "mixed"
            if copilot and sid in copilot.sessions_seen and cost_values["total_cost_usd"] > 0:
                pricing_source = "partial"
            result.session_costs[sid] = {
                "model": primary_model,
                **cost_values,
                "pricing_source": pricing_source,
                "pricing_model_key": next(iter(model_keys)) if len(model_keys) == 1 else "",
                "pricing_confidence": min(resolution.confidence for resolution in resolutions),
                "pricing_unit": pricing_table.pricing_unit,
            }
            for attr, value in cost_values.items():
                setattr(result, attr, getattr(result, attr) + value)
                legacy_attr = attr.removesuffix("_usd")
                setattr(result, legacy_attr, getattr(result, legacy_attr) + value)

    for agent in result.agents.values():
        cost_total = 0.0
        for sid in agent.sessions_seen:
            cost_total += float((result.session_costs.get(sid) or {}).get("total_cost_usd") or 0.0)
        agent.total_cost = cost_total
        agent.total_cost_usd = cost_total

    # Recompute quality scores with distribution awareness and update agent aggregates
    from reflect.insights import recompute_quality_scores
    recompute_quality_scores(result)

    return result
