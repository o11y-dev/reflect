"""Reproduce review findings with actual processes, fixtures and SQLite evidence."""

import json
import sqlite3
import subprocess
import sys

import pytest

from reflect.evaluation.agents import ExternalAgent, usage_from_codex
from reflect.evaluation.models import EvaluationRateCard
from reflect.evaluation.report import build_report, render_report
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore


def run_script(tmp_path, code, *, case="no-change", **options):
    agent = ExternalAgent([sys.executable, "-c", code], **options)
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan([case], agent)
    return runner.run(plan, tmp_path / "experiment", agent)


@pytest.mark.parametrize(
    "code",
    [
        'from pathlib import Path;Path("../stray.txt").write_text("escaped")',
        'from pathlib import Path;p=Path.cwd();p.rename(p.parent/"moved");p.symlink_to(p.parent/"moved",target_is_directory=True)',
        'import os;os.link("solution.py","../leaked.py")',
    ],
)
def test_escaped_writes_workspace_replacement_and_hardlinks_fail_guard(tmp_path, code):
    store = run_script(tmp_path, code)
    assert all(
        item.status == "guard_failed" and item.accepted is False for item in store.read_attempts()
    )


def test_traversal_errors_fail_closed(tmp_path):
    store = run_script(
        tmp_path, 'from pathlib import Path;p=Path("unreadable");p.mkdir();p.chmod(0)'
    )
    try:
        assert all(item.status == "guard_failed" for item in store.read_attempts())
    finally:
        for path in store.root.glob("trials/*/workspace/unreadable"):
            path.chmod(0o700)


def test_premature_zero_exit_does_not_establish_bundled_acceptance(tmp_path):
    store = run_script(
        tmp_path,
        'from pathlib import Path;Path("solution.py").write_text("raise SystemExit(0)\\n")',
        case="retry-recovery",
    )
    assert all(item.accepted is not True for item in store.read_attempts())


def full_store(tmp_path, *, model="model", cases=None, runner_version=None):
    runner = EvaluationRunner(ScenarioCatalog())
    agent = ExternalAgent([sys.executable, "-c", "pass"], model=model)
    plan = runner.plan(cases or ["no-change"], agent)
    if runner_version:
        plan = type(plan).model_validate({**plan.model_dump(), "runner_version": runner_version})
    store = EvaluationStore.create(tmp_path / "store", plan)
    for assignment in plan.assignment_order:
        item = store.start_attempt(assignment)
        item.status, item.acceptance, item.exit_code = "completed", "passed", 0
        store.finish_attempt(item)
    return store


@pytest.mark.parametrize("corruption", ["row_identity", "state"])
def test_corrupted_rows_cannot_invent_accepted_pairs(tmp_path, corruption):
    store = full_store(tmp_path)
    with sqlite3.connect(store.path) as conn:
        rows = conn.execute("SELECT id,record_json FROM attempts ORDER BY ordinal").fetchall()
        if corruption == "row_identity":
            conn.execute("UPDATE attempts SET record_json=? WHERE id=?", (rows[0][1], rows[1][0]))
        else:
            value = json.loads(rows[0][1])
            value.update(exit_code=2, guard_violations=["changed protected file"])
            conn.execute(
                "UPDATE attempts SET record_json=? WHERE id=?", (json.dumps(value), rows[0][0])
            )
    with pytest.raises(ValueError, match="(?i)incompatible|inconsistent|identity"):
        build_report(store)


def test_truncated_native_suffix_and_invalid_individual_turn_stay_unknown():
    def turn(input_, cache):
        return json.dumps(
            {
                "type": "turn.completed",
                "usage": {"input_tokens": input_, "cached_input_tokens": cache, "output_tokens": 0},
            }
        )

    assert not usage_from_codex(turn(5, 0) + '\n{"type":"tu').complete
    assert not usage_from_codex(turn(1, 3) + '\n{"type":"turn.started"}\n' + turn(2, 0)).complete


def test_discarded_native_output_cannot_be_priced_from_retained_prefix(tmp_path):
    event = json.dumps(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 1},
        }
    )
    agent = ExternalAgent(
        [
            sys.executable,
            "-c",
            f'import sys;print({event!r},flush=True);sys.stdout.write("x"*(3*1024*1024))',
        ],
        model="model",
        output_format="codex_jsonl",
    )
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(
        ["no-change"],
        agent,
        rate_card=EvaluationRateCard(
            model="model",
            input_per_million=1,
            cached_input_per_million=0,
            output_per_million=1,
            source="quote",
        ),
    )
    store = runner.run(plan, tmp_path / "experiment", agent)
    attempts = store.read_attempts()
    assert all(
        item.status == "output_limit" and not item.usage.complete for item in attempts
    ), [
        {"status": item.status, "exit_code": item.exit_code, "reason": item.reason,
         "usage": item.usage.model_dump()}
        for item in attempts
    ]
    assert all(item.total_cost_usd is None for item in build_report(store).variants.values())


