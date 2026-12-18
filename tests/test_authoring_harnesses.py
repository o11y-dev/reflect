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
