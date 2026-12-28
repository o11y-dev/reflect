from __future__ import annotations

import hashlib
import json as _json_stdlib
import os
import re
import sqlite3
import tomllib
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from reflect.agent_capabilities import get_agent_capability
from reflect.context_artifacts import codex_context_exposures
from reflect.opencode_store import (
    OpenCodeMessageRecord,
    OpenCodeSessionRecord,
    OpenCodeSessionStore,
    opencode_database_path,
    opencode_tool_success,
)
from reflect.raw_segments import readable_segment_paths
from reflect.store.mcp import DEFAULT_MCP_CLASSIFIER, qualify_mcp_tool_name
from reflect.store.provenance import (
    is_codex_otel_service,
    telemetry_session_id,
    unassigned_codex_classification,
)
from reflect.utils import (
    _flatten_text_content,
    _json_dumps,
    _json_loads,
    _load_json_lines,
    jsonl_source_path,
    logger,
    open_jsonl_bytes,
)

REFLECT_HOME = Path(os.environ.get("REFLECT_HOME", Path.home() / ".reflect"))
HOOK_HOME = Path(os.environ.get("IDE_OTEL_HOOK_HOME", Path.home() / ".local" / "share" / "opentelemetry-hooks"))


def _default_source_dir(name: str) -> Path:
    """Resolve one local telemetry directory from the configured Reflect home."""
    reflect_path = REFLECT_HOME / "state" / name
    if reflect_path.is_dir() or Path.home() / ".reflect" != REFLECT_HOME:
        return reflect_path
    return HOOK_HOME / ".state" / name


def _default_sessions_dir() -> Path:
    return _default_source_dir("sessions")


def _default_spans_dir() -> Path:
    return _default_source_dir("local_spans")


def _flatten_otlp_attributes(otlp_attrs: list[dict]) -> dict:
    """Convert OTLP attribute list to flat dict.

    OTLP format: [{"key": "k", "value": {"stringValue": "v"}}, ...]
    Output:      {"k": "v", ...}
    """
    flat: dict = {}
    for attr in otlp_attrs:
        key = attr.get("key", "")
        value_obj = attr.get("value", {})
        if "stringValue" in value_obj:
            flat[key] = value_obj["stringValue"]
        elif "intValue" in value_obj:
            flat[key] = int(value_obj["intValue"])
        elif "doubleValue" in value_obj:
            flat[key] = value_obj["doubleValue"]
        elif "boolValue" in value_obj:
            flat[key] = value_obj["boolValue"]
        elif "arrayValue" in value_obj:
            flat[key] = value_obj["arrayValue"]
    return flat


def _iter_jsonl_bytes(
    file_path: Path,
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
) -> Iterable[bytes]:
    """Yield JSONL records from a stable byte range.

    The caller bounds active files at the last complete JSON record so a writer
    cannot make ingestion checkpoint a partial final record.
    """
    with file_path.open("rb") as handle:
        handle.seek(max(0, start_offset))
        while True:
            if end_offset is None:
                raw_line = handle.readline()
            else:
                remaining = end_offset - handle.tell()
                if remaining <= 0:
                    break
                raw_line = handle.readline(remaining)
                if (
                    raw_line
                    and not raw_line.endswith(b"\n")
                    and handle.tell() != end_offset
                ):
                    break
            if not raw_line:
                break
            yield raw_line


def _load_otlp_traces(
    file_path: Path,
    since_ns: int = 0,
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
) -> Iterable[dict]:
    """Load spans from an OTLP JSON file (collector file exporter format).

    Flattens the nested resourceSpans → scopeSpans → spans structure
    into flat span dicts with a plain 'attributes' dict, matching the
    format that analyze_telemetry expects.

    When *since_ns* is set, spans older than the cutoff are skipped
    **before** attribute flattening for performance.
    """
    for raw_line in _iter_jsonl_bytes(
        file_path,
        start_offset=start_offset,
        end_offset=end_offset,
    ):
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = _json_loads(line)
        except (ValueError, _json_stdlib.JSONDecodeError):
            continue

        for resource_span in payload.get("resourceSpans", []):
            resource_attrs = _flatten_otlp_attributes(
                resource_span.get("resource", {}).get("attributes", [])
            )
            for scope_span in resource_span.get("scopeSpans", []):
                for span in scope_span.get("spans", []):
                    start_ns = int(span.get("startTimeUnixNano", 0))
                    if since_ns and start_ns and start_ns < since_ns:
                        continue
                    flat_span = {
                        "name": span.get("name", ""),
                        "traceId": span.get("traceId", ""),
                        "spanId": span.get("spanId", ""),
                        "parentSpanId": span.get("parentSpanId", ""),
                        "start_time_ns": start_ns,
                        "end_time_ns": int(span.get("endTimeUnixNano", 0)),
                        "attributes": {
                            **resource_attrs,
                            **_flatten_otlp_attributes(span.get("attributes", [])),
                        },
                    }
                    if _is_codex_runtime_internal_span(flat_span):
                        flat_span["attributes"][
                            "reflect.telemetry.classification"
                        ] = "runtime_internal"
                    yield flat_span


def _is_codex_runtime_internal_span(span: dict) -> bool:
    """Return true for native Codex spans without session semantics.

    Codex emits useful session/model/tool records as OTLP logs today. Its trace
    stream is dominated by Rust HTTP/runtime internals (`h2`, `hyper`, etc.)
    under `codex_cli_rs` / `codex-app-server` / `Codex Desktop`. Classify these
    spans at the source boundary so bounded raw segments can be checkpointed and
    rotated without materializing runtime noise in canonical SQLite evidence.
    """
    return unassigned_codex_classification(span.get("attributes") or {}) == "runtime_internal"


def _load_otlp_logs(
    file_path: Path,
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
) -> Iterable[dict]:
    """Load log records from an OTLP JSON logs file."""
    for raw_line in _iter_jsonl_bytes(
        file_path,
        start_offset=start_offset,
        end_offset=end_offset,
    ):
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = _json_loads(line)
        except _json_stdlib.JSONDecodeError:
            continue

        for resource_log in payload.get("resourceLogs", []):
            resource_attrs = _flatten_otlp_attributes(
                resource_log.get("resource", {}).get("attributes", [])
            )
            for scope_log in resource_log.get("scopeLogs", []):
                for record in scope_log.get("logRecords", []):
                    body = record.get("body", {})
                    body_value = None
                    if isinstance(body, dict) and body:
                        body_value = next(iter(body.values()))
                    yield {
                        "time_ns": int(record.get("timeUnixNano", 0)),
                        "observed_time_ns": int(record.get("observedTimeUnixNano", 0) or 0),
                        "severity_text": record.get("severityText", ""),
                        "severity_number": int(record.get("severityNumber", 0) or 0),
                        "trace_id": record.get("traceId", ""),
                        "span_id": record.get("spanId", ""),
                        "body": body_value,
                        "attributes": {
                            **resource_attrs,
                            **_flatten_otlp_attributes(record.get("attributes", [])),
                        },
                    }


def _coerce_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _coerce_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _usage_attrs_from_token_count(info: dict) -> dict[str, int]:
    usage = info.get("last_token_usage") or {}
    if not isinstance(usage, dict):
        return {}
    input_tokens = _coerce_int(usage.get("input_tokens"))
    cached_tokens = _coerce_int(usage.get("cached_input_tokens"))
    cache_write_tokens = _coerce_int(usage.get("cache_write_input_tokens"))
    output_tokens = _coerce_int(usage.get("output_tokens"))
    reasoning_tokens = _coerce_int(usage.get("reasoning_output_tokens"))
    attrs: dict[str, int] = {}
    if "input_tokens" in usage and "cached_input_tokens" in usage and input_tokens >= cached_tokens + cache_write_tokens:
        attrs["gen_ai.usage.input_tokens"] = input_tokens - cached_tokens - cache_write_tokens
        attrs["gen_ai.usage.cache_read.input_tokens"] = cached_tokens
    if "cache_write_input_tokens" in usage:
        attrs["gen_ai.usage.cache_creation.input_tokens"] = cache_write_tokens
    if "output_tokens" in usage:
        attrs["gen_ai.usage.output_tokens"] = output_tokens
    if "reasoning_output_tokens" in usage:
        attrs["gen_ai.usage.reasoning_output_tokens"] = reasoning_tokens
    return attrs


def _native_tool_result_metadata(output: object) -> dict:
    """Decode only the execution envelope, never arbitrary stdout/application JSON."""
    value = output
    if (isinstance(value, list) and len(value) == 1
            and isinstance(value[0], dict)
            and str(value[0].get("text") or "").startswith("Script running with cell ID ")):
        value = value[0]["text"]
    if (isinstance(value, list) and len(value) == 2
            and all(isinstance(block, dict) for block in value)
            and str(value[0].get("text") or "").startswith("Script completed\nWall time ")):
        try:
            candidate = _json_loads(value[1].get("text") or "")
        except (ValueError, TypeError):
            candidate = None
        if isinstance(candidate, dict) and {"chunk_id", "wall_time_seconds", "output"} <= candidate.keys():
            value = candidate
    if isinstance(value, str):
        # These are outer harness status lines. Never inspect application
        # stdout after Final output for process/cell lifecycle evidence.
        if re.match(r"\AScript running with cell ID \S+(?:\s|$)", value):
            return {"reflect.tool.terminal": False}
        try:
            value = _json_loads(value)
        except (ValueError, TypeError):
            value = None
        # Codex's native exec envelope places status before the Final output.
        if value is None and isinstance(output, str) and output.startswith("Chunk ID:"):
            header = output.split("Final output:", 1)[0]
            if re.search(r"^Process running with session ID \S+\s*$", header, re.MULTILINE):
                return {"reflect.tool.terminal": False}
            match = re.search(r"^Process exited with code (-?\d+)\s*$", header, re.MULTILINE)
            if match:
                return {"process.exit.code": int(match.group(1)), "reflect.tool.terminal": True}
    if isinstance(value, dict) and "output" in value:
        code = value.get("exit_code")
        if isinstance(code, int) and not isinstance(code, bool):
            return {"process.exit.code": code, "reflect.tool.terminal": True}
        if value.get("session_id") is not None:
            return {"reflect.tool.terminal": False}
    return {"reflect.tool.terminal": True}


