"""Cursor readiness requires its explicit machine-readable authentication status."""

import subprocess

import pytest

from reflect.authoring_harnesses import AuthoringHarnesses


@pytest.mark.parametrize(
    "stdout",
    [
        '{"status":"unauthenticated","isAuthenticated":false}',
        "not JSON",
        "[]",
        "{}",
        '{"isAuthenticated":"true"}',
    ],
)
def test_zero_exit_without_confirmed_cursor_login_is_unavailable(monkeypatch, stdout):
    monkeypatch.setattr("reflect.authoring_harnesses.shutil.which", lambda name: "/bin/" + name)
    monkeypatch.setattr(
        "reflect.authoring_harnesses.subprocess.run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, stdout, ""),
    )

    [harness] = AuthoringHarnesses.discover(agent="cursor-agent")

    assert harness.available is False
    assert harness.reason


def test_authenticated_cursor_is_available(monkeypatch):
    monkeypatch.setattr("reflect.authoring_harnesses.shutil.which", lambda name: "/bin/" + name)
    monkeypatch.setattr(
        "reflect.authoring_harnesses.subprocess.run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv, 0, '{"status":"authenticated","isAuthenticated":true}', ""
        ),
    )

    [harness] = AuthoringHarnesses.discover(agent="cursor-agent")

    assert harness.available is True
    assert harness.reason is None


def test_cursor_authoring_pins_a_listed_model_and_keeps_native_readonly_flags(monkeypatch):
    from reflect.agent_capabilities import get_agent_capability
    from reflect.authoring_harnesses import build_authoring_command

    calls = []

    def catalog(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "Available models\nauto - Auto (default)\nother - Other\n", "")

    monkeypatch.setattr("reflect.authoring_harnesses.subprocess.run", catalog)
    command = build_authoring_command(get_agent_capability("cursor"), "auto")

    assert command.argv == (
        "cursor-agent", "--print", "--trust", "--mode", "ask", "--sandbox", "enabled",
        "--output-format", "stream-json", "--model", "auto",
    )
    assert command.expected_model_label == "Auto"
    assert len(calls) == 1
    argv, options = calls[0]
    assert argv == ["cursor-agent", "models"]
    assert options["timeout"] <= 15
    assert options["env"]["NO_COLOR"] == "1"


@pytest.mark.parametrize(("stdout", "returncode"), [
    ("other - Other", 0), ("auto", 0), ("auto - ", 0),
    ("auto - Auto\nauto - Different", 0), ("auto - Auto", 1),
])
def test_cursor_unconfirmed_model_is_rejected_before_authoring(monkeypatch, stdout, returncode):
    from reflect.agent_capabilities import get_agent_capability
    from reflect.authoring_harnesses import build_authoring_command

    monkeypatch.setattr("reflect.authoring_harnesses.subprocess.run", lambda argv, **kwargs:
                        subprocess.CompletedProcess(argv, returncode, stdout, ""))
    with pytest.raises(ValueError, match="Cursor.*model"):
        build_authoring_command(get_agent_capability("cursor"), "auto")


def test_cursor_catalog_timeout_is_rejected_before_authoring(monkeypatch):
    from reflect.agent_capabilities import get_agent_capability
    from reflect.authoring_harnesses import build_authoring_command

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr("reflect.authoring_harnesses.subprocess.run", timeout)
    with pytest.raises(ValueError, match="Cursor.*model"):
        build_authoring_command(get_agent_capability("cursor"), "auto")


def test_pinned_codex_authoring_preserves_isolation_and_readonly_mode():
    from reflect.agent_capabilities import get_agent_capability
    from reflect.authoring_harnesses import build_authoring_command

    command = build_authoring_command(get_agent_capability("codex"), "selected", reasoning_effort="medium")

    assert command.argv[:2] == ("codex", "exec")
    assert "--ephemeral" in command.argv and "--ignore-user-config" in command.argv
    assert "--ignore-rules" in command.argv and "workspace-write" not in command.argv
    assert command.argv[command.argv.index("--sandbox") + 1] == "read-only"
    assert command.argv[command.argv.index("--model") + 1] == "selected"
    assert 'model_reasoning_effort="medium"' in command.argv
    assert command.expected_model_label is None
