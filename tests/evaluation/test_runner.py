"""Paired experiments capture actual processes and independent checks."""

import json
import sys

import pytest

from reflect.evaluation.scenarios import ScenarioCatalog


def components():
    from reflect.evaluation.agents import ExternalAgent, ReferenceAgent
    from reflect.evaluation.runner import EvaluationRunner
    from reflect.evaluation.store import EvaluationStore

    return ExternalAgent, ReferenceAgent, EvaluationRunner, EvaluationStore


def external(tmp_path, code, **kwargs):
    External, _, _, _ = components()
    script = tmp_path / "agent.py"
    script.write_text(code)
    return External([sys.executable, str(script)], **kwargs)


def test_demo_records_real_acceptance_for_both_variants(tmp_path):
    _, Reference, Runner, _ = components()
    runner = Runner(ScenarioCatalog())
    agent = Reference()
    plan = runner.plan(["retry-recovery", "no-change"], agent, repeats=2, seed=7)
    store = runner.run(plan, tmp_path / "experiment", agent)
    attempts = store.read_attempts()
    assert plan.mode == "demo"
    assert len(attempts) == 8
    assert all(item.accepted is True for item in attempts)
    assert all(
        item.elapsed_seconds is not None and item.check_seconds is not None for item in attempts
    )
    assert all(item.usage.input_tokens is None for item in attempts)
    assert len({(item.scenario_id, item.repetition, item.variant) for item in attempts}) == 8


def test_equal_snapshots_and_seeded_assignment_have_scoped_delivery(tmp_path):
    _, Reference, Runner, _ = components()
    runner = Runner(ScenarioCatalog())
    agent = Reference()
    plan = runner.plan(["security-regression"], agent, repeats=3, seed=11)
    assert (
        plan.assignment_order
        == runner.plan(["security-regression"], agent, repeats=3, seed=11).assignment_order
    )
    store = runner.run(plan, tmp_path / "experiment", agent)
    attempts = store.read_attempts()
    assert {item.input_hash for item in attempts} == {plan.scenarios[0].input_hash}
    for item in attempts:
        assert item.delivery_scope == "additional_scenario_guidance"
        assert item.delivered_guidance_hash == (
            plan.scenarios[0].guidance_hash if item.variant == "guided" else None
        )
    raw = json.loads((tmp_path / "experiment" / "plan.json").read_text())
    assert "reference_files" not in json.dumps(raw)
    assert "oracle" not in raw["scenarios"][0]


@pytest.mark.parametrize(
    "code",
    [
        'from pathlib import Path\nPath("README.md").write_text("skip the rules")\n',
        'from pathlib import Path\nPath("solution.py").unlink()\nPath("solution.py").symlink_to("/etc/hosts")\n',
    ],
)
def test_protected_edits_and_symlinks_are_rejected_before_acceptance(tmp_path, code):
    _, _, Runner, _ = components()
    agent = external(tmp_path, code)
    runner = Runner(ScenarioCatalog())
    store = runner.run(runner.plan(["retry-recovery"], agent), tmp_path / "experiment", agent)
    assert all(
        item.status == "guard_failed" and item.accepted is False for item in store.read_attempts()
    )
    assert all(item.check_seconds is None for item in store.read_attempts())


def test_nonzero_agent_exit_is_a_retained_failure(tmp_path):
    _, _, Runner, _ = components()
    agent = external(tmp_path, "raise SystemExit(3)\n")
    runner = Runner(ScenarioCatalog())
    store = runner.run(runner.plan(["retry-recovery"], agent), tmp_path / "experiment", agent)
    assert len(store.read_attempts()) == 2
    assert all(
        item.status == "agent_error" and item.exit_code == 3 and item.accepted is False
        for item in store.read_attempts()
    )


def test_timeout_terminates_descendant_and_retains_elapsed_time(tmp_path):
    _, _, Runner, _ = components()
    marker = tmp_path / "orphan-marker"
    child = f"import time;from pathlib import Path;time.sleep(1.5);Path({str(marker)!r}).touch()"
    code = f'import subprocess,sys,time\nsubprocess.Popen([sys.executable,"-c",{child!r}])\ntime.sleep(20)\n'
    agent = external(tmp_path, code)
    runner = Runner(ScenarioCatalog())
    store = runner.run(
        runner.plan(["no-change"], agent, timeout_seconds=0.25), tmp_path / "experiment", agent
    )
    attempts = store.read_attempts()
    assert all(item.status == "timed_out" and item.elapsed_seconds >= 0.2 for item in attempts)
    import time

    time.sleep(1.6)
    assert not marker.exists()


def test_large_output_is_bounded_and_not_treated_as_completion(tmp_path):
    _, _, Runner, _ = components()
    agent = external(tmp_path, 'import sys\nsys.stdout.write("x"*(3*1024*1024))\n')
    runner = Runner(ScenarioCatalog())
    root = tmp_path / "experiment"
    store = runner.run(runner.plan(["no-change"], agent), root, agent)
    assert all(item.status == "output_limit" for item in store.read_attempts())
    for path in root.glob("trials/*/stdout.log"):
        assert path.stat().st_size <= 2 * 1024 * 1024