def _first_attr(attrs: dict, *names: str) -> str:
    for name in names:
        value = attrs.get(name)
        if value not in (None, ""):
            return str(value)
    return ""


def _load_codex_default_model() -> str:
    config_path = _configured_agent_home("codex") / "config.toml"
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    model = data.get("model")
    return model.strip() if isinstance(model, str) else ""


def _iter_codex_log_spans(records: Iterable[dict], since_ns: int = 0) -> Iterable[dict]:
    """Normalize native Codex OTLP log records into Reflect hook-like spans."""
    active_tools: dict[tuple[str, str], dict] = {}
    for index, record in enumerate(records):
        attrs = record.get("attributes") or {}
        service = str(attrs.get("service.name") or "")
        if not is_codex_otel_service(service):
            continue

        event_name = str(attrs.get("event.name") or "")
        if not event_name.startswith("codex."):
            continue

        session_id = str(attrs.get("conversation.id") or "").strip()
        if not session_id:
            continue

        ts_ns = _parse_timestamp_to_ns(attrs.get("event.timestamp")) or int(
            record.get("time_ns", 0) or record.get("observed_time_ns", 0) or 0
        )
        if since_ns and ts_ns and ts_ns < since_ns:
            continue

        trace_id = _stable_hex_id("codex", session_id, length=32)
        base_attrs = {
            "gen_ai.client.name": "codex",
            "gen_ai.provider.name": "openai",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "service.name": service,
            "reflect.telemetry.origin": "native_otlp_log",
            "reflect.native.event_name": event_name,
            "reflect.time.provenance": "observed" if ts_ns else "unavailable",
        }
        turn_id = attrs.get("turn.id") or attrs.get("turn_id")
        if turn_id:
            base_attrs["gen_ai.client.turn_id"] = str(turn_id)
        model = str(attrs.get("slug") or attrs.get("model") or "").strip()
        if model:
            base_attrs["gen_ai.request.model"] = model

        if event_name == "codex.conversation_starts":
            yield _make_flat_span(
                "gen_ai.client.hook.SessionStart",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "SessionStart",
                },
                trace_id,
                f"{index}:conversation_starts",
            )
        elif event_name == "codex.user_prompt":
            yield _make_flat_span(
                "gen_ai.client.hook.UserPromptSubmit",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "UserPromptSubmit",
                    "gen_ai.client.prompt": str(attrs.get("prompt") or ""),
                },
                trace_id,
                f"{index}:user_prompt",
            )
        elif event_name == "codex.tool_decision":
            tool_name = str(attrs.get("tool_name") or "")
            call_id = str(attrs.get("call_id") or f"{index}")
            active_tools[(session_id, call_id)] = {
                "start_ns": ts_ns,
                "tool_name": tool_name,
            }
            yield _make_flat_span(
                "gen_ai.client.hook.PreToolUse",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "PreToolUse",
                    "gen_ai.client.tool_name": tool_name,
                    "gen_ai.client.tool_use_id": call_id,
                    "gen_ai.client.tool.input": _json_dumps(
                        {
                            "decision": attrs.get("decision", ""),
                            "source": attrs.get("source", ""),
                        }
                    ),
                },
                trace_id,
                f"{index}:tool_decision:{call_id}",
            )
        elif event_name == "codex.tool_result":
            tool_name = str(attrs.get("tool_name") or "")
            call_id = str(attrs.get("call_id") or f"{index}")
            start_info = active_tools.pop((session_id, call_id), {})
            duration_ms = _coerce_int(attrs.get("duration_ms"))
            start_ns = max(ts_ns - duration_ms * 1_000_000, 0) if duration_ms else int(
                start_info.get("start_ns") or ts_ns
            )
            end_ns = max(ts_ns, start_ns)
            success = _coerce_bool(attrs.get("success"))
            hook_event = "PostToolUse" if success else "PostToolUseFailure"
            yield _make_flat_span(
                f"gen_ai.client.hook.{hook_event}",
                start_ns,
                end_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": hook_event,
                    "gen_ai.client.tool_name": tool_name or str(start_info.get("tool_name") or ""),
                    "gen_ai.client.tool_use_id": call_id,
                    "gen_ai.client.tool.input": str(attrs.get("arguments") or ""),
                },
                trace_id,
                f"{index}:tool_result:{call_id}",
            )
        elif event_name == "codex.sse_event" and attrs.get("event.kind") == "response.completed":
            input_tokens = _coerce_int(attrs.get("input_token_count"))
            cached_tokens = _coerce_int(attrs.get("cached_token_count"))
            output_tokens = _coerce_int(attrs.get("output_token_count"))
            for field in ("request", "response"):
                if value := _first_attr(attrs, f"gen_ai.{field}.id", f"{field}.id", f"{field}_id"):
                    base_attrs[f"gen_ai.{field}.id"] = value
            tier = attrs.get("service_tier")
            if isinstance(tier, str) and tier.strip():
                base_attrs["gen_ai.response.service_tier"] = tier.strip().lower()
            yield _make_flat_span(
                "gen_ai.client.hook.Usage",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "Usage",
                    "reflect.turn.terminal": False,
                    "reflect.usage.grain": "request",
                    "reflect.usage.input_semantics": "uncached",
                    **({"gen_ai.usage.input_tokens": input_tokens - cached_tokens, "gen_ai.usage.cache_read.input_tokens": cached_tokens} if "input_token_count" in attrs and "cached_token_count" in attrs and input_tokens >= cached_tokens else {}),
                    **({"gen_ai.usage.output_tokens": output_tokens} if "output_token_count" in attrs else {}),
                },
                trace_id,
                f"{index}:sse_response_completed",
            )


def _iter_claude_log_spans(records: Iterable[dict], since_ns: int = 0) -> Iterable[dict]:
    """Normalize native Claude Code OTLP log records into Reflect hook-like spans."""
    for index, record in enumerate(records):
        attrs = record.get("attributes") or {}
        service = str(attrs.get("service.name") or "")
        event_name = str(record.get("body") or attrs.get("event.name") or "")
        if service != "claude-code":
            continue
        if not event_name.startswith("claude_code."):
            event_name = f"claude_code.{event_name}"

        session_id = str(attrs.get("session.id") or attrs.get("gen_ai.client.session_id") or "").strip()
        if not session_id:
            continue

        ts_ns = _parse_timestamp_to_ns(attrs.get("event.timestamp")) or int(
            record.get("time_ns", 0) or record.get("observed_time_ns", 0) or 0
        )
        if since_ns and ts_ns and ts_ns < since_ns:
            continue

        trace_id = _stable_hex_id("claude", session_id, length=32)
        base_attrs = {
            "gen_ai.client.name": "claude",
            "gen_ai.system": "claude",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "service.name": service,
            "reflect.telemetry.origin": "native_otlp_log",
            "reflect.native.event_name": event_name,
            "reflect.time.provenance": "observed" if ts_ns else "unavailable",
        }
        if attrs.get("model"):
            base_attrs["gen_ai.request.model"] = str(attrs["model"])

        if event_name == "claude_code.user_prompt":
            yield _make_flat_span(
                "gen_ai.client.hook.UserPromptSubmit",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "UserPromptSubmit",
                    "gen_ai.client.prompt": str(attrs.get("prompt") or "[REDACTED]"),
                },
                trace_id,
                f"{index}:user_prompt",
            )
        elif event_name == "claude_code.api_request":
            duration_ms = _coerce_int(attrs.get("duration_ms"))
            start_ns = max(ts_ns - duration_ms * 1_000_000, 0) if duration_ms else ts_ns
            span_attrs = {
                **base_attrs,
                "gen_ai.client.hook.event": "Usage",
                "reflect.turn.terminal": False,
                "reflect.usage.grain": "request",
                "reflect.usage.input_semantics": "uncached",
                "gen_ai.client.status": "ok" if str(attrs.get("success") or "true").lower() != "false" else "error",
            }
            for key, target in {"input_tokens": "input_tokens", "output_tokens": "output_tokens", "cache_read_tokens": "cache_read.input_tokens", "cache_creation_tokens": "cache_creation.input_tokens"}.items():
                if key in attrs and attrs[key] is not None:
                    span_attrs[f"gen_ai.usage.{target}"] = _coerce_int(attrs[key])
            cost = attrs.get("cost_usd")
            if cost not in (None, ""):
                span_attrs["gen_ai.usage.cost_usd"] = str(cost)
            yield _make_flat_span(
                "gen_ai.client.hook.Usage",
                start_ns,
                ts_ns,
                span_attrs,
                trace_id,
                f"{index}:api_request",
            )


