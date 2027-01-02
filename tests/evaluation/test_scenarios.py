"""Fair task inputs and independently executable acceptance checks."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CASES = (
    "retry-recovery",
    "repository-navigation",
    "change-verification",
    "security-regression",
    "team-handoff",
    "no-change",
)


def catalog(root=None):
    from reflect.evaluation.scenarios import ScenarioCatalog

    return ScenarioCatalog(root)


def accept(case, workspace, check_root):
    check_root.mkdir(exist_ok=True)
    checker = check_root / "acceptance.py"
    checker.write_text(case.oracle)
    return subprocess.run(
        [sys.executable, "-I", "-B", str(checker), str(workspace)],
        cwd=check_root,
        capture_output=True,
        text=True,
        timeout=10,
    )


@pytest.mark.parametrize("case_id", CASES)
def test_starters_fail_and_references_pass(tmp_path, case_id):
    case = catalog().get(case_id)
    workspace = tmp_path / "workspace"
    case.materialize(workspace)
    initial = accept(case, workspace, tmp_path / "checks")
    assert (initial.returncode == 0) == (case_id == "no-change"), initial.stdout + initial.stderr
    for name, content in case.reference_files.items():
        path = workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    result = accept(case, workspace, tmp_path / "checks")
    assert result.returncode == 0, result.stdout + result.stderr


def test_no_change_reference_is_identical():
    case = catalog().get("no-change")
    assert all(case.files[name] == content for name, content in case.reference_files.items())


def test_security_acceptance_handles_a_symlinked_temporary_parent(tmp_path, monkeypatch):
    parent = tmp_path / "real-temp"
    parent.mkdir()
    alias = tmp_path / "alias-temp"
    alias.symlink_to(parent, target_is_directory=True)
    monkeypatch.setenv("TMPDIR", str(alias))
    case = catalog().get("security-regression")
    workspace = tmp_path / "workspace"
    case.materialize(workspace)
    initial = accept(case, workspace, tmp_path / "checks")
    assert initial.returncode != 0
    (workspace / "solution.py").write_text(case.reference_files["solution.py"])
    fixed = accept(case, workspace, tmp_path / "checks")
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr


def test_task_and_repository_inputs_are_equal(tmp_path):
    case = catalog().get("security-regression")
    case.materialize(tmp_path / "baseline")
    case.materialize(tmp_path / "guided")
    assert (tmp_path / "baseline" / "solution.py").read_bytes() == (
        tmp_path / "guided" / "solution.py"
    ).read_bytes()
    for root in (tmp_path / "baseline", tmp_path / "guided"):
        assert (root / "README.md").is_file()
        assert not (root / "oracle.py").exists()
        assert not (root / "guidance.md").exists()
    assert case.input_hash and case.guidance_hash and case.scenario_hash


def custom_case(tmp_path):
    # Exercise the public custom-pack format using packaged source assets.
    source = Path("src/reflect/data/evaluation/security-regression")
    target = tmp_path / "pack" / "security-regression"
    shutil.copytree(source, target)
    return target


@pytest.mark.parametrize("escape", ["../outside.py", "/tmp/unsafe.py", "nested/../../outside.py"])
def test_case_rejects_escaping_paths(tmp_path, escape):
    target = custom_case(tmp_path)
    manifest = target / "scenario.json"
    data = json.loads(manifest.read_text())
    data["editable_paths"] = [escape]
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        catalog(target.parent).get("security-regression")


def test_case_rejects_links(tmp_path):
    target = custom_case(tmp_path)
    outside = tmp_path / "private.txt"
    outside.write_text("not part of this case")
    (target / "workspace" / "secret.txt").symlink_to(outside)
    with pytest.raises(ValueError):
        catalog(target.parent).get("security-regression")


def test_custom_case_rejects_oversized_file(tmp_path):
    target = custom_case(tmp_path)
    (target / "workspace" / "large.txt").write_bytes(b"x" * (1024 * 1024 + 1))
    with pytest.raises(ValueError):
        catalog(target.parent).get("security-regression")


def test_installed_style_bytecode_is_not_task_input(tmp_path):
    import compileall

    target = custom_case(tmp_path)
    assert compileall.compile_dir(target, quiet=1)
    case = catalog(target.parent).get("security-regression")
    assert set(case.files) == {"solution.py", "README.md", "test_public.py"}
    assert set(case.reference_files) == {"solution.py"}