def test_scenario_files_and_argv_are_preserved_literally(tmp_path):
    import shutil

    pack = tmp_path / "pack"
    shutil.copytree("src/reflect/data/evaluation/no-change", pack)
    literal = b"  indented\r\n\r\ntrailing spaces  \r\n"
    (pack / "workspace/literal.txt").write_bytes(literal)
    case = ScenarioCatalog(pack).get("no-change")
    case.materialize(tmp_path / "workspace")
    assert (tmp_path / "workspace/literal.txt").read_bytes() == literal
    argv = [sys.executable, "-c", "  ", " padded argument "]
    assert ExternalAgent(argv).spec.command == argv
    for name, value in case.files.items():
        assert value.encode() == (pack / "workspace" / name).read_bytes()


@pytest.mark.parametrize("exit_code", [0, 2])
def test_cleanup_failure_keeps_valid_native_prefix_unpriced(tmp_path, monkeypatch, exit_code):
    import os

    def denied_group_signal(*_args):
        raise PermissionError(1, "process group cleanup denied")

    monkeypatch.setattr(os, "killpg", denied_group_signal)
    event = json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 1,
    }})
    agent = ExternalAgent(
        [sys.executable, "-c", f"print({event!r});raise SystemExit({exit_code})"],
        model="model", output_format="codex_jsonl",
    )
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(["no-change"], agent, rate_card=EvaluationRateCard(
        model="model", input_per_million=1, cached_input_per_million=0,
        output_per_million=1, source="quote",
    ))
    store = runner.run(plan, tmp_path / "experiment", agent)
    for item in store.read_attempts():
        assert item.status == ("agent_error" if exit_code else "setup_error")
        assert "cleanup" in item.reason
        assert item.usage.input_tokens == 5 and not item.usage.complete
    assert all(item.total_cost_usd is None for item in build_report(store).variants.values())


def test_portable_reports_withhold_paths_and_expose_per_case_pairs(tmp_path):
    store = full_store(
        tmp_path, model="/Users/Alex/Private/team.gguf", cases=["no-change", "retry-recovery"]
    )
    result = build_report(store)
    for fmt in ("html", "markdown", "json"):
        text = render_report(result, fmt)
        assert "/Users/Alex/Private" not in text
    for fmt in ("html", "markdown"):
        assert "no-change" in render_report(result, fmt)
        assert "both 1" in render_report(result, fmt)


@pytest.mark.parametrize(
    "case_id,name,before,after",
    [
        ("retry-recovery", "solution.py", " or not value.isascii()", ""),
        ("repository-navigation", "inventory/store.py", " or not key.strip()", ""),
        (
            "security-regression",
            "solution.py",
            "not target.is_relative_to(base)",
            "not str(target).startswith(str(base))",
        ),
        ("security-regression", "solution.py", "        or Path(name).is_absolute()\n", ""),
    ],
)
def test_acceptance_rejects_realistic_incorrect_repairs(tmp_path, case_id, name, before, after):
    case = ScenarioCatalog().get(case_id)
    workspace = tmp_path / "workspace"
    case.materialize(workspace)
    for file, text in case.reference_files.items():
        (workspace / file).write_text(text)
    correct = (workspace / name).read_text()
    assert before in correct
    (workspace / name).write_text(correct.replace(before, after))
    oracle = tmp_path / "oracle.py"
    oracle.write_text(case.oracle)
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(oracle), str(workspace)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0, result.stdout + result.stderr


def test_report_keeps_original_runner_version(tmp_path):
    result = build_report(full_store(tmp_path, runner_version="0.8.0"))
    assert result.reflect_version == "0.8.0"


def test_portable_report_metadata_withholds_embedded_local_paths(tmp_path):
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(["no-change"], ExternalAgent([sys.executable, "-c", "pass"]))
    plan.scenarios[0].value_question = "Check /Users/Alex/Private/project for safety"
    store = EvaluationStore.create(tmp_path / "metadata", plan)
    for fmt in ("html", "markdown", "json"):
        assert "/Users/Alex/Private" not in render_report(build_report(store), fmt)


def test_invalid_native_turn_cannot_be_masked_by_other_turns():
    events = [
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 1, "cached_input_tokens": 3, "output_tokens": 0},
        },
        {"type": "turn.started"},
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 2, "cached_input_tokens": 0, "output_tokens": 0},
        },
    ]
    assert not usage_from_codex("\n".join(json.dumps(event) for event in events)).complete


def test_started_record_cannot_claim_finished_usage(tmp_path):
    runner = EvaluationRunner(ScenarioCatalog())
    plan = runner.plan(["no-change"], ExternalAgent([sys.executable, "-c", "pass"]))
    store = EvaluationStore.create(tmp_path / "started", plan)
    item = store.start_attempt(plan.assignment_order[0])
    with sqlite3.connect(store.path) as conn:
        value = item.model_dump()
        value["usage"] = {
            "input_tokens": 10,
            "cached_input_tokens": 0,
            "output_tokens": 1,
            "complete": True,
        }
        conn.execute("UPDATE attempts SET record_json=?", (json.dumps(value),))
    with pytest.raises(ValueError, match="Inconsistent"):
        build_report(store)