def _iter_gemini_log_spans(records: Iterable[dict], since_ns: int = 0) -> Iterable[dict]:
    """Normalize Gemini CLI OTLP log records into Reflect hook-like spans."""
    for index, record in enumerate(records):
        attrs = record.get("attributes") or {}
        if str(attrs.get("service.name") or "") != "gemini-cli":
            continue

        session_id = str(attrs.get("session.id") or attrs.get("gen_ai.client.session_id") or "").strip()
        if not session_id:
            continue

        ts_ns = _parse_timestamp_to_ns(attrs.get("event.timestamp")) or int(
            record.get("time_ns", 0) or record.get("observed_time_ns", 0) or 0
        )
        if since_ns and ts_ns and ts_ns < since_ns:
            continue

        event_name = str(attrs.get("event.name") or "")
        trace_id = _stable_hex_id("gemini", session_id, length=32)
        base_attrs = {
            "gen_ai.client.name": "gemini",
            "gen_ai.system": "google",
            "gen_ai.provider.name": "google",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "service.name": "gemini-cli",
            "reflect.telemetry.origin": "native_otlp_log",
        }

        model = str(
            attrs.get("gen_ai.request.model")
            or attrs.get("model")
            or attrs.get("model_name")
            or attrs.get("decision_model")
            or ""
        ).strip()
        if model:
            base_attrs["gen_ai.request.model"] = model

        if event_name == "gemini_cli.hook_call":
            hook_event = str(attrs.get("hook_event_name") or "").strip()
            if not hook_event:
                continue
            duration_ms = _coerce_int(attrs.get("duration_ms"))
            start_ns = max(ts_ns - duration_ms * 1_000_000, 0) if duration_ms else ts_ns
            status = "ok" if _coerce_bool(attrs.get("success")) else "error"
            span_attrs = {
                **base_attrs,
                "gen_ai.client.hook.event": hook_event,
                "gen_ai.client.status": status,
            }
            yield _make_flat_span(
                f"gen_ai.client.hook.{hook_event}",
                start_ns,
                ts_ns,
                span_attrs,
                trace_id,
                f"{index}:hook_call:{hook_event}",
            )
        elif event_name == "gemini_cli.user_prompt":
            yield _make_flat_span(
                "gen_ai.client.hook.UserPromptSubmit",
                ts_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "UserPromptSubmit",
                    "gen_ai.client.prompt": "[REDACTED]",
                },
                trace_id,
                f"{index}:user_prompt",
            )
        elif event_name == "gemini_cli.api_response":
            duration_ms = _coerce_int(attrs.get("duration_ms"))
            start_ns = max(ts_ns - duration_ms * 1_000_000, 0) if duration_ms else ts_ns
            yield _make_flat_span(
                "gen_ai.client.hook.Stop",
                start_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "Stop",
                    "gen_ai.client.status": "ok",
                    "gen_ai.usage.input_tokens": _coerce_int(attrs.get("input_token_count")),
                    "gen_ai.usage.output_tokens": _coerce_int(attrs.get("output_token_count")),
                    "gen_ai.usage.cache_read.input_tokens": _coerce_int(attrs.get("cached_content_token_count")),
                    "gen_ai.usage.reasoning_output_tokens": _coerce_int(attrs.get("thoughts_token_count")),
                },
                trace_id,
                f"{index}:api_response",
            )
        elif event_name == "gemini_cli.api_error":
            duration_ms = _coerce_int(attrs.get("duration_ms") or attrs.get("duration"))
            start_ns = max(ts_ns - duration_ms * 1_000_000, 0) if duration_ms else ts_ns
            yield _make_flat_span(
                "gen_ai.client.hook.Stop",
                start_ns,
                ts_ns,
                {
                    **base_attrs,
                    "gen_ai.client.hook.event": "Stop",
                    "gen_ai.client.status": "error",
                    "error.type": str(attrs.get("error.type") or ""),
                    "error.message": str(attrs.get("error.message") or attrs.get("error") or "")[:500],
                },
                trace_id,
                f"{index}:api_error",
            )


def _parse_timestamp_to_ns(value) -> int:
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        ivalue = int(value)
        return ivalue if ivalue > 10**15 else ivalue * 1_000_000
    if not isinstance(value, str):
        return 0
    text = value.strip()
    if not text:
        return 0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return int(datetime.fromisoformat(text).timestamp() * 1_000_000_000)
    except ValueError:
        return 0


