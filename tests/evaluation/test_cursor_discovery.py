"""Local scripted children test capture; no Cursor or provider is invoked."""

import sys

import pytest

from reflect.evaluation.discovery import DiscoveryInvocation
from reflect.store.evaluations import EvaluationIndex
from tests.test_cursor_output import as_jsonl, stream_events


@pytest.mark.parametrize("completion", ["complete", "incomplete", "wrong_model", "no_body"])
def test_cursor_receipt_requires_native_completion_and_keeps_usage_unknown(tmp_path, completion):
    index = EvaluationIndex(tmp_path / "actions.db")
    events = stream_events("[]")
    events[-1]["usage"] = {"inputTokens": 100, "outputTokens": 2}
    if completion == "incomplete":
        events.pop()
    elif completion == "wrong_model":
        events[0]["model"] = "Different"
    elif completion == "no_body":
        events.pop(2)
    stdout = as_jsonl(events)
    command = [sys.executable, "-I", "-c", f"import sys; print({stdout!r}); sys.stdin.read()"]
    invocation = DiscoveryInvocation(index, root=tmp_path / "private", requested_model="auto", timeout_seconds=3)

    result = invocation.run(command, prompt="scripted fixture", evidence={"sessions": ["source-one"]},
                            cwd=tmp_path, bounded=True, output_format="cursor_jsonl", expected_model_label="Auto")

    receipt = index.receipt(invocation.receipt_id)
    assert result.returncode == receipt.exit_code == 0
    assert receipt.status == ("completed" if completion == "complete" else "failed")
    assert receipt.reason == ("" if completion == "complete" else
                              "cursor_model_label_mismatch" if completion == "wrong_model" else
                              "cursor_native_output_incomplete")
    assert receipt.requested_model == "auto"
    assert receipt.session_ids == ["source-one"]
    assert not receipt.usage.complete and receipt.usage.total_tokens is None
    assert receipt.usage.input_tokens is receipt.usage.output_tokens is None
    assert receipt.usage.provenance == "cursor_jsonl_unverified"
    assert receipt.elapsed_seconds > 0
    assert (invocation.directory / "stdout.log").read_text().strip() == stdout


def test_cursor_process_failure_cannot_be_hidden_by_a_success_frame(tmp_path):
    index = EvaluationIndex(tmp_path / "actions.db")
    events = stream_events("[]")
    stdout = as_jsonl(events)
    command = [sys.executable, "-I", "-c", f"print({stdout!r}); raise SystemExit(2)"]
    invocation = DiscoveryInvocation(index, root=tmp_path / "private", requested_model="auto", timeout_seconds=3)

    result = invocation.run(command, prompt="scripted fixture", evidence={}, cwd=tmp_path, bounded=True,
                            output_format="cursor_jsonl", expected_model_label="Auto")

    receipt = index.receipt(invocation.receipt_id)
    assert result.returncode == receipt.exit_code == 2
    assert receipt.status == "failed"
    assert not receipt.usage.complete and receipt.usage.total_tokens is None
