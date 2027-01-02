"""Discover local skill authoring CLIs and remember the choice for a project."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from reflect.agent_capabilities import AgentCapability, skill_agent_capabilities
from reflect.store.user_state import UserStateStore
from reflect.utils import _json_loads


@dataclass(frozen=True)
class AuthoringHarness:
    id: str
    label: str
    available: bool
    reason: str | None


@dataclass(frozen=True)
class AuthoringCommand:
    argv: tuple[str, ...]
    expected_model_label: str | None = None


def _cursor_model_label(binary: str, model: str) -> str:
    """Validate a requested route, without claiming entitlement or capacity."""
    try:
        catalog = subprocess.run([binary, 'models'], capture_output=True, text=True,
                                 timeout=15, check=False, env={**os.environ, 'NO_COLOR': '1'})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('Cursor model catalog check did not complete') from exc
    if catalog.returncode:
        raise ValueError('Cursor model catalog check failed')
    labels = []
    for line in catalog.stdout.splitlines():
        identifier, separator, label = line.strip().partition(' - ')
        if separator and identifier == model:
            labels.append(label.removesuffix(' (default)').strip())
    if len(labels) != 1 or not labels[0]:
        raise ValueError('Cursor model was not uniquely identified in its catalog')
    return labels[0]


def build_authoring_command(
    capability: AgentCapability, model: str | None, *, reasoning_effort: str = 'low',
    authentication: str | None = None, api_endpoint: str | None = None,
) -> AuthoringCommand:
    if capability.skill_cli is None:
        raise ValueError('This agent does not support skill authoring')
    if (authentication not in (None, 'current') or api_endpoint is not None) and capability.skill_cli_output != 'codex_jsonl':
        raise ValueError('Explicit API-key authentication is supported only for Codex authoring')
    if authentication == 'openai_api_key' and model is None:
        raise ValueError('API-key authoring requires an explicit Codex model')
    if capability.skill_cli_output == 'codex_jsonl':
        from reflect.evaluation.agents import codex_authentication_configuration

        configuration = codex_authentication_configuration(authentication, api_endpoint)
        authentication = configuration.get('authentication')
        api_endpoint = configuration.get('api_base_url')
    command = [capability.skill_cli, *capability.skill_cli_flags]
    if model is None:
        return AuthoringCommand(tuple(command))
    if not model or model.strip() != model or any(char.isspace() for char in model):
        raise ValueError('Choose a nonempty authoring model identifier without whitespace')
    if capability.skill_cli_output == 'codex_jsonl':
        from reflect.evaluation.agents import CodexAgent

        command = CodexAgent(model, executable=capability.skill_cli,
                             authentication=authentication, api_endpoint=api_endpoint).spec.command
        command[command.index('workspace-write')] = 'read-only'
        command.extend(['--config', f'model_reasoning_effort="{reasoning_effort}"'])
    elif capability.skill_cli_output == 'cursor_jsonl':
        label = _cursor_model_label(capability.skill_cli, model)
        return AuthoringCommand((*command, '--model', model), expected_model_label=label)
    else:
        raise ValueError('Explicit authoring model selection is supported for Codex and Cursor')
    return AuthoringCommand(tuple(command))


def _unavailable_reason(binary: str) -> str | None:
    """Check local/auth readiness without assuming model access or usage capacity."""
    if shutil.which(binary) is None:
        return f"Agent CLI '{binary}' was not found on PATH."
    if binary == 'cursor-agent':
        try:
            status = subprocess.run([binary, 'status', '--format', 'json'],
                                    capture_output=True, text=True, timeout=2, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return 'Cursor CLI status check did not complete.'
        if status.returncode:
            return 'Cursor CLI status check failed.'
        try:
            authentication = _json_loads(status.stdout)
        except (TypeError, ValueError):
            return 'Cursor CLI did not return a valid authentication status.'
        if not isinstance(authentication, dict) or not isinstance(authentication.get('isAuthenticated'), bool):
            return 'Cursor CLI did not return a valid authentication status.'
        if not authentication['isAuthenticated']:
            return "Cursor CLI is not signed in. Run 'cursor-agent login'."
    return None


class AuthoringHarnesses:
    def __init__(self, user_state: UserStateStore):
        self.user_state = user_state

    @staticmethod
    def _project_root(project_root: str) -> Path:
        if not project_root.strip():
            raise ValueError('A project directory is required')
        root = Path(project_root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError('A valid project directory is required')
        return root

    @staticmethod
    def discover(agent: str | None = None) -> list[AuthoringHarness]:
        result = []
        for capability in skill_agent_capabilities():
            binary = capability.skill_cli
            assert binary is not None
            if agent is not None and binary != agent:
                continue
            reason = _unavailable_reason(binary)
            result.append(AuthoringHarness(binary, capability.display_name, reason is None, reason))
        return result

    def options(self, project_root: str | None = None, *, agent: str | None = None) -> dict[str, object]:
        preferred = None
        if project_root is not None:
            preferred = self.user_state.authoring_harness_preference(self._project_root(project_root))
        return {'harnesses': self.discover(agent), 'preferred': preferred}

    def prefer(self, project_root: str, agent: str) -> dict[str, object]:
        root = self._project_root(project_root)
        selected = next(iter(self.discover(agent)), None)
        if selected is None:
            raise ValueError(f'Unsupported skill agent CLI: {agent}')
        if not selected.available:
            raise ValueError(selected.reason)
        self.user_state.set_authoring_harness_preference(root, agent)
        return {'preferred': agent}
