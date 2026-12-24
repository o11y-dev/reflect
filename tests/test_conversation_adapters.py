from __future__ import annotations

import json

import pytest

from reflect.conversation_adapters import (
    DEFAULT_CONVERSATION_ADAPTERS,
    ClaudeConversationAdapter,
    SessionConversationAdapterRegistry,
)


def _write_jsonl(path, records):
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return path


def test_cursor_does_not_invent_timestamps_from_file_metadata(tmp_path):
    source = _write_jsonl(tmp_path / 'untimed.jsonl', [
        {'role': 'user', 'message': {'content': 'First'}},
        {'role': 'assistant', 'message': {'content': 'Second'}},
    ])
    transcript = DEFAULT_CONVERSATION_ADAPTERS.load('untimed', 'cursor', source)
    assert [event.timestamp for event in transcript.events] == [None, None]
    assert [event.as_dict()['time_provenance'] for event in transcript.events] == ['unavailable', 'unavailable']
    assert transcript.warnings


def test_native_timestamps_distinguish_observed_from_missing(tmp_path):
    source = _write_jsonl(tmp_path / 'mixed.jsonl', [
        {'type': 'user', 'timestamp': '2026-01-01T00:00:00Z', 'message': {'content': 'First'}},
        {'type': 'assistant', 'message': {'content': 'Second'}},
    ])
    transcript = DEFAULT_CONVERSATION_ADAPTERS.load('mixed', 'claude', source)
    assert [event.as_dict()['time_provenance'] for event in transcript.events] == ['observed', 'unavailable']
    assert transcript.events[1].timestamp is None


def test_merge_does_not_reorder_untimed_events_after_known_events():
    from reflect.dashboard_sessions import _merge_native_conversation_events

    events = [
        {'type': 'prompt', 'content': 'First', 'timestamp': None, 'time_provenance': 'unavailable'},
        {'type': 'response', 'content': 'Second', 'timestamp': '2026-01-01T00:00:00Z', 'time_provenance': 'observed'},
    ]
    assert _merge_native_conversation_events([], events) == events


def test_native_inferred_time_does_not_replace_captured_time():
    from reflect.dashboard_sessions import _merge_native_conversation_events

    captured = {'type': 'tool_call', 'tool_use_id': 'call', 'timestamp': '2026-01-01T00:00:00Z',
                'time_provenance': 'observed'}
    native = {'type': 'tool_call', 'tool_use_id': 'call', 'timestamp': '2026-01-02T00:00:00Z',
              'time_provenance': 'inferred', 'content': 'Full input'}
    result = _merge_native_conversation_events([captured], [native])[0]
    assert result['timestamp'] == captured['timestamp']
    assert result['time_provenance'] == 'observed'
    assert result['content'] == 'Full input'


def test_native_observed_time_replaces_both_fields_of_an_inferred_clock():
    from reflect.dashboard_sessions import _merge_native_conversation_events

    telemetry = {'type':'tool_call','tool_use_id':'call','ts':'2026-01-01T00:00:00Z',
                 'time_provenance':'inferred'}
    native = {'type':'tool_call','tool_use_id':'call','timestamp':'2026-01-02T00:00:00Z',
              'time_provenance':'observed'}
    result = _merge_native_conversation_events([telemetry], [native])[0]
    assert result.get('ts',result['timestamp']) == native['timestamp']
    assert result['time_provenance'] == 'observed'


@pytest.mark.parametrize(
    ("agent", "filename", "payload", "expected_response"),
    [
        (
            "claude",
            "claude.jsonl",
            [
                {
                    "type": "user",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "message": {"content": "Fix it"},
                },
                {
                    "type": "assistant",
                    "timestamp": "2026-01-01T00:00:01Z",
                    "message": {
                        "model": "claude-sonnet-4-6",
                        "content": [{"type": "text", "text": "Fixed from Claude"}],
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                    },
                },
            ],
            "Fixed from Claude",
        ),
        (
            "codex",
            "codex.jsonl",
            [
                {"type": "session_meta", "payload": {"id": "sess-1", "model": "gpt-5"}},
                {
                    "type": "response_item",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": "Fix it"}],
                    },
                },
                {
                    "type": "response_item",
                    "timestamp": "2026-01-01T00:00:01Z",
                    "payload": {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "Fixed from Codex"}],
                    },
                },
            ],
            "Fixed from Codex",
        ),
        (
            "copilot",
            "copilot.jsonl",
            [
                {
                    "type": "user.message",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "data": {"content": "Fix it"},
                },
                {
                    "type": "assistant.message",
                    "timestamp": "2026-01-01T00:00:01Z",
                    "data": {"content": "Fixed from Copilot"},
                },
            ],
            "Fixed from Copilot",
        ),
        (
            "cursor",
            "cursor.jsonl",
            [
                {"role": "user", "message": {"content": [{"type": "text", "text": "Fix it"}]}},
                {
                    "role": "assistant",
                    "message": {"content": [{"type": "text", "text": "Fixed from Cursor"}]},
                },
            ],
            "Fixed from Cursor",
        ),
    ],
)
def test_jsonl_adapters_preserve_assistant_responses(
    tmp_path, agent, filename, payload, expected_response
):
    source = _write_jsonl(tmp_path / filename, payload)

    transcript = DEFAULT_CONVERSATION_ADAPTERS.load("sess-1", agent, source)

    responses = [event for event in transcript.events if event.type == "response"]
    assert [event.content for event in responses] == [expected_response]


