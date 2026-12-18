"""Cursor stream-json completion is separate from prose and unverified usage."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from reflect.utils import _json_loads


@dataclass
class CursorOutput:
    native: bool = False
    completed: bool = False
    failed: bool = False
    invalid: bool = False
    session_id: str | None = None
    reported_model_label: str | None = None
    message: str = ""
    reported_usage: dict[str, Any] | None = None


def decode_cursor_output(stdout: str) -> CursorOutput:
    """Require one initialized session and its explicit successful terminal record.

    Result text can concatenate earlier explanations; only the last assistant
    message after tool/retry activity is a candidate final body. Usage is kept
    opaque until its counter semantics can be verified against live capture.
    """
    result = CursorOutput()
    terminal = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = _json_loads(line)
        except (TypeError, ValueError, RecursionError):
            result.invalid = True
            continue
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            result.invalid = True
            continue
        kind, identity = event["type"], event.get("session_id")
        if kind == "system" and event.get("subtype") == "init":
            if result.native or not isinstance(identity, str) or not identity.strip():
                result.invalid = True
                continue
            result.native, result.session_id = True, identity
            label = event.get("model")
            result.reported_model_label = label if isinstance(label, str) else None
            continue
        if not result.native or (identity is not None and identity != result.session_id):
            result.invalid = True
            continue
        if kind in {"user", "assistant", "tool_call", "result"} and (terminal or identity != result.session_id):
            result.invalid = True
            continue
        if kind in {"user", "tool_call", "retry"}:
            result.message = ""
        elif kind == "assistant":
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list) or message.get("role") != "assistant":
                result.invalid = True
                continue
            text = []
            for part in content:
                if not isinstance(part, dict) or part.get("type") != "text":
                    continue
                if not isinstance(part.get("text"), str):
                    result.invalid = True
                else:
                    text.append(part["text"])
            result.message = "".join(text)
        elif kind == "result":
            terminal = True
            if event.get("is_error") is True or event.get("subtype") in {"error", "failed"}:
                result.failed = True
            elif event.get("is_error") is not False or event.get("subtype") != "success":
                result.invalid = True
            usage = event.get("usage")
            result.reported_usage = usage if isinstance(usage, dict) else None
    result.completed = result.native and terminal and not result.failed and not result.invalid
    return result
