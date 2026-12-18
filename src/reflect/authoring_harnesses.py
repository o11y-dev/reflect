"""Discover local skill authoring CLIs and remember the choice for a project."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from reflect.agent_capabilities import skill_agent_capabilities
from reflect.store.user_state import UserStateStore
from reflect.utils import _json_loads


@dataclass(frozen=True)
class AuthoringHarness:
    id: str
    label: str
    available: bool
    reason: str | None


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