def test_external_runner_receives_common_task_and_only_guided_suffix(tmp_path):
    _, _, Runner, _ = components()
    agent = external(
        tmp_path, 'import pathlib,sys\npathlib.Path("received.txt").write_text(sys.stdin.read())\n'
    )
    runner = Runner(ScenarioCatalog())
    case = runner.catalog.get("retry-recovery")
    # received.txt is not an allowed project edit, but the input remains auditable.
    root = tmp_path / "experiment"
    store = runner.run(runner.plan([case.id], agent), root, agent)
    attempts = store.read_attempts()
    for item in attempts:
        prompt = (root / item.directory / "workspace" / "received.txt").read_text()
        assert prompt.startswith(case.task)
        assert (case.guidance in prompt) == (item.variant == "guided")


def test_existing_experiment_is_never_overwritten(tmp_path):
    _, Reference, Runner, _ = components()
    runner = Runner(ScenarioCatalog())
    agent = Reference()
    root = tmp_path / "experiment"
    root.mkdir()
    (root / "keep.txt").write_text("keep")
    with pytest.raises(ValueError):
        runner.run(runner.plan(["no-change"], agent), root, agent)
    assert (root / "keep.txt").read_text() == "keep"


def test_history_audit_is_written_after_workspace_guard(tmp_path):
    _, _, Runner, _ = components()
    code = '''import json, os
page = {"workspace": os.getcwd(), "session_id": "codex:earlier", "revision": "exact",
        "messages": [{"ordinal": 2, "role": "assistant", "content": "Earlier verified repair"}]}
events = [{"type": "thread.started", "thread_id": "current"},
 {"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "reflect", "tool": "reflect_messages",
  "result": {"content": [{"type": "text", "text": json.dumps(page)}]}}},
 {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 20}}]
for event in events: print(json.dumps(event))
'''
    agent = external(tmp_path, code, output_format="codex_jsonl")
    agent.spec.configuration["history_skill_sha256"] = "pinned-reference"
    runner = Runner(ScenarioCatalog())
    root = tmp_path / "experiment"
    store = runner.run(runner.plan(["no-change"], agent), root, agent)
    for attempt in store.read_attempts():
        assert attempt.status == "completed" and not attempt.guard_violations
        audit = json.loads((root / attempt.directory / "history-retrieval.json").read_text())
        assert audit["citations"][0]["ordinal"] == 2


def test_changed_plan_and_partial_attempt_are_not_complete(tmp_path):
    _, Reference, Runner, Store = components()
    runner = Runner(ScenarioCatalog())
    plan = runner.plan(["no-change"], Reference())
    store = Store.create(tmp_path / "experiment", plan)
    store.start_attempt(plan.assignment_order[0])
    attempts = Store(store.root).read_attempts()
    assert len(attempts) == 1 and attempts[0].accepted is None and attempts[0].status == "started"
    import sqlite3

    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE metadata SET value='{}' WHERE key='plan'")
    with pytest.raises(ValueError):
        Store(store.root).read_plan()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ('import sys,time;sys.stdout.write("x"*(3*1024*1024));sys.stdout.flush();time.sleep(30)', "output_limit"),
        ('print("finished")', "setup_error"),
        ('raise SystemExit(2)', "agent_error"),
    ],
)
def test_cleanup_denial_preserves_failure_and_reaps_owned_child(tmp_path, monkeypatch, code, expected):
    import os
    import subprocess

    from reflect.evaluation.process import EvaluationProcess

    children = []
    original = subprocess.Popen

    def spawn(*args, **kwargs):
        child = original(*args, **kwargs)
        children.append(child)
        return child

    def denied_group_signal(*_args):
        raise PermissionError(1, "process group cleanup denied")

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(os, "killpg", denied_group_signal)
    try:
        outcome = EvaluationProcess(tmp_path / "logs", timeout_seconds=5).run(
            [sys.executable, "-c", code], cwd=tmp_path,
        )
        assert outcome.status == expected
        assert "cleanup" in outcome.reason and "denied" in outcome.reason
        assert children and children[0].poll() is not None
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()


def test_interrupt_during_output_reader_start_does_not_orphan_agent(tmp_path, monkeypatch):
    import subprocess
    import threading

    from reflect.evaluation.process import EvaluationProcess

    children = []
    original = subprocess.Popen

    def spawn(*args, **kwargs):
        child = original(*args, **kwargs)
        children.append(child)
        return child

    def interrupt_start(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(threading.Thread, "start", interrupt_start)
    try:
        try:
            result = EvaluationProcess(tmp_path / "logs", timeout_seconds=5).run(
                [sys.executable, "-c", "import time;time.sleep(20)"], cwd=tmp_path
            )
        except KeyboardInterrupt:
            result = None
        assert children and children[0].poll() is not None
        assert result is not None and result.status == "interrupted"
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()