def test_gemini_adapter_preserves_assistant_response(tmp_path):
    source = tmp_path / "gemini.json"
    source.write_text(
        json.dumps(
            {
                "sessionId": "sess-1",
                "messages": [
                    {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "content": "Fix it"},
                    {
                        "type": "gemini",
                        "timestamp": "2026-01-01T00:00:01Z",
                        "content": "Fixed from Gemini",
                        "model": "gemini-2.5-pro",
                        "tokens": {"input": 10, "output": 5},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    transcript = DEFAULT_CONVERSATION_ADAPTERS.load("sess-1", "gemini", source)

    response = next(event for event in transcript.events if event.type == "response")
    assert response.content == "Fixed from Gemini"
    assert response.output_tokens == 5


def test_gemini_does_not_observe_parent_time_as_a_tool_clock(tmp_path):
    path = tmp_path / 'tool-time.json'
    path.write_text(json.dumps({'sessionId':'s','messages':[{
        'type':'gemini','timestamp':'2026-01-01T00:00:00Z','content':'Done',
        'toolCalls':[{'name':'read_file','result':'ok'}],
    }]}))
    transcript = DEFAULT_CONVERSATION_ADAPTERS.load('s','gemini',path)
    tools = [event for event in transcript.events if event.type.startswith('tool_')]
    assert len(tools) == 2
    assert all(event.time_provenance in {'inferred','unavailable'} for event in tools)
    assert transcript.warnings


def test_claude_adapter_pairs_tool_calls_and_results(tmp_path):
    source = _write_jsonl(
        tmp_path / "claude.jsonl",
        [
            {
                "type": "assistant",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tool-1",
                            "name": "Read",
                            "input": {"file_path": "README.md"},
                        }
                    ]
                },
            },
            {
                "type": "user",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tool-1",
                            "content": "contents",
                            "is_error": False,
                        }
                    ]
                },
            },
        ],
    )

    transcript = DEFAULT_CONVERSATION_ADAPTERS.load("sess-1", "claude", source)

    assert [event.type for event in transcript.events] == ["tool_call", "tool_result"]
    assert transcript.events[1].tool_name == "Read"
    assert transcript.events[1].success is True


def test_adapter_registry_rejects_duplicates():
    registry = SessionConversationAdapterRegistry((ClaudeConversationAdapter(),))

    with pytest.raises(ValueError, match="already registered"):
        registry.register(ClaudeConversationAdapter())


@pytest.mark.parametrize(
    ("alias", "canonical"),
    [
        ("claude-code", "claude"),
        ("gemini-cli", "gemini"),
        ("github-copilot", "copilot"),
        ("openai-codex", "codex"),
    ],
)
def test_default_registry_supports_common_agent_aliases(alias, canonical):
    assert DEFAULT_CONVERSATION_ADAPTERS.supports(alias)
    assert canonical in DEFAULT_CONVERSATION_ADAPTERS.supported_agents()


@pytest.mark.parametrize("agent,key", [("cursor", "role"), ("claude", "type")])
def test_block_order_missing_ids_and_optional_usage(tmp_path, agent, key):
    source = _write_jsonl(tmp_path / "mixed.jsonl", [
        {key: "assistant", "message": {"usage": {"input_tokens": "unknown", "output_tokens": 7}, "content": [
            {"type": "text", "text": "Before"},
            {"type": "thinking", "thinking": "hidden"},
            {"type": "tool_use", "name": "Read", "input": {}},
            {"type": "text", "text": "After"},
        ]}},
        {key: "user", "message": {"content": [
            {"type": "tool_result", "content": "Failed", "is_error": True},
            {"type": "text", "text": "Try again"},
        ]}},
        {key: "assistant", "message": {"content": {"type": "thinking", "text": "hidden"}}},
    ])
    events = DEFAULT_CONVERSATION_ADAPTERS.load("mixed", agent, source).events
    assert [(event.type, event.content) for event in events] == [
        ("response", "Before"), ("tool_call", "{}"), ("response", "After"),
        ("tool_result", "Failed"), ("prompt", "Try again"),
    ]
    assert not events[3].success and not events[3].tool_name
    assert sum(event.output_tokens for event in events) == 7