def _stable_hex_id(*parts: str, length: int = 16) -> str:
    digest = hashlib.sha1("::".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return digest[:length]


def _make_flat_span(
    name: str,
    start_ns: int,
    end_ns: int,
    attributes: dict,
    trace_id: str,
    span_id_seed: str,
    parent_span_id: str = "",
) -> dict:
    return {
        "name": name,
        "traceId": trace_id,
        "spanId": _stable_hex_id(trace_id, span_id_seed, length=16),
        "parentSpanId": parent_span_id,
        "start_time_ns": start_ns,
        "end_time_ns": end_ns if end_ns >= start_ns else start_ns,
        "attributes": attributes,
    }


def _codex_content_text(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(part for part in parts if part)


def _codex_record_timestamp_ns(record: dict) -> int:
    return _parse_timestamp_to_ns(
        record.get("timestamp")
        or (record.get("payload") or {}).get("timestamp")
        or (record.get("payload") or {}).get("created_at")
    )


def _agent_tool_attrs(
    tool_name: str,
    tool_input: object,
    call_id: object | None = None,
) -> dict:
    attrs = {
        "gen_ai.client.tool_name": tool_name,
        "gen_ai.client.tool.input": tool_input if isinstance(tool_input, str) else _json_dumps(tool_input or {}),
    }
    normalized_call_id = str(call_id or "").strip()
    if normalized_call_id:
        attrs["gen_ai.client.tool_use_id"] = normalized_call_id
        attrs["gen_ai.tool.call.id"] = normalized_call_id
    identity = DEFAULT_MCP_CLASSIFIER.identify(attrs)
    if identity.server_name:
        attrs["gen_ai.client.mcp_server"] = identity.server_name
    if identity.tool_name:
        attrs["gen_ai.client.mcp_tool"] = identity.tool_name
    return attrs


def _configured_agent_home(agent: str) -> Path:
    capability = get_agent_capability(agent)
    if capability is None:
        raise ValueError(f"Unknown agent capability: {agent}")
    return capability.home()


def _discover_rich_session_files(*, homes: dict[str, Path] | None = None,
                               include_archived: bool = False) -> list[tuple[str, Path]]:
    candidates: list[tuple[str, Path]] = []
    sources = (
        ("codex", "sessions", "**/*.jsonl"),
        ("copilot", "session-state", "*/events.jsonl"),
        ("cursor", "projects", "**/agent-transcripts/**/*.jsonl"),
        ("claude", "projects", "**/*.jsonl"),
        ("gemini", "tmp", "**/chats/session-*.json"),
    )
    if include_archived:
        sources += (("codex", "archived_sessions", "**/*.jsonl"),)
    for agent, folder, pattern in sources:
        if homes is not None and agent not in homes:
            continue
        root = (homes[agent] if homes is not None else _configured_agent_home(agent)) / folder
        paths = list(root.glob(pattern))
        if agent == "codex":
            plain = set(paths)
            paths.extend(path for path in root.glob(pattern + ".zst") if jsonl_source_path(path) not in plain)
        candidates.extend((agent, path) for path in sorted(paths))

    opencode_db = (homes["opencode"] / "opencode.db" if homes is not None and "opencode" in homes else opencode_database_path())
    if (homes is None or "opencode" in homes) and opencode_db.is_file():
        candidates.append(("opencode", opencode_db))
    return candidates


def _native_session_path_matches_id(file_path: Path, session_id: str) -> bool:
    target = session_id.strip()
    if not target:
        return False
    stem = jsonl_source_path(file_path).stem
    return (
        target in file_path.parts
        or stem in {target, f"session-{target}", f"rollout-{target}"}
        or stem.endswith(f"-{target}")
    )


def _codex_session_identity(meta: dict, file_path: Path) -> tuple[str, str, dict]:
    session_id = str(meta.get("id") or jsonl_source_path(file_path).stem).removeprefix("rollout-")
    trace_id = _stable_hex_id("codex", session_id, length=32)
    base_attrs = {
        "gen_ai.client.name": "codex",
        "gen_ai.provider.name": "openai",
        "gen_ai.client.session_id": session_id,
        "session.id": session_id,
        "service.name": "codex",
    }
    codex_model = str(meta.get("model") or meta.get("last_known_model") or "").strip()
    if codex_model:
        base_attrs["gen_ai.request.model"] = codex_model
        base_attrs["gen_ai.request.model_source"] = "session_metadata"
    if meta.get("model_provider"):
        base_attrs["gen_ai.system"] = str(meta["model_provider"])
    if meta.get("cwd"):
        base_attrs["code.workspace.root"] = str(meta["cwd"])
    source = meta.get("source") or {}
    if isinstance(source, dict):
        subagent = source.get("subagent") or {}
        spawn = subagent.get("thread_spawn") or {} if isinstance(subagent, dict) else {}
        if isinstance(spawn, dict) and spawn.get("parent_thread_id"):
            base_attrs["source.subagent.thread_spawn.parent_thread_id"] = spawn["parent_thread_id"]
    return session_id, trace_id, base_attrs


def read_codex_parent_thread(file_path: Path) -> tuple[str, str] | None:
    """Read explicit parent identity from the native session header only."""
    try:
        with open_jsonl_bytes(file_path) as stream:
            record = _json_loads(stream.readline(1024 * 1024))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("type") != "session_meta":
        return None
    meta = record.get("payload")
    if not isinstance(meta, dict):
        return None
    source = meta.get("source")
    if not isinstance(source, dict) or not source.get("subagent"):
        return None
    child, parent = meta.get("id"), meta.get("parent_thread_id")
    if isinstance(child, str) and child.strip() and isinstance(parent, str) and parent.strip():
        return child.strip(), parent.strip()
    return None


CONTEXT_DECODER_VERSION = 4


def _iter_codex_context_spans(file_path: Path, *, start_offset: int = 0, end_offset: int | None = None, incomplete_tail: bool = False) -> Iterable[dict]:
    """Stream every native context envelope and receipt its declared source scope."""
    meta = next((r.get('payload') or {} for r in _load_json_lines(file_path)
                 if r.get('type') == 'session_meta'), {})
    _, trace_id, base_attrs = _codex_session_identity(meta, file_path)
    workspace_root = Path(str(meta['cwd'])) if meta.get('cwd') else None
    first_ts = last_ts = records = gaps = 0
    checkpoint = hashlib.sha256()
    with open_jsonl_bytes(file_path) as stream:
        stream.seek(start_offset)
        while end_offset is None or stream.tell()<end_offset:
            index = stream.tell()
            line = stream.readline()
            if not line:
                break
            checkpoint.update(line)
            if not line.strip():
                continue
            records += 1
            try:
                record = _json_loads(line)
            except (ValueError, UnicodeDecodeError):
                gaps += 1
                continue
            if not isinstance(record, dict):
                gaps += 1
                continue
            ts = _codex_record_timestamp_ns(record)
            if ts:
                first_ts = min(first_ts, ts) if first_ts else ts
                last_ts = max(last_ts, ts)
            payload = record.get('payload')
            if (record.get('type') != 'response_item' or not isinstance(payload, dict)
                    or payload.get('type') != 'message' or payload.get('role') not in {'user','system','developer'}):
                continue
            for exposure_index, exposure in enumerate(codex_context_exposures(
                    _codex_content_text(payload.get('content')), workspace_root=workspace_root)):
                yield _make_flat_span('gen_ai.client.context.exposure', ts, ts,
                    {**base_attrs, 'gen_ai.client.hook.event': 'ContextExposure',
                     'reflect.time.provenance':'observed' if ts else 'unavailable',
                     **exposure.as_memory_attributes()}, trace_id,
                    f'{index}:context:{exposure_index}:{exposure.artifact_id}')
    if not records:
        return
    def iso(ts: int) -> str | None:
        return datetime.fromtimestamp(ts / 1e9, UTC).isoformat() if ts else None

    yield _make_flat_span('gen_ai.client.context.coverage', last_ts, last_ts, {
        **base_attrs, 'gen_ai.client.hook.event': 'ContextCoverage',
        'reflect.context.coverage.scope': 'native_context_envelopes',
        'reflect.context.coverage.decoder_version': CONTEXT_DECODER_VERSION,
        'reflect.context.coverage.records': records,
        'reflect.context.coverage.checkpoint': checkpoint.hexdigest(),
        'reflect.context.coverage.state': 'partial' if gaps or incomplete_tail or not first_ts else 'complete_for_source',
        'reflect.context.coverage.source_suffix': f':bytes:{start_offset}',
        'reflect.context.coverage.started_at': iso(first_ts),
        'reflect.context.coverage.ended_at': iso(last_ts),
        'reflect.context.coverage.reason': f'Byte interval {start_offset}..{end_offset}; {gaps} malformed records; incomplete tail: {incomplete_tail}. Provider-hidden context is outside this scope.',
    }, trace_id, f'context:coverage:{start_offset}')


def _codex_file_change_attrs(item: object) -> Iterable[dict]:
    """Project explicit native file observations without parsing shell/diff text."""
    if not isinstance(item, dict) or item.get('type') != 'FileChange':
        return
    status, changes = item.get('status'), item.get('changes')
    if status not in ('completed', 'failed') or not isinstance(changes, dict):
        return
    for index, (path, change) in enumerate(changes.items()):
        if index >= 128:
            break
        if (not isinstance(path, str) or not path or len(path) > 4096
                or any(ord(char) < 32 for char in path) or not isinstance(change, dict)):
            continue
        kind = change.get('type')
        operation = {'add': 'write', 'update': 'edit', 'delete': 'delete'}.get(kind) if isinstance(kind, str) else None
        if operation is None:
            continue
        paths = [(path, operation)]
        destination = change.get('move_path')
        if destination is not None:
            if (operation != 'edit' or not isinstance(destination, str) or not destination
                    or len(destination) > 4096 or any(ord(char) < 32 for char in destination)):
                continue
            if destination != path:
                paths = [(path, 'delete'), (destination, 'write')]
        for observed_path, observed_operation in paths:
            yield {
                'gen_ai.client.hook.event': 'AfterFileEdit',
                'gen_ai.client.file_path': observed_path,
                'gen_ai.client.status': 'ok' if status == 'completed' else 'error',
                'reflect.file.operation': observed_operation,
                'reflect.file.evidence': 'native_item_completed',
                'reflect.native.file_change.call_id': str(item.get('id') or '')[:512],
            }


def _iter_codex_session_spans(file_path: Path) -> Iterable[dict]:
    meta = next((r.get("payload") or {} for r in _load_json_lines(file_path)
                 if r.get("type") == "session_meta"), {})
    _, trace_id, base_attrs = _codex_session_identity(meta, file_path)

    first_ts = 0
    last_ts = 0
    active_tools: dict[str, dict] = {}
    cumulative_usage: dict | None = None
    response_usage_ids: set[str] = set()
    service_tier = ""

    for index, record in enumerate(_load_json_lines(file_path)):
        ts_ns = _codex_record_timestamp_ns(record)
        if ts_ns:
            first_ts = ts_ns if not first_ts else min(first_ts, ts_ns)
            last_ts = max(last_ts, ts_ns)
        record_type = record.get("type")
        payload = record.get("payload") or {}

        if record_type == "event_msg" and payload.get("type") == "thread_settings_applied":
            settings = payload.get("thread_settings")
            if isinstance(settings, dict) and "service_tier" in settings:
                tier = settings["service_tier"]
                if tier is None:
                    service_tier = "default"
                else:
                    service_tier = tier.strip().lower() if isinstance(tier, str) else ""
            continue
        if record_type == "turn_context":
            if payload.get("turn_id"):
                base_attrs["gen_ai.client.turn_id"] = str(payload["turn_id"])
            if payload.get("model"):
                base_attrs["gen_ai.request.model"] = str(payload["model"])
                base_attrs["gen_ai.request.model_source"] = "turn_context"
            continue
        base_attrs["reflect.time.provenance"] = "observed" if ts_ns else "unavailable"
        base_attrs["reflect.native.record_id"] = f"codex:{index}"
        if record_type == 'event_msg' and payload.get('type') == 'item_completed':
            for file_index, file_attrs in enumerate(_codex_file_change_attrs(payload.get('item'))):
                # These are side-effect observations of the existing call, not
                # additional invocations or model exchanges. Do not carry model
                # fields into a source-owned file hook.
                observed_attrs = {key: value for key, value in base_attrs.items()
                                  if not key.startswith('gen_ai.request.')}
                yield _make_flat_span('gen_ai.client.hook.AfterFileEdit', ts_ns, ts_ns,
                    {**observed_attrs, **file_attrs}, trace_id, f'{index}:file_change:{file_index}')
            continue
        if record_type == "event_msg" and payload.get("type") in {"task_started", "turn_started"} and payload.get("turn_id"):
            base_attrs["gen_ai.client.turn_id"] = str(payload["turn_id"])
        if record_type == "event_msg" and payload.get("type") in {"task_complete", "task_completed", "turn_complete", "turn_completed"}:
            terminal_attrs = {
                **base_attrs, "gen_ai.client.hook.event": "Stop", "reflect.turn.terminal": True,
                **({"gen_ai.client.turn_id": str(payload["turn_id"])} if payload.get("turn_id") else {}),
            }
            error = payload.get("error")
            if error is not None:
                details = error if isinstance(error, dict) else {}
                terminal_attrs.update({
                    "gen_ai.client.status": "error",
                    "error.type": str(details.get("codex_error_info") or "CodexError")[:200],
                    "error.message": str(details.get("message") or _json_dumps(error))[:500],
                })
            yield _make_flat_span("gen_ai.client.hook.Stop", ts_ns, ts_ns,
                                  terminal_attrs, trace_id, f"{index}:terminal")
            continue

        if record_type == "response_item":
            item_type = payload.get("type")
            if item_type == "message":
                role = payload.get("role")
                text = _codex_content_text(payload.get("content"))
                if role == "user":
                    if not text or text.lstrip().startswith("<environment_context>"):
                        continue
                    yield _make_flat_span(
                        "gen_ai.client.hook.UserPromptSubmit",
                        ts_ns,
                        ts_ns,
                        {
                            **base_attrs,
                            "gen_ai.client.hook.event": "UserPromptSubmit",
                            "gen_ai.client.prompt": text,
                        },
                        trace_id,
                        f"{index}:user",
                    )
                elif role == "assistant":
                    terminal = payload.get("channel") == "final" or payload.get("phase") == "final_answer"
                    event = "Stop" if terminal else "AssistantMessage"
                    span_attrs = {
                        **base_attrs,
                        "gen_ai.client.hook.event": event,
                        "reflect.turn.terminal": terminal,
                    }
                    if text:
                        span_attrs["gen_ai.client.output"] = text
                    yield _make_flat_span(
                        f"gen_ai.client.hook.{event}",
                        ts_ns,
                        ts_ns,
                        span_attrs,
                        trace_id,
                        f"{index}:assistant",
                    )
            elif item_type in {"function_call", "custom_tool_call"}:
                call_id = str(payload.get("call_id") or payload.get("id") or f"{index}")
                tool_name = qualify_mcp_tool_name(payload.get("name"), payload.get("namespace"))
                arguments = (
                    payload.get("arguments")
                    if item_type == "function_call"
                    else payload.get("input")
                )
                active_tools[call_id] = {
                    "start_ns": ts_ns,
                    "tool_name": tool_name,
                }
                yield _make_flat_span(
                    "gen_ai.client.hook.PreToolUse",
                    ts_ns,
                    ts_ns,
                    {
                        **base_attrs,
                        "gen_ai.client.hook.event": "PreToolUse",
                        "reflect.tool.identity_provenance": "observed" if payload.get("call_id") or payload.get("id") else "synthetic",
                        **_agent_tool_attrs(tool_name, arguments, call_id),
                    },
                    trace_id,
                    f"{index}:function_call:{call_id}",
                )
            elif item_type in {"function_call_output", "custom_tool_call_output"}:
                call_id = str(payload.get("call_id") or payload.get("id") or f"{index}")
                start_info = active_tools.pop(call_id, {})
                output = payload.get("output")
                yield _make_flat_span(
                    "gen_ai.client.hook.PostToolUse",
                    int(start_info.get("start_ns") or ts_ns),
                    ts_ns,
                    {
                        **base_attrs,
                        "gen_ai.client.hook.event": "PostToolUse",
                        **_native_tool_result_metadata(output),
                        "gen_ai.client.tool_name": str(start_info.get("tool_name") or payload.get("name") or ""),
                        "gen_ai.client.tool_use_id": call_id,
                        "gen_ai.tool.call.id": call_id,
                        "gen_ai.client.tool.output": output if isinstance(output, str) else _json_dumps(output or {}),
                    },
                    trace_id,
                    f"{index}:function_call_output:{call_id}",
                )
        elif record_type == "token_usage_record" or (record_type == "event_msg" and payload.get("type") == "token_count"):
            # Codex can update the thread counter while leaving last_token_usage
            # stale after an interrupted response. The response record is exact.
            response_record = record_type == "token_usage_record"
            if response_record:
                response_id = payload.get("response_id")
                if not isinstance(response_id, str) or not response_id or response_id in response_usage_ids:
                    continue
                info = {"last_token_usage": payload.get("usage")}
                total = payload.get("thread_token_usage")
            else:
                response_id = payload.get("response_id")
                info = payload.get("info") or {}
                total = info.get("total_token_usage")
            if not response_record and isinstance(total, dict) and total == cumulative_usage:
                continue
            usage_attrs = _usage_attrs_from_token_count(info)
            if response_record and not usage_attrs:
                continue
            grain = "request"
            if not usage_attrs and isinstance(total, dict):
                grain = "session" if cumulative_usage is None else "interval"
                if cumulative_usage is None:
                    delta = total
                elif all(_coerce_int(total.get(key)) >= _coerce_int(value) for key, value in cumulative_usage.items()):
                    delta = {key: _coerce_int(value) - _coerce_int(cumulative_usage.get(key)) for key, value in total.items()}
                else:
                    # A counter reset does not identify the unobserved interval.
                    cumulative_usage = total
                    yield _make_flat_span("gen_ai.client.hook.Usage", ts_ns, ts_ns, {
                        **base_attrs, "gen_ai.client.hook.event": "Usage",
                        "reflect.usage.grain": "interval",
                        "reflect.usage.unavailable_reason": "counter_reset",
                    }, trace_id, f"{index}:counter_reset")
                    continue
                usage_attrs = _usage_attrs_from_token_count({"last_token_usage": delta})
            if isinstance(total, dict):
                cumulative_usage = total
            if not usage_attrs:
                continue
            if response_record:
                response_usage_ids.add(response_id)
            usage_base = dict(base_attrs)
            if grain == "request" and service_tier:
                usage_base["gen_ai.request.service_tier"] = service_tier
            elif grain != "request":
                usage_base.pop("gen_ai.client.turn_id", None)
                usage_base.pop("gen_ai.request.model", None)
                usage_base.pop("gen_ai.request.model_source", None)
            yield _make_flat_span(
                "gen_ai.client.hook.Usage",
                ts_ns,
                ts_ns,
                {
                    **usage_base,
                    "gen_ai.client.hook.event": "Usage",
                    "reflect.usage.grain": grain,
                    "reflect.usage.input_semantics": "uncached",
                    "reflect.usage.time_provenance": "unknown_interval" if grain == "session" else "observed",
                    **({"reflect.usage.native_record_type": "token_usage_record"} if response_record else {}),
                    "gen_ai.request.id": payload.get("request_id") or (response_id if response_record else f"{trace_id}:{index}:usage"),
                    **({"gen_ai.response.id": response_id} if response_id else {}),
                    **usage_attrs,
                },
                trace_id,
                f"response_usage:{response_id}" if response_record else f"{index}:token_count",
            )

    if first_ts:
        yield _make_flat_span(
            "gen_ai.client.hook.SessionStart",
            first_ts,
            first_ts,
            {
                **base_attrs,
                "gen_ai.client.hook.event": "SessionStart",
                "reflect.boundary.provenance": "observed_extent",
            },
            trace_id,
            "synthetic:session.start",
        )
    if last_ts:
        yield _make_flat_span(
            "gen_ai.client.hook.SessionEnd",
            last_ts,
            last_ts,
            {
                **base_attrs,
                "gen_ai.client.hook.event": "SessionEnd",
                "reflect.boundary.provenance": "observed_extent",
            },
            trace_id,
            "synthetic:session.end",
        )


def _iter_copilot_session_spans(file_path: Path) -> Iterable[dict]:
    events = list(_load_json_lines(file_path))
    if not events:
        return
    session_start = next((e for e in events if e.get("type") == "session.start"), None)
    session_id = (session_start.get("data", {}).get("sessionId") if session_start else None) or file_path.parent.name
    trace_id = _stable_hex_id("copilot", session_id, length=32)
    # Billing breakdowns are cumulative across resumes. Older shutdown records
    # can hold separate invocations and must still be counted individually.
    last_billing_snapshot = max((
        index for index, event in enumerate(events)
        if event.get("type") == "session.shutdown" and "tokenDetails" in (event.get("data") or {})
    ), default=-1)
    seen_shutdown_ids: set[str] = set()
    active_tools: dict[str, dict] = {}
    last_ts = 0
    for index, event in enumerate(events):
        event_type = event.get("type")
        data = event.get("data", {})
        ts_ns = _parse_timestamp_to_ns(event.get("timestamp"))
        if ts_ns:
            last_ts = max(last_ts, ts_ns)
        attrs = {
            "gen_ai.client.name": "copilot",
            "gen_ai.provider.name": "github",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
        }
        if event_type == "session.start":
            yield _make_flat_span("gen_ai.client.hook.SessionStart", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "SessionStart",
            }, trace_id, f"{index}:session.start")
        elif event_type == "user.message":
            yield _make_flat_span("gen_ai.client.hook.UserPromptSubmit", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "UserPromptSubmit",
                "gen_ai.client.prompt": data.get("content", ""),
            }, trace_id, f"{index}:user.message")
        elif event_type == "assistant.message":
            model = ""
            for request in data.get("toolRequests") or []:
                if isinstance(request, dict) and request.get("name"):
                    model = model or data.get("model", "")
            span_attrs = {
                **attrs,
                "gen_ai.client.hook.event": "Stop",
            }
            response_text = _flatten_text_content(data.get("content"))
            if not response_text and isinstance(data.get("content"), str):
                response_text = data["content"]
            if not response_text and isinstance(data.get("message"), str):
                response_text = data["message"]
            if response_text:
                span_attrs["gen_ai.client.output"] = response_text
            if model:
                span_attrs["gen_ai.request.model"] = model
            yield _make_flat_span("gen_ai.client.hook.Stop", ts_ns, ts_ns, span_attrs, trace_id, f"{index}:assistant.message")
        elif event_type == "session.shutdown":
            if index < last_billing_snapshot and "tokenDetails" in data:
                continue
            event_id = event.get("id")
            if event_id:
                if event_id in seen_shutdown_ids:
                    continue
                seen_shutdown_ids.add(event_id)
            for model, metrics in (data.get("modelMetrics") or {}).items():
                usage = metrics.get("usage") or {}
                usage_attrs = {
                    attr: _coerce_int(usage[key])
                    for key, attr in (
                        ("inputTokens", "gen_ai.usage.input_tokens"),
                        ("outputTokens", "gen_ai.usage.output_tokens"),
                        ("cacheReadTokens", "gen_ai.usage.cache_read.input_tokens"),
                        ("cacheWriteTokens", "gen_ai.usage.cache_creation.input_tokens"),
                        ("reasoningTokens", "gen_ai.usage.reasoning_output_tokens"),
                    )
                    if usage.get(key) is not None
                }
                if not any(usage_attrs.values()):
                    continue
                input_key = "gen_ai.usage.input_tokens"
                inclusive_input = usage_attrs.pop(input_key, None)
                cache_read = usage_attrs.get("gen_ai.usage.cache_read.input_tokens")
                cache_write = usage_attrs.get("gen_ai.usage.cache_creation.input_tokens")
                if (
                    inclusive_input is not None and cache_read is not None and cache_write is not None
                    and cache_read >= 0 and cache_write >= 0 and cache_read + cache_write <= inclusive_input
                ):
                    usage_attrs[input_key] = inclusive_input - cache_read - cache_write
                if inclusive_input is not None:
                    usage_attrs["reflect.usage.inclusive_input_tokens"] = inclusive_input
                # These are two provider billing units, with account
                # allowances applied outside the session telemetry.
                nano_aiu = metrics.get("totalNanoAiu")
                premium_requests = (metrics.get("requests") or {}).get("cost")
                if type(nano_aiu) is int and nano_aiu >= 0:
                    usage_attrs["reflect.copilot.usage.nano_aiu"] = nano_aiu
                if type(premium_requests) in (int, float) and 0 <= premium_requests < float("inf"):
                    usage_attrs["reflect.copilot.usage.premium_requests"] = premium_requests
                yield _make_flat_span("gen_ai.client.hook.Usage", ts_ns, ts_ns, {
                    **attrs,
                    "gen_ai.client.hook.event": "Usage",
                    "gen_ai.request.model": model,
                    "reflect.usage.grain": "session",
                    "reflect.usage.input_semantics": "uncached" if input_key in usage_attrs else "unavailable",
                    "reflect.usage.time_provenance": "unknown_interval",
                    **usage_attrs,
                }, trace_id, f"{event_id or index}:session.shutdown:{model}")
        elif event_type == "tool.execution_start":
            tool_call_id = str(data.get("toolCallId") or f"{index}")
            active_tools[tool_call_id] = {"start_ns": ts_ns, "tool_name": data.get("toolName", "")}
            yield _make_flat_span("gen_ai.client.hook.PreToolUse", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "PreToolUse",
                **_agent_tool_attrs(
                    data.get("toolName", ""),
                    data.get("arguments", {}),
                    tool_call_id,
                ),
            }, trace_id, f"{index}:tool.execution_start")
        elif event_type == "tool.execution_complete":
            tool_call_id = str(data.get("toolCallId") or f"{index}")
            start_info = active_tools.get(tool_call_id, {})
            success = bool(data.get("success", False))
            span_attrs = {
                **attrs,
                "gen_ai.client.hook.event": "PostToolUse" if success else "PostToolUseFailure",
                "gen_ai.client.tool_name": start_info.get("tool_name", ""),
                "gen_ai.client.tool_use_id": tool_call_id,
                "gen_ai.tool.call.id": tool_call_id,
            }
            if data.get("model"):
                span_attrs["gen_ai.request.model"] = data["model"]
            yield _make_flat_span(
                f"gen_ai.client.hook.{span_attrs['gen_ai.client.hook.event']}",
                start_info.get("start_ns", ts_ns),
                ts_ns,
                span_attrs,
                trace_id,
                f"{index}:tool.execution_complete",
            )
        elif event_type == "session.end":
            yield _make_flat_span("gen_ai.client.hook.SessionEnd", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "SessionEnd",
            }, trace_id, f"{index}:session.end")
    if last_ts:
        yield _make_flat_span("gen_ai.client.hook.SessionEnd", last_ts, last_ts, {
            "gen_ai.client.name": "copilot",
            "gen_ai.provider.name": "github",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "gen_ai.client.hook.event": "SessionEnd",
        }, trace_id, "synthetic:session.end")


