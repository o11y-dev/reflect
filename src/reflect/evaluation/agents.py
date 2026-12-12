from __future__ import annotations

import json
import sys
from pathlib import Path

from reflect.agent_output import decode_codex_output
from reflect.evaluation.models import EvaluationAgentSpec, EvaluationUsage, Scenario


def usage_from_codex(stdout: str) -> EvaluationUsage:
    decoded = decode_codex_output(stdout, strict_jsonl=True)
    values = {}
    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
        counters = [row.get(key) if isinstance(row, dict) else None for row in decoded.turn_usages]
        values[key] = (
            sum(counters)
            if counters and all(type(value) is int and value >= 0 for value in counters)
            else None
        )
    complete = (
        decoded.native
        and decoded.completed
        and not decoded.failed
        and not decoded.truncated
        and all(value is not None for value in values.values())
        and all(row["cached_input_tokens"] <= row["input_tokens"] for row in decoded.turn_usages)
    )
    return EvaluationUsage(
        **values, complete=complete, provenance="codex_jsonl" if decoded.native else "not_reported"
    )


class ExternalAgent:
    def __init__(
        self, command: list[str], *, model: str | None = None, output_format: str = "plain"
    ):
        if not command or any(not isinstance(value, str) or not value for value in command):
            raise ValueError("An explicit nonempty argv list is required for the external runner")
        self.spec = EvaluationAgentSpec(
            kind="external",
            command=command,
            requested_model=model,
            output_format=output_format,
            isolation=["fresh_workspace", "external_configuration_unverified"],
        )

    def command(self, workspace: Path, scenario: Scenario) -> list[str]:
        return list(self.spec.command)


class CodexAgent(ExternalAgent):
    def __init__(self, model: str, *, executable: str = "codex"):
        if not model.strip():
            raise ValueError("Choose --model to pin the requested model for both variants")
        super().__init__(
            [
                executable,
                "exec",
                "--ephemeral",
                "--ignore-user-config",
                "--ignore-rules",
                "--skip-git-repo-check",
                "--sandbox",
                "workspace-write",
                "--json",
                "--model",
                model,
                "--config",
                'approval_policy="never"',
            ],
            model=model,
            output_format="codex_jsonl",
        )
        self.spec.kind = "codex"
        self.spec.isolation = [
            "fresh_workspace",
            "ephemeral_session",
            "ignored_user_config",
            "ignored_rules",
            "workspace_write_sandbox",
        ]


class ReferenceAgent(ExternalAgent):
    """Demonstrates mechanics with the same known repair in both variants."""

    def __init__(self):
        super().__init__([sys.executable], output_format="plain")
        self.spec.kind = "reference"
        self.spec.isolation = ["fresh_workspace", "deterministic_reference_fixture"]

    def command(self, workspace: Path, scenario: Scenario) -> list[str]:
        reference = workspace.parent / "reference.json"
        reference.write_text(json.dumps(scenario.reference_files), encoding="utf-8")
        return [
            sys.executable,
            "-I",
            "-c",
            "import json,pathlib,sys; data=json.load(open(sys.argv[1])); "
            "[(pathlib.Path(name).parent.mkdir(parents=True,exist_ok=True),pathlib.Path(name).write_text(text)) for name,text in data.items()]",
            str(reference),
        ]
