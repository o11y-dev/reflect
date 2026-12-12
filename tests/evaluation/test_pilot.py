"""Historical task fixtures and a single durable ceiling across every live phase."""

import json
import subprocess
import sys

import pytest


def test_cycle_budget_survives_restart_and_counts_every_reserved_start(tmp_path):
    from reflect.evaluation.pilot import CycleBudget

    budget = CycleBudget.create(
        tmp_path / "budget.sqlite3", {"model": "selected", "max_invocations": 3}
    )
    budget.reserve("source-one", "source")
    budget.reserve("discovery-one", "discovery")
    recovered = CycleBudget(tmp_path / "budget.sqlite3")
    recovered.reserve("trial-one", "trial")
    with pytest.raises(ValueError, match="budget"):
        recovered.reserve("another", "trial")
    assert recovered.used == 3
    with pytest.raises(ValueError):
        recovered.reserve("source-one", "source")
    assert budget.used == 3 and budget.manifest["model"] == "selected"


def test_historical_pilot_cases_fail_before_repair_and_references_pass(tmp_path):
    from pathlib import Path

    from reflect.evaluation.models import RepositorySpec
    from reflect.evaluation.pilot import PILOT_REVISION, build_reflect_pilot
    from reflect.evaluation.scenarios import ScenarioCatalog
    from reflect.evaluation.workspace import RepositoryWorkspace

    source = Path(__file__).resolve().parents[2]
    pack = tmp_path / "pack"
    build_reflect_pilot(source, pack)
    repository = RepositoryWorkspace(
        RepositorySpec(
            source_root=str(source),
            revision=PILOT_REVISION,
            project_root=str(tmp_path / "project"),
            owner_id="fixture-validation",
        )
    )
    checked = []
    for group in ("source", "heldout"):
        for case in ScenarioCatalog(pack / group).list():
            workspace = repository.prepare(case)
            oracle = tmp_path / "oracle.py"
            oracle.write_text(case.oracle)
            before = subprocess.run(
                [sys.executable, "-I", "-B", str(oracle), str(workspace)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert (before.returncode == 0) == (case.id == "heldout-no-change"), (
                case.id + before.stdout + before.stderr
            )
            for name, text in case.reference_files.items():
                (workspace / name).write_text(text)
            after = subprocess.run(
                [sys.executable, "-I", "-B", str(oracle), str(workspace)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert after.returncode == 0, case.id + after.stdout + after.stderr
            checked.append(case.id)
    assert len(checked) == 6
    assert json.loads((pack / "manifest.json").read_text())["revision"] == PILOT_REVISION


def test_prepared_pilot_is_zero_call_and_failed_source_is_not_retried(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    from reflect.evaluation.pilot import PilotCycle

    fake = tmp_path / "bin"
    fake.mkdir()
    script = fake / "codex"
    script.write_text(
        f'#!{sys.executable}\nimport json\nprint(json.dumps({{"type":"thread.started","thread_id":"failed-source"}}))\nprint(json.dumps({{"type":"turn.failed"}}))\nraise SystemExit(3)\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake) + os.pathsep + os.environ["PATH"])
    source = Path(__file__).resolve().parents[2]
    cycle = PilotCycle.create(tmp_path / "pilot", source_root=source, model="selected-cheap-model")
    assert cycle.budget.used == 0 and cycle.status()["stage"] == "prepared"
    result = cycle.collect()
    assert result["stage"] == "blocked" and cycle.budget.used == 1
    assert cycle.budget.receipts()[0].status == "failed"
    assert cycle.budget.receipts()[0].usage.total_tokens is None
    again = PilotCycle(tmp_path / "pilot").collect()
    assert again["stage"] == "blocked" and cycle.budget.used == 1


def test_discovery_requires_captured_source_phase_without_charging(tmp_path):
    from pathlib import Path

    from reflect.evaluation.pilot import PilotCycle

    cycle = PilotCycle.create(
        tmp_path / "early", source_root=Path(__file__).resolve().parents[2], model="selected"
    )
    with pytest.raises(ValueError, match="source|refresh"):
        cycle.discover()
    assert cycle.budget.used == 0


def test_acquisition_freeze_rejects_pack_changes_before_any_start(tmp_path, monkeypatch):
    from pathlib import Path

    from reflect.evaluation.pilot import PilotCycle

    cycle = PilotCycle.create(
        tmp_path / "pilot", source_root=Path(__file__).resolve().parents[2], model="selected"
    )
    task = cycle.root / "pack/heldout/heldout-no-change/task.md"
    task.write_text(task.read_text() + "\nChanged after freeze")

    def forbidden(*args, **kwargs):
        raise AssertionError("No agent may start from a changed pack")

    monkeypatch.setattr("reflect.evaluation.agents.CycleCodexAgent", forbidden)
    with pytest.raises(ValueError, match="pack|changed|freeze"):
        cycle.collect()
    assert cycle.budget.used == 0