def _iter_claude_session_spans(file_path: Path) -> Iterable[dict]:
    events = list(_load_json_lines(file_path))
    if not events:
        return
    session_id = ""
    first_ts = 0
    last_ts = 0
    trace_id = _stable_hex_id("claude", str(file_path), length=32)
    last_request_record: dict[str, int] = {}
    request_usage: dict[str, dict] = {}
    for index, event in enumerate(events):
        message = event.get("message") or {}
        if event.get("type") == "assistant":
            request_id = str(event.get("requestId") or message.get("id") or f"record:{index}")
            last_request_record[request_id] = index
            request_usage.setdefault(request_id, {}).update(message.get("usage") or {})
    active_tools: dict[str, dict] = {}
    seen_tools: set[str] = set()
    turn_id = ""
    for index, event in enumerate(events):
        event_type = event.get("type")
        if event_type == "file-history-snapshot":
            continue
        session_id = session_id or event.get("sessionId", file_path.stem)
        ts_ns = _parse_timestamp_to_ns(event.get("timestamp"))
        if ts_ns:
            first_ts = ts_ns if not first_ts else min(first_ts, ts_ns)
            last_ts = max(last_ts, ts_ns)
        attrs = {
            "gen_ai.client.name": "claude",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "reflect.time.provenance": "observed" if ts_ns else "unavailable",
            "reflect.native.record_id": f"claude:{index}",
        }
        if turn_id:
            attrs["gen_ai.client.turn_id"] = turn_id
            attrs["reflect.turn.identity_provenance"] = "prompt"
        if event.get("cwd"):
            attrs["code.workspace.root"] = event["cwd"]
        if event_type == "user":
            content = event.get("message", {}).get("content")
            for item in content if isinstance(content, list) else []:
                if not isinstance(item, dict) or item.get("type") != "tool_result":
                    continue
                call_id = str(item.get("tool_use_id") or "")
                start_info = active_tools.get(call_id, {})
                result_event = "PostToolUseFailure" if item.get("is_error") else "PostToolUse"
                yield _make_flat_span(f"gen_ai.client.hook.{result_event}", ts_ns, ts_ns, {
                    **attrs,
                    "gen_ai.client.hook.event": result_event,
                    "gen_ai.client.tool_name": start_info.get("tool_name", ""),
                    "gen_ai.client.tool_use_id": call_id,
                    "gen_ai.tool.call.id": call_id,
                    "gen_ai.client.tool.output": _flatten_text_content(item.get("content")),
                    "reflect.tool.terminal": True,
                    "reflect.tool.identity_provenance": "observed" if call_id else "synthetic",
                }, trace_id, f"{index}:tool_result:{call_id}")
            prompt_content = [item for item in content if isinstance(item, dict) and item.get("type") in {"text", "input_text"}] if isinstance(content, list) else content
            prompt = _flatten_text_content(prompt_content)
            if prompt and not event.get("isMeta"):
                turn_id = str(event.get("uuid") or f"prompt:{index}")
                yield _make_flat_span("gen_ai.client.hook.UserPromptSubmit", ts_ns, ts_ns, {
                    **attrs,
                    "gen_ai.client.turn_id": turn_id,
                    "reflect.turn.identity_provenance": "prompt",
                    "gen_ai.client.hook.event": "UserPromptSubmit",
                    "gen_ai.client.prompt": prompt,
                }, trace_id, f"{index}:user")
        elif event_type == "assistant":
            message = event.get("message", {}) or {}
            request_id = str(event.get("requestId") or message.get("id") or f"record:{index}")
            final_record = last_request_record[request_id] == index
            usage = request_usage[request_id] if final_record else {}
            model = message.get("model", "")
            content = message.get("content") or []
            terminal = final_record and message.get("stop_reason") == "end_turn"
            response_event = "Stop" if terminal else "AssistantMessage"
            response_attrs = {
                **attrs,
                "gen_ai.client.hook.event": response_event,
                "reflect.turn.terminal": terminal,
                "gen_ai.request.model": model,
                "gen_ai.request.model_source": "native_request",
                "gen_ai.request.id": request_id,
                "reflect.usage.grain": "request",
                "reflect.usage.input_semantics": "uncached",
            }
            for key, target in {"input_tokens": "input_tokens", "output_tokens": "output_tokens", "cache_creation_input_tokens": "cache_creation.input_tokens", "cache_read_input_tokens": "cache_read.input_tokens"}.items():
                if key in usage and usage[key] is not None:
                    response_attrs[f"gen_ai.usage.{target}"] = int(usage[key])
            cache_creation = usage.get("cache_creation") or {}
            if isinstance(cache_creation, dict):
                for ttl in ("5m", "1h"):
                    value = cache_creation.get(f"ephemeral_{ttl}_input_tokens")
                    if value is not None:
                        response_attrs[f"gen_ai.usage.cache_creation.{ttl}_input_tokens"] = int(value)
            response_text = _flatten_text_content(content)
            if response_text:
                response_attrs["gen_ai.client.output"] = response_text
            yield _make_flat_span(
                f"gen_ai.client.hook.{response_event}", ts_ns, ts_ns,
                response_attrs, trace_id, f"{index}:assistant",
            )
            for tool_idx, item in enumerate(content):
                if not isinstance(item, dict) or item.get("type") != "tool_use":
                    continue
                call_id = str(item.get("id") or f"{index}:{tool_idx}")
                if call_id in seen_tools:
                    continue
                seen_tools.add(call_id)
                tool_name = item.get("name", "")
                active_tools[call_id] = {"start_ns": ts_ns, "tool_name": tool_name}
                tool_attrs = {
                    **attrs,
                    "gen_ai.client.hook.event": "PreToolUse",
                    "reflect.tool.identity_provenance": "observed" if item.get("id") else "synthetic",
                    **_agent_tool_attrs(
                        tool_name,
                        item.get("input", {}),
                        call_id,
                    ),
                }
                yield _make_flat_span("gen_ai.client.hook.PreToolUse", ts_ns, ts_ns, tool_attrs, trace_id, f"{index}:tool_use:{tool_idx}")
        elif event_type == "system" and event.get("subtype") == "api_error":
            error = event.get("error") or {}
            if not isinstance(error, dict):
                error = {"message": str(error)}
            connection = error.get("connection") or {}
            yield _make_flat_span("gen_ai.client.hook.ApiError", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "ApiError",
                "error.type": connection.get("code", "provider_error") if isinstance(connection, dict) else "provider_error",
                "error.message": str(error.get("formatted") or error.get("message") or "Provider request failed"),
                "reflect.provider.retry_attempt": event.get("retryAttempt"),
            }, trace_id, f"{index}:api_error")
        elif event_type == "summary":
            continue
    if first_ts:
        yield _make_flat_span("gen_ai.client.hook.SessionStart", first_ts, first_ts, {
            "gen_ai.client.name": "claude",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.client.session_id": session_id or file_path.stem,
            "session.id": session_id or file_path.stem,
            "gen_ai.client.hook.event": "SessionStart",
        }, trace_id, "synthetic:session.start")
    if last_ts:
        yield _make_flat_span("gen_ai.client.hook.SessionEnd", last_ts, last_ts, {
            "gen_ai.client.name": "claude",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.client.session_id": session_id or file_path.stem,
            "session.id": session_id or file_path.stem,
            "gen_ai.client.hook.event": "SessionEnd",
        }, trace_id, "synthetic:session.end")


