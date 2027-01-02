from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from reflect.agent_output import decode_codex_output, native_usage_counters
from reflect.api_endpoints import api_base_url
from reflect.evaluation.models import EvaluationAgentSpec, EvaluationUsage, Scenario


def codex_authentication_configuration(
    authentication: str | None = None, api_endpoint: str | None = None,
) -> dict[str, str]:
    if authentication not in (None, 'current', 'openai_api_key'):
        raise ValueError('Choose current or openai_api_key authentication')
    if api_endpoint is not None and authentication != 'openai_api_key':
        raise ValueError('An API endpoint requires openai_api_key authentication')
    configuration = {'authentication': authentication} if authentication is not None else {}
    if authentication == 'openai_api_key':
        configuration['api_base_url'] = api_base_url(
            api_endpoint or os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1'
        )
    return configuration


def codex_child_environment(
    configuration: Mapping[str, object], environment: Mapping[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ if environment is None else environment)
    if configuration.get('authentication') == 'openai_api_key':
        key = env.get('OPENAI_API_KEY', '').strip()
        if not key:
            raise ValueError('Configure OPENAI_API_KEY before this native Codex run')
        env['CODEX_API_KEY'] = key
    return env


def usage_from_codex(stdout: str) -> EvaluationUsage:
    decoded = decode_codex_output(stdout, strict_jsonl=True)
    values, consistent = native_usage_counters(decoded)
    complete = (
        decoded.native
        and decoded.completed
        and not decoded.failed
        and not decoded.truncated
        and consistent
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

    def command(
        self, workspace: Path, scenario: Scenario, *, assignment=None, directory=None
    ) -> list[str]:
        return list(self.spec.command)

    def prepare(self, workspace: Path, *, assignment=None) -> None:
        """Prepare provider-owned inputs before the runner protects its snapshot."""


class CodexAgent(ExternalAgent):
    def __init__(self, model: str, *, executable: str = "codex", authentication: str | None = None,
                 api_endpoint: str | None = None):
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
        self.spec.configuration.update(codex_authentication_configuration(authentication, api_endpoint))
        if authentication == 'openai_api_key':
            endpoint = self.spec.configuration['api_base_url']
            self.spec.command.extend(['--config', 'openai_base_url=' + json.dumps(endpoint)])
            self.spec.command.extend(['--config', 'shell_environment_policy.exclude=["OPENAI_API_KEY","CODEX_API_KEY"]'])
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

    def command(
        self, workspace: Path, scenario: Scenario, *, assignment=None, directory=None
    ) -> list[str]:
        reference = (directory or workspace.parent) / "reference.json"
        reference.write_text(json.dumps(scenario.reference_files), encoding="utf-8")
        return [
            sys.executable,
            "-I",
            "-c",
            "import json,pathlib,sys; data=json.load(open(sys.argv[1])); "
            "[(pathlib.Path(name).parent.mkdir(parents=True,exist_ok=True),pathlib.Path(name).write_text(text)) for name,text in data.items()]",
            str(reference),
        ]


class CycleCodexAgent(CodexAgent):
    """Normal saved Codex sessions, with a scoped Reflect server only in the guided arm."""

    def __init__(
        self,
        model: str,
        *,
        db_path: Path,
        evaluation_id: str,
        reasoning_effort: str = "medium",
        executable="codex",
        authentication: str | None = None,
        api_endpoint: str | None = None,
    ):
        super().__init__(model, executable=executable, authentication=authentication,
                         api_endpoint=api_endpoint)
        self.spec.command.remove("--ephemeral")
        self.spec.command.extend(["--config", f'model_reasoning_effort="{reasoning_effort}"'])
        self.spec.configuration.update({
            "db_path": str(db_path.resolve()),
            "evaluation_id": evaluation_id,
            "reasoning_effort": reasoning_effort,
        })
        from reflect.evaluation.history import HistorySkillProfile

        self.history_profile = HistorySkillProfile()
        self.spec.configuration["history_skill_sha256"] = self.history_profile.sha256
        self.spec.isolation = [
            "fresh_session",
            "retained_native_session",
            "ignored_user_config",
            "ignored_rules",
            "workspace_write_sandbox",
            "scoped_reflect_mcp",
        ]

    def prepare(self, workspace: Path, *, assignment=None) -> None:
        digest = self.spec.configuration.get("history_skill_sha256")
        if not isinstance(digest, str) or not digest:
            raise ValueError("The plan does not freeze its History reference; create a new evaluation plan")
        if assignment is not None and assignment.variant == "guided":
            self.history_profile.prepare(
                workspace, expected_sha256=digest,
            )
        else:
            self.history_profile.validate(expected_sha256=digest)

    def command(
        self, workspace: Path, scenario: Scenario, *, assignment=None, directory=None
    ) -> list[str]:
        if assignment is None:
            raise ValueError("A cycle command requires its frozen assignment")
        self.prepare(workspace, assignment=assignment)
        command = list(self.spec.command)
        if assignment.variant == "guided":
            env = {
                "REFLECT_DB_PATH": self.spec.configuration["db_path"],
                "REFLECT_EVALUATION_ID": self.spec.configuration["evaluation_id"],
                "REFLECT_EVALUATION_ROOT": self.spec.configuration.get("evaluation_root", ""),
                "REFLECT_EVALUATION_ASSIGNMENT": assignment.id,
            }
            settings = [
                f"mcp_servers.reflect.command={json.dumps(sys.executable)}",
                'mcp_servers.reflect.args=["-m","reflect.mcp"]',
                'mcp_servers.reflect.required=true',
                'features.mcp_lazy_stdio_startup=false',
                *(
                    f"mcp_servers.reflect.env.{key}={json.dumps(value)}"
                    for key, value in env.items()
                ),
            ]
            for setting in settings:
                command.extend(["--config", setting])
        return command
