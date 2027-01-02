"""Local commands work without telemetry, authentication or model calls in demo/plan."""

import json
import shutil
import sys

from click.testing import CliRunner

from reflect.core import main
from reflect.evaluation.scenarios import ScenarioCatalog


def invoke(*args):
    return CliRunner().invoke(main, ["evaluate", *map(str, args)])


def test_catalog_and_show_explain_the_value_and_public_inputs():
    result = invoke("list")
    assert result.exit_code == 0, result.output
    for case in ScenarioCatalog().list():
        assert case.id in result.output
    shown = invoke("show", "team-handoff")
    assert shown.exit_code == 0, shown.output
    assert "Common task" in shown.output and "Additional scenario guidance" in shown.output
    assert "events.py" in shown.output and "reference_files" not in shown.output


def test_plan_freezes_scope_without_executing_an_agent(tmp_path):
    config = tmp_path / "runner.json"
    marker = tmp_path / "must-not-run"
    config.write_text(
        json.dumps(
            {
                "command": [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"],
                "model": "external-test",
            }
        )
    )
    result = invoke(
        "plan",
        "--agent",
        "external",
        "--runner-config",
        config,
        "--scenario",
        "no-change",
        "--repeats",
        "3",
    )
    assert result.exit_code == 0, result.output
    plan = json.loads(result.output)
    assert len(plan["assignment_order"]) == 6 and plan["plan"]["timeout_seconds"] == 180
    assert plan["plan"]["agent"]["requested_model"] == "external-test"
    assert not marker.exists()


def test_live_requires_explicit_model_or_external_runner(tmp_path):
    for args, message in [
        (("plan",), "--model"),
        (("run", "--output", tmp_path / "result"), "--model"),
        (("plan", "--agent", "external"), "--runner-config"),
    ]:
        result = invoke(*args)
        assert result.exit_code != 0 and message in result.output
    assert not (tmp_path / "result").exists()


def test_external_run_uses_real_runner_and_retains_failed_checks(tmp_path):
    config = tmp_path / "runner.json"
    config.write_text(
        json.dumps({"command": [sys.executable, "-c", "import sys;sys.stdin.read()"]})
    )
    root = tmp_path / "experiment"
    result = invoke(
        "run",
        "--agent",
        "external",
        "--runner-config",
        config,
        "--scenario",
        "retry-recovery",
        "--output",
        root,
    )
    assert result.exit_code == 0, result.output
    report = json.loads((root / "report.json").read_text())
    assert report["variants"]["baseline"]["failed"] == 1
    assert report["variants"]["guided"]["failed"] == 1
    assert report["variants"]["baseline"]["total_cost_usd"] is None


def test_demo_and_portable_reports_refuse_overwrite(tmp_path):
    root = tmp_path / "demo"
    result = invoke("demo", "--output", root)
    assert result.exit_code == 0, result.output
    report = json.loads((root / "report.json").read_text())
    assert report["mode"] == "demo" and len(report["cases"]) == 6
    assert report["pairs"]["both_accepted"] == 6
    for fmt in ("html", "markdown", "json"):
        path = tmp_path / ("export." + fmt)
        regenerated = invoke("report", root, "--format", fmt, "--output", path)
        assert regenerated.exit_code == 0, regenerated.output
        assert path.is_file()
        refused = invoke("report", root, "--format", fmt, "--output", path)
        assert refused.exit_code != 0 and "exists" in refused.output
    rerun = invoke("demo", "--output", root)
    assert rerun.exit_code != 0 and "never overwritten" in rerun.output


def test_custom_scenario_pack_is_inspectable_and_runnable(tmp_path):
    from importlib.resources import files

    pack = tmp_path / "pack"
    shutil.copytree(str(files("reflect").joinpath("data/evaluation/no-change")), pack)
    result = invoke("--scenario-dir", pack, "list")
    assert result.exit_code == 0 and "no-change" in result.output
    demo = invoke("--scenario-dir", pack, "demo", "--output", tmp_path / "custom")
    assert demo.exit_code == 0, demo.output
    assert json.loads((tmp_path / "custom/report.json").read_text())["pairs"]["both_accepted"] == 1


def test_unknown_runner_options_are_rejected_instead_of_silently_ignored(tmp_path):
    config = tmp_path / "runner.json"
    config.write_text(json.dumps({"command": [sys.executable], "outpt_format": "codex_jsonl"}))
    result = invoke("plan", "--agent", "external", "--runner-config", config)
    assert result.exit_code != 0 and "outpt_format" in result.output