def _iter_cursor_session_spans(file_path: Path) -> Iterable[dict]:
    events = list(_load_json_lines(file_path))
    if not events:
        return
    session_id = file_path.stem
    trace_id = _stable_hex_id("cursor", session_id, length=32)
    first_ts = 0
    last_ts = 0
    try:
        fallback_ts_ns = int(file_path.stat().st_mtime_ns)
    except OSError:
        fallback_ts_ns = 0
    for index, event in enumerate(events):
        role = event.get("role")
        if role not in ("user", "assistant"):
            continue
        ts_ns = _parse_timestamp_to_ns(event.get("timestamp"))
        time_provenance = "observed" if ts_ns else "inferred"
        if not ts_ns:
            ts_ns = (fallback_ts_ns or 1) + (index * 1_000_000)
        first_ts = ts_ns if not first_ts else min(first_ts, ts_ns)
        last_ts = max(last_ts, ts_ns)
        attrs = {
            "gen_ai.client.name": "cursor",
            "gen_ai.provider.name": "cursor",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "reflect.time.provenance": time_provenance,
            "reflect.native.record_id": f"cursor:{index}",
        }
        text = _flatten_text_content(event.get("message", {}).get("content"))
        if role == "user":
            yield _make_flat_span("gen_ai.client.hook.UserPromptSubmit", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "UserPromptSubmit",
                "gen_ai.client.prompt": text,
            }, trace_id, f"{index}:user")
        elif role == "assistant":
            content = event.get("message", {}).get("content")
            yield _make_flat_span("gen_ai.client.hook.AssistantMessage", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "AssistantMessage",
                "reflect.turn.terminal": False,
                "gen_ai.client.output": text,
            }, trace_id, f"{index}:assistant")
            if not isinstance(content, list):
                continue
            for tool_idx, item in enumerate(content):
                if not isinstance(item, dict) or item.get("type") != "tool_use":
                    continue
                tool_name = str(item.get("name") or "")
                tool_attrs = _agent_tool_attrs(
                    tool_name,
                    item.get("input"),
                    item.get("id") or f"cursor-native:{index}:{tool_idx}",
                )
                yield _make_flat_span(
                    "gen_ai.client.hook.PreToolUse",
                    ts_ns,
                    ts_ns,
                    {
                        **attrs,
                        **tool_attrs,
                        "reflect.tool.identity_provenance": "observed" if item.get("id") else "synthetic",
                        "gen_ai.client.hook.event": "PreToolUse",
                    },
                    trace_id,
                    f"{index}:tool_use:{tool_idx}",
                )
    if first_ts:
        yield _make_flat_span("gen_ai.client.hook.SessionStart", first_ts, first_ts, {
            "gen_ai.client.name": "cursor",
            "gen_ai.provider.name": "cursor",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "gen_ai.client.hook.event": "SessionStart",
            "reflect.time.provenance": "inferred",
            "reflect.boundary.provenance": "observed_extent",
        }, trace_id, "synthetic:session.start")
    if last_ts:
        yield _make_flat_span("gen_ai.client.hook.SessionEnd", last_ts, last_ts, {
            "gen_ai.client.name": "cursor",
            "gen_ai.provider.name": "cursor",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "gen_ai.client.hook.event": "SessionEnd",
            "reflect.time.provenance": "inferred",
            "reflect.boundary.provenance": "observed_extent",
        }, trace_id, "synthetic:session.end")


