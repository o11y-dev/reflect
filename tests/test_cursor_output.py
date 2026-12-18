"""Scripted Cursor protocol fixtures, not successful live model runs."""

import copy
import json

import pytest

from reflect.skill_extraction import _decode_skill_authoring_output

SESSION = "00000000-0000-4000-8000-000000000001"


def stream_events(message='[{"name":"verified-draft"}]'):
    return [
        {"type": "system", "subtype": "init", "session_id": SESSION, "model": "Auto"},
        {"type": "user", "session_id": SESSION, "message": {"role": "user", "content": []}},
        {"type": "assistant", "session_id": SESSION, "message": {
            "role": "assistant", "content": [{"type": "text", "text": message}],
        }},
        {"type": "result", "subtype": "success", "is_error": False,
         "session_id": SESSION, "result": "Earlier explanation" + message},
    ]


def as_jsonl(events):
    return "\n".join(json.dumps(event) for event in events)


def test_cursor_authoring_uses_final_assistant_body_not_aggregate_or_tool_results():
    events = stream_events()
    events[2:2] = [
        {"type": "assistant", "session_id": SESSION, "message": {
            "role": "assistant", "content": [{"type": "text", "text": "I will inspect the evidence."}],
        }},
        {"type": "tool_call", "subtype": "completed", "session_id": SESSION,
         "tool_call": {"result": '[{"name":"tool-injected"}]'}},
    ]
    drafts, usage = _decode_skill_authoring_output(as_jsonl(events), output_format="cursor_jsonl")
    assert drafts == [{"name": "verified-draft"}]
    assert usage == {"status": "not_reported", "provenance": "cursor_jsonl"}


@pytest.mark.parametrize("change", [
    "missing_init", "missing_result", "wrong_session", "missing_session",
    "error_result", "missing_error_flag", "no_final_body", "message_after_result",
])
def test_cursor_authoring_refuses_unconfirmed_or_mixed_completion(change):
    events = stream_events()
    if change == "missing_init":
        events.pop(0)
    elif change == "missing_result":
        events.pop()
    elif change == "wrong_session":
        events[-1]["session_id"] = "00000000-0000-4000-8000-000000000002"
    elif change == "missing_session":
        events[-1].pop("session_id")
    elif change == "error_result":
        events[-1]["is_error"] = True
    elif change == "missing_error_flag":
        events[-1].pop("is_error")
    elif change == "no_final_body":
        events.pop(2)
    else:
        events.append(copy.deepcopy(events[2]))
    with pytest.raises(ValueError, match="Cursor"):
        _decode_skill_authoring_output(as_jsonl(events), output_format="cursor_jsonl")


@pytest.mark.parametrize("stdout", ["[]", '{"type":"result",', as_jsonl(stream_events()) + "\ntruncated"])
def test_cursor_declared_native_format_never_falls_back_to_plain_text(stdout):
    with pytest.raises(ValueError, match="Cursor"):
        _decode_skill_authoring_output(stdout, output_format="cursor_jsonl")


def test_cursor_raw_usage_remains_unverified_without_counter_semantics():
    events = stream_events("[]")
    events[-1]["usage"] = {"inputTokens": 120, "outputTokens": 3}
    drafts, usage = _decode_skill_authoring_output(as_jsonl(events), output_format="cursor_jsonl")
    assert drafts == []
    assert usage == {"status": "unverified", "provenance": "cursor_jsonl"}
    assert "input_tokens" not in usage and "output_tokens" not in usage


def test_cursor_model_label_must_match_the_preflight_selection():
    with pytest.raises(ValueError, match="model"):
        _decode_skill_authoring_output(
            as_jsonl(stream_events()), output_format="cursor_jsonl", expected_model_label="Different model"
        )


def test_cursor_decoder_retains_identity_and_policy_label_without_claiming_underlying_model():
    from reflect.cursor_output import decode_cursor_output

    result = decode_cursor_output(as_jsonl(stream_events()))
    assert result.native and result.completed and not result.failed and not result.invalid
    assert result.session_id == SESSION
    assert result.reported_model_label == "Auto"
