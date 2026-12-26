"""Native usage completeness and real adapter command boundaries."""

import json

import pytest


def decode(events):
    from reflect.evaluation.agents import usage_from_codex

    return usage_from_codex("\n".join(json.dumps(event) for event in events))


def test_native_zeroes_and_complete_multiple_turns_are_preserved():
    result = decode(
        [
            {"type": "turn.started"},
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0},
            },
            {"type": "turn.started"},
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 8, "cached_input_tokens": 3, "output_tokens": 2},
            },
        ]
    )
    assert (
        result.complete
        and result.input_tokens == 8
        and result.cached_input_tokens == 3
        and result.output_tokens == 2
    )


@pytest.mark.parametrize(
    "events",
    [
        [{"type": "turn.completed", "usage": {"input_tokens": 20}}],
        [
            {
                "type": "turn.completed",
                "usage": {"input_tokens": True, "cached_input_tokens": 0, "output_tokens": 1},
            }
        ],
        [{"type": "turn.started"}, {"type": "turn.failed", "error": {"message": "failure"}}],
        [
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 3, "cached_input_tokens": 5, "output_tokens": 1},
            }
        ],
    ],
)
def test_incomplete_or_invalid_native_usage_stays_unavailable(events):
    assert not decode(events).complete


def test_truncated_native_output_cannot_be_priced():
    from reflect.evaluation.agents import usage_from_codex

    usage = usage_from_codex('{"type":"turn.completed","usage":')
    assert not usage.complete


def test_native_command_pins_model_and_isolates_known_configuration(tmp_path):
    from reflect.evaluation.agents import CodexAgent
    from reflect.evaluation.scenarios import ScenarioCatalog

    agent = CodexAgent("declared-model", executable="codex")
    command = agent.command(tmp_path, ScenarioCatalog().get("no-change"))
    assert command[:2] == ["codex", "exec"]
    assert command[command.index("--model") + 1] == "declared-model"
    assert command[command.index("--sandbox") + 1] == "workspace-write"
    assert (
        "--ignore-user-config" in command
        and "--ignore-rules" in command
        and "--ephemeral" in command
    )
    assert "--json" in command


def test_non_string_event_kind_does_not_break_valid_native_usage():
    usage = decode(
        [
            {"type": {}},
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 2, "cached_input_tokens": 0, "output_tokens": 1},
            },
        ]
    )
    assert usage.complete and usage.total_tokens == 3


def test_complete_usage_cannot_hide_missing_counters():
    from reflect.evaluation.models import EvaluationUsage

    with pytest.raises(ValueError):
        EvaluationUsage(complete=True, input_tokens=10, output_tokens=2)
def test_explicit_native_api_key_authentication_is_scoped_and_secret_free():
    from reflect.evaluation.agents import CodexAgent

    agent = CodexAgent('selected', authentication='openai_api_key')
    assert agent.spec.configuration['authentication'] == 'openai_api_key'
    assert 'shell_environment_policy.exclude=["OPENAI_API_KEY","CODEX_API_KEY"]' in agent.spec.command
    assert CodexAgent('selected').spec.configuration == {}