def _opencode_message_usage(message: OpenCodeMessageRecord) -> dict[str, int]:
    usage = {
        "input": 0,
        "output": 0,
        "cache_write": 0,
        "cache_read": 0,
        "reasoning": 0,
    }
    for part in message.parts:
        if part.type != "step-finish":
            continue
        tokens = part.data.get("tokens")
        if not isinstance(tokens, dict):
            continue
        cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
        usage["input"] += _coerce_int(tokens.get("input"))
        usage["output"] += _coerce_int(tokens.get("output"))
        usage["reasoning"] += _coerce_int(tokens.get("reasoning"))
        usage["cache_write"] += _coerce_int(cache.get("write"))
        usage["cache_read"] += _coerce_int(cache.get("read"))
    return usage


def _opencode_base_attrs(session: OpenCodeSessionRecord) -> dict[str, object]:
    attrs: dict[str, object] = {
        "gen_ai.client.name": "opencode",
        "gen_ai.client.session_id": session.id,
        "session.id": session.id,
        "service.name": "opencode",
    }
    if session.directory:
        attrs["code.workspace.root"] = session.directory
    if session.parent_id:
        attrs["gen_ai.client.parent_session_id"] = session.parent_id
    if session.title:
        attrs["gen_ai.client.session_title"] = session.title
    return attrs


def _opencode_tool_attrs(
    session: OpenCodeSessionRecord,
    tool_name: str,
    tool_input: object,
    call_id: str,
) -> dict[str, object]:
    """Resolve OpenCode's ``server_tool`` encoding only from configured servers."""

    attrs = _agent_tool_attrs(tool_name, tool_input, call_id)
    if attrs.get("gen_ai.client.mcp_server") or not session.directory:
        return attrs
    config_path = Path(session.directory) / "opencode.json"
    try:
        config = _json_loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return attrs
    servers = config.get("mcp") if isinstance(config, dict) else None
    if not isinstance(servers, dict):
        return attrs
    for server_name in sorted(servers, key=len, reverse=True):
        prefix = f"{server_name}_"
        if tool_name.startswith(prefix) and tool_name != prefix:
            attrs["gen_ai.client.mcp_server"] = server_name
            attrs["gen_ai.client.mcp_tool"] = tool_name[len(prefix) :]
            break
    return attrs


def _iter_opencode_session_spans(file_path: Path) -> Iterable[dict]:
    try:
        sessions = OpenCodeSessionStore(file_path).load()
    except (OSError, sqlite3.DatabaseError) as exc:
        logger.warning("Failed to read OpenCode session store %s: %s", file_path, exc)
        return

    yield from _iter_opencode_records_spans(sessions)


def _iter_opencode_records_spans(
    sessions: Iterable[OpenCodeSessionRecord],
) -> Iterable[dict]:
    for session in sessions:
        trace_id = _stable_hex_id("opencode", session.id, length=32)
        base_attrs = _opencode_base_attrs(session)
        start_ns = _parse_timestamp_to_ns(session.created_ms)
        end_ns = _parse_timestamp_to_ns(session.updated_ms) or start_ns
        if start_ns:
            yield _make_flat_span(
                "gen_ai.client.hook.SessionStart",
                start_ns,
                start_ns,
                {**base_attrs, "gen_ai.client.hook.event": "SessionStart"},
                trace_id,
                "synthetic:session.start",
            )

        for message in session.messages:
            message_ns = _parse_timestamp_to_ns(message.created_ms) or start_ns
            provider = message.provider or "opencode"
            message_attrs = {
                **base_attrs,
                "gen_ai.provider.name": provider,
                "gen_ai.system": provider,
            }
            text = "\n".join(
                str(part.data.get("text") or "")
                for part in message.parts
                if part.type == "text" and part.data.get("text")
            )
            if message.role == "user" and text:
                yield _make_flat_span(
                    "gen_ai.client.hook.UserPromptSubmit",
                    message_ns,
                    message_ns,
                    {
                        **message_attrs,
                        "gen_ai.client.hook.event": "UserPromptSubmit",
                        "gen_ai.client.prompt": text,
                    },
                    trace_id,
                    f"{message.id}:user",
                )
            elif message.role == "assistant":
                usage = _opencode_message_usage(message)
                stop_attrs: dict[str, object] = {
                    **message_attrs,
                    "gen_ai.client.hook.event": "Stop",
                    "gen_ai.request.model": message.model,
                    "gen_ai.usage.input_tokens": usage["input"],
                    "gen_ai.usage.output_tokens": usage["output"],
                    "gen_ai.usage.cache_creation.input_tokens": usage["cache_write"],
                    "gen_ai.usage.cache_read.input_tokens": usage["cache_read"],
                    "gen_ai.usage.reasoning_output_tokens": usage["reasoning"],
                }
                if text:
                    stop_attrs["gen_ai.client.output"] = text
                error = message.data.get("error")
                if error:
                    stop_attrs["gen_ai.client.status"] = "error"
                    if isinstance(error, dict):
                        stop_attrs["error.type"] = str(error.get("name") or "OpenCodeError")
                    stop_attrs["error.message"] = _json_dumps(error)[:500]
                message_end_ns = max(
                    (
                        _parse_timestamp_to_ns(part.created_ms)
                        for part in message.parts
                    ),
                    default=message_ns,
                )
                yield _make_flat_span(
                    "gen_ai.client.hook.Stop",
                    message_ns,
                    message_end_ns,
                    stop_attrs,
                    trace_id,
                    f"{message.id}:assistant",
                )

            for part in message.parts:
                if part.type != "tool":
                    continue
                state = part.data.get("state")
                state = state if isinstance(state, dict) else {}
                timing = state.get("time") if isinstance(state.get("time"), dict) else {}
                tool_name = str(part.data.get("tool") or "")
                call_id = str(part.data.get("callID") or part.id)
                tool_start_ns = _parse_timestamp_to_ns(timing.get("start") or part.created_ms)
                tool_end_ns = _parse_timestamp_to_ns(timing.get("end")) or tool_start_ns
                tool_attrs = {
                    **message_attrs,
                    **_opencode_tool_attrs(
                        session,
                        tool_name,
                        state.get("input"),
                        call_id,
                    ),
                }
                yield _make_flat_span(
                    "gen_ai.client.hook.PreToolUse",
                    tool_start_ns,
                    tool_start_ns,
                    {**tool_attrs, "gen_ai.client.hook.event": "PreToolUse"},
                    trace_id,
                    f"{part.id}:tool:start",
                )
                success = opencode_tool_success(state.get("status"))
                if success is None:
                    continue
                result_attrs: dict[str, object] = {
                    **tool_attrs,
                    "gen_ai.client.hook.event": "PostToolUse" if success else "PostToolUseFailure",
                    "gen_ai.client.status": "ok" if success else "error",
                }
                if state.get("output") not in (None, ""):
                    result_attrs["gen_ai.client.tool.output"] = str(state["output"])
                if not success and state.get("error") not in (None, ""):
                    result_attrs["error.message"] = str(state["error"])[:500]
                yield _make_flat_span(
                    f"gen_ai.client.hook.{result_attrs['gen_ai.client.hook.event']}",
                    tool_start_ns,
                    tool_end_ns,
                    result_attrs,
                    trace_id,
                    f"{part.id}:tool:end",
                )

        if end_ns:
            yield _make_flat_span(
                "gen_ai.client.hook.SessionEnd",
                end_ns,
                end_ns,
                {**base_attrs, "gen_ai.client.hook.event": "SessionEnd"},
                trace_id,
                "synthetic:session.end",
            )


def _iter_gemini_session_spans(file_path: Path) -> Iterable[dict]:
    try:
        payload = _json_loads(file_path.read_text())
    except Exception as exc:
        logger.warning("Failed to read Gemini session file %s: %s", file_path, exc)
        return
    if not isinstance(payload, dict):
        return
    session_id = payload.get("sessionId", file_path.stem)
    trace_id = _stable_hex_id("gemini", session_id, length=32)
    start_ns = _parse_timestamp_to_ns(payload.get("startTime"))
    last_ns = _parse_timestamp_to_ns(payload.get("lastUpdated"))
    if start_ns:
        yield _make_flat_span("gen_ai.client.hook.SessionStart", start_ns, start_ns, {
            "gen_ai.client.name": "gemini",
            "gen_ai.provider.name": "google",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "gen_ai.client.hook.event": "SessionStart",
        }, trace_id, "synthetic:session.start")
    for index, message in enumerate(payload.get("messages") or []):
        if not isinstance(message, dict):
            continue
        ts_ns = _parse_timestamp_to_ns(message.get("timestamp"))
        last_ns = max(last_ns, ts_ns)
        attrs = {
            "gen_ai.client.name": "gemini",
            "gen_ai.provider.name": "google",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
        }
        if message.get("type") == "user":
            yield _make_flat_span("gen_ai.client.hook.UserPromptSubmit", ts_ns, ts_ns, {
                **attrs,
                "gen_ai.client.hook.event": "UserPromptSubmit",
                "gen_ai.client.prompt": message.get("content", ""),
            }, trace_id, f"{index}:user")
        elif message.get("type") == "gemini":
            tokens = message.get("tokens") or {}
            span_attrs = {
                **attrs,
                "gen_ai.client.hook.event": "Stop",
                "gen_ai.request.model": message.get("model", ""),
                "gen_ai.usage.input_tokens": int(tokens.get("input", 0) or 0),
                "gen_ai.usage.output_tokens": int(tokens.get("output", 0) or 0),
            }
            response_text = message.get("content")
            if isinstance(response_text, str) and response_text:
                span_attrs["gen_ai.client.output"] = response_text
            yield _make_flat_span("gen_ai.client.hook.Stop", ts_ns, ts_ns, span_attrs, trace_id, f"{index}:gemini")
            for tool_idx, call in enumerate(message.get("toolCalls") or []):
                if not isinstance(call, dict):
                    continue
                tool_ts = _parse_timestamp_to_ns(call.get("timestamp")) or ts_ns
                tool_name = call.get("displayName") or call.get("name", "")
                call_id = str(
                    call.get("id")
                    or call.get("callId")
                    or call.get("toolCallId")
                    or f"gemini-native:{index}:{tool_idx}"
                )
                yield _make_flat_span("gen_ai.client.hook.PreToolUse", tool_ts, tool_ts, {
                    **attrs,
                    "gen_ai.client.hook.event": "PreToolUse",
                    **_agent_tool_attrs(tool_name, call.get("args", {}), call_id),
                }, trace_id, f"{index}:tool:{tool_idx}:start")
                yield _make_flat_span(
                    f"gen_ai.client.hook.{'PostToolUse' if call.get('status') == 'success' else 'PostToolUseFailure'}",
                    tool_ts,
                    tool_ts,
                    {
                        **attrs,
                        "gen_ai.client.hook.event": "PostToolUse" if call.get("status") == "success" else "PostToolUseFailure",
                        "gen_ai.client.tool_name": tool_name,
                        "gen_ai.client.tool_use_id": call_id,
                        "gen_ai.tool.call.id": call_id,
                    },
                    trace_id,
                    f"{index}:tool:{tool_idx}:end",
                )
    if last_ns:
        yield _make_flat_span("gen_ai.client.hook.SessionEnd", last_ns, last_ns, {
            "gen_ai.client.name": "gemini",
            "gen_ai.provider.name": "google",
            "gen_ai.client.session_id": session_id,
            "session.id": session_id,
            "gen_ai.client.hook.event": "SessionEnd",
        }, trace_id, "synthetic:session.end")


