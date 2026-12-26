"""Decode a native Codex event stream without inventing completion or usage."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_NATIVE_EVENTS = frozenset(
    {
        "thread.started",
        "turn.started",
        "turn.completed",
        "turn.failed",
        "item.started",
        "item.updated",
        "item.completed",
        "error",
    }
)


@dataclass
class CodexOutput:
    native: bool = False
    completed: bool = False
    failed: bool = False
    truncated: bool = False
    message: str = ""
    turn_usages: list[Any] = field(default_factory=list)

    @property
    def latest_usage(self):
        return self.turn_usages[-1] if self.turn_usages else None


def decode_codex_output(stdout: str, *, strict_jsonl: bool = False) -> CodexOutput:
    result = CodexOutput()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            prefix = re.match(r'^\s*\{\s*"type"\s*:\s*"([^"]+)"', line)
            if (strict_jsonl and line.strip()) or (prefix and prefix[1] in _NATIVE_EVENTS):
                result.truncated = True
            continue
        kind = event.get("type") if isinstance(event, dict) else None
        if not isinstance(kind, str) or kind not in _NATIVE_EVENTS:
            continue
        result.native = True
        if kind == "turn.started":
            result.completed, result.message = False, ""
        elif kind == "turn.failed":
            result.failed = True
        elif kind == "turn.completed":
            if result.completed and result.turn_usages:
                result.turn_usages[-1] = event.get("usage")
            else:
                result.turn_usages.append(event.get("usage"))
            result.completed = True
        elif kind == "item.completed" and not result.completed:
            item = event.get("item")
            if (
                isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                result.message = item["text"]
    return result


def native_usage_counters(decoded: CodexOutput) -> tuple[dict[str, int | None], bool]:
    """Sum complete per-turn counters without zero-filling missing buckets."""
    values = {}
    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
        counters = [row.get(key) if isinstance(row, dict) else None for row in decoded.turn_usages]
        values[key] = (
            sum(counters)
            if counters and all(type(value) is int and value >= 0 for value in counters)
            else None
        )
    consistent = all(value is not None for value in values.values()) and all(
        row["cached_input_tokens"] <= row["input_tokens"] for row in decoded.turn_usages
    )
    return values, consistent