def _load_rich_session_spans() -> tuple[list[dict], dict[str, int], dict[str, tuple[str, str]]]:
    """Load spans from native session stores.

    Returns (flat_spans, event_counts_by_file, session_source_map).
    session_source_map: {session_id: (agent_name, file_path_str)}
    """
    spans: list[dict] = []
    counts: dict[str, int] = {}
    source_map: dict[str, tuple[str, str]] = {}
    for source, file_path in _discover_rich_session_files():
        if source == "codex":
            derived = list(_iter_codex_session_spans(file_path))
        elif source == "copilot":
            derived = list(_iter_copilot_session_spans(file_path))
        elif source == "cursor":
            derived = list(_iter_cursor_session_spans(file_path))
        elif source == "claude":
            derived = list(_iter_claude_session_spans(file_path))
        elif source == "gemini":
            derived = list(_iter_gemini_session_spans(file_path))
        elif source == "opencode":
            derived = list(_iter_opencode_session_spans(file_path))
        else:
            derived = []
        if derived:
            key = f"{source}:{file_path.name}"
            counts[key] = len(derived)
            spans.extend(derived)
            # Track which file each session came from
            for sp in derived:
                sid = _extract_session_id(sp.get("attributes") or {})
                if sid and sid not in source_map:
                    source_map[sid] = (source, str(file_path))
    return spans, counts, source_map


def _otlp_attr_value(value) -> dict:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _encode_otlp_span(span: dict) -> dict:
    attrs = span.get("attributes") or {}
    return {
        "traceId": span.get("traceId", ""),
        "spanId": span.get("spanId", ""),
        "parentSpanId": span.get("parentSpanId", ""),
        "name": span.get("name", ""),
        "startTimeUnixNano": str(int(span.get("start_time_ns", 0) or 0)),
        "endTimeUnixNano": str(int(span.get("end_time_ns", 0) or 0)),
        "attributes": [
            {"key": key, "value": _otlp_attr_value(value)}
            for key, value in sorted(attrs.items())
        ],
    }


def _canonical_otlp_traces_path() -> Path:
    return REFLECT_HOME / "state" / "otlp" / "otel-traces.active.jsonl"


def _materialize_local_otlp_traces(
    sessions_dir: Path,
    spans_dir: Path,
    *,
    force_from_sessions: bool = False,
) -> Path | None:
    flat_spans: list[dict] = []
    if not force_from_sessions and spans_dir.exists():
        for span_file in sorted(spans_dir.glob("*.jsonl")):
            flat_spans.extend(_load_json_lines(span_file))

    if not flat_spans and sessions_dir == _default_sessions_dir():
        rich_spans, _, _ = _load_rich_session_spans()
        flat_spans.extend(rich_spans)

    if not flat_spans:
        return None

    out = _canonical_otlp_traces_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "resourceSpans": [
            {
                "resource": {"attributes": []},
                "scopeSpans": [
                    {
                        "scope": {"name": "reflect.local-cache"},
                        "spans": [_encode_otlp_span(span) for span in flat_spans],
                    }
                ],
            }
        ]
    }
    out.write_text(_json_stdlib.dumps(payload) + "\n", encoding="utf-8")
    return out


def _extract_event(span: dict) -> str | None:
    """Extract event type from OTLP span (attributes) or raw event format."""
    attrs = span.get("attributes") or {}
    # OTLP format (current hook output)
    event = attrs.get("gen_ai.client.hook.event") or attrs.get("ide.hook.event")
    if event:
        return event
    # Span name fallback: ide.hook.EventName
    name = span.get("name", "")
    if name.startswith("gen_ai.client.hook."):
        return name[len("gen_ai.client.hook."):]
    if name.startswith("ide.hook."):
        return name[len("ide.hook."):]
    # Legacy raw format
    raw = span.get("event")
    if isinstance(raw, str) and raw:
        return raw
    return None


def _shorten_mcp_server(server: str) -> str:
    normalized = str(server or "").strip()
    if not normalized:
        return ""

    lower = normalized.lower()
    if re.fullmatch(r"[a-z0-9._:-]{1,64}", lower) and " " not in lower and "/" not in lower:
        return normalized

    mcp_name_match = re.search(r"\b(mcp-[a-z0-9][a-z0-9._-]*)\b", lower)
    if mcp_name_match and mcp_name_match.group(1) != "mcp-remote":
        return mcp_name_match.group(1)

    url_match = re.search(r"https?://[^\s]+", normalized)
    if url_match:
        parsed = urlparse(url_match.group(0))
        host = (parsed.netloc or parsed.path).lower().split("@")[-1].split(":")[0]
        if "coralogix.us" in host:
            return "mcp-coralogix-us"
        if "coralogix.com" in host:
            return "mcp-coralogix"
        if host:
            return f"mcp-{host.split('.')[0]}"

    server_name_match = re.search(r"\bserver-([a-z0-9][a-z0-9._-]*)\b", lower)
    if server_name_match:
        return f"mcp-{server_name_match.group(1)}"

    keyword_map = {
        "atlassian": "mcp-atlassian",
        "jira": "mcp-atlassian",
        "confluence": "mcp-atlassian",
        "gitlab": "mcp-gitlab",
        "postgres": "mcp-postgres",
        "coralogix": "mcp-coralogix",
        "playwright": "mcp-playwright",
        "cloudflare": "mcp-cloudflare",
        "wiz": "mcp-wiz",
    }
    for keyword, short_name in keyword_map.items():
        if keyword in lower:
            return short_name

    if len(normalized) > 60 and "/" in normalized:
        tail = normalized.split("/")[-1].split(":")[0].strip()
        if tail:
            return tail

    return "mcp-command"


def _extract_session_id(attrs: dict) -> str:
    return telemetry_session_id(attrs) or ""


def _extract_model_name(attrs: dict) -> str:
    return (
        attrs.get("gen_ai.response.model")
        or attrs.get("gen_ai.request.model")
        or attrs.get("model")
        or ""
    )


def _infer_otlp_logs_file(otlp_traces_file: Path | None) -> Path | None:
    if otlp_traces_file:
        sibling = otlp_traces_file.with_name(
            otlp_traces_file.name.replace("otel-traces", "otel-logs", 1)
        )
        if readable_segment_paths(sibling):
            return sibling
        if otlp_traces_file != _canonical_otlp_traces_path():
            return None
    default_logs = REFLECT_HOME / "state" / "otlp" / "otel-logs.active.jsonl"
    return default_logs if readable_segment_paths(default_logs) else None


def _load_session_model_hints(session_files: list[Path]) -> dict[str, str]:
    hints: dict[str, str] = {}
    for session_file in session_files:
        try:
            payload = _json_loads(session_file.read_text())
        except Exception as exc:
            logger.warning("Failed to read session model hints from %s: %s", session_file, exc)
            continue
        if not isinstance(payload, dict):
            continue
        model = payload.get("last_known_model")
        if isinstance(model, str) and model.strip():
            hints[session_file.stem] = model.strip()
    return hints


def _enrich_missing_session_models_from_logs(
    otlp_logs_file: Path | None,
    sessions_seen: set[str],
    session_models: dict[str, Counter],
) -> None:
    """Fill blank per-session models from OTLP logs without changing main event counts."""
    if otlp_logs_file is None or not otlp_logs_file.exists():
        return

    missing_sessions = {sid for sid in sessions_seen if not session_models.get(sid)}
    if not missing_sessions:
        return

    log_model_counts: dict[str, Counter] = {}
    log_model_latest_ts: dict[str, dict[str, int]] = {}
    for record in _load_otlp_logs(otlp_logs_file):
        attrs = record.get("attributes") or {}
        session_id = _extract_session_id(attrs)
        model = _extract_model_name(attrs)
        if not session_id or not model or session_id not in missing_sessions:
            continue
        log_model_counts.setdefault(session_id, Counter())[model] += 1
        ts_ns = int(record.get("time_ns", 0) or 0)
        log_model_latest_ts.setdefault(session_id, {})[model] = max(
            log_model_latest_ts.setdefault(session_id, {}).get(model, 0),
            ts_ns,
        )

    for session_id, model_counts in log_model_counts.items():
        if model_counts:
            top_count = max(model_counts.values())
            tied_models = [model for model, count in model_counts.items() if count == top_count]
            if len(tied_models) > 1:
                preferred = max(
                    tied_models,
                    key=lambda model: log_model_latest_ts.get(session_id, {}).get(model, 0),
                )
                model_counts[preferred] += 1
            session_models[session_id] = model_counts
